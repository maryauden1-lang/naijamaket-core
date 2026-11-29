import json
import uuid
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from marketplace.models import Category, SiteSetting
from marketplace.models_wallet import UserWallet, WalletTransaction

from .ai_engine import generate_advert_copy, search_and_recommend_listings
from .models import AIUsageLog, ProPlan, UserProMembership


def _get_or_init_default_plans():
    """Ensures at least one active ProPlan exists so the storefront works out of the box."""
    plans = list(ProPlan.objects.filter(is_active=True))
    if not plans:
        default_plan = ProPlan.objects.create(
            name="NaijaSale Pro Monthly",
            slug="pro-monthly",
            price_ngn=Decimal("3500.00"),
            duration_days=30,
            monthly_ai_credits=60,
            description="Unlock AI Advert Writer, AI Shopping Assistant, Voice Search & Priority Marketplace Insights.",
            is_active=True,
        )
        plans = [default_plan]
    return plans


@login_required
def pro_studio_view(request):
    """
    Main NaijaSale Pro Studio Hub:
    - Subscription & AI Credit Wallet status
    - AI Advert Writer (for Sellers)
    - AI Shopping Assistant + Voice Search (for Buyers)
    """
    site_settings = SiteSetting.objects.first()
    plans = _get_or_init_default_plans()
    membership, _ = UserProMembership.objects.get_or_create(user=request.user)
    wallet, _ = UserWallet.objects.get_or_create(user=request.user)
    categories = Category.objects.all()
    recent_logs = AIUsageLog.objects.filter(user=request.user)[:6]

    context = {
        "site_settings": site_settings,
        "plans": plans,
        "membership": membership,
        "wallet": wallet,
        "categories": categories,
        "recent_logs": recent_logs,
    }
    return render(request, "premium/studio.html", context)


@login_required
@require_POST
def subscribe_with_wallet_view(request, plan_id):
    """
    Activates or extends a user's NaijaSale Pro subscription using their existing
    NaijaSale Wallet balance inside an atomic database transaction.
    """
    plan = get_object_or_404(ProPlan, id=plan_id, is_active=True)

    with transaction.atomic():
        wallet, _ = UserWallet.objects.select_for_update().get_or_create(user=request.user)
        membership, _ = UserProMembership.objects.select_for_update().get_or_create(user=request.user)

        if wallet.balance < plan.price_ngn:
            shortfall = plan.price_ngn - wallet.balance
            messages.error(
                request,
                f"Insufficient wallet balance for {plan.name} (₦{plan.price_ngn:,.0f}). "
                f"Please top up at least ₦{shortfall:,.0f} in your wallet first.",
            )
            return redirect("premium:studio")

        balance_before = wallet.balance
        wallet.balance = balance_before - plan.price_ngn
        wallet.save(update_fields=["balance", "updated_at"])

        WalletTransaction.objects.create(
            wallet=wallet,
            user=request.user,
            reference=f"PRO-{uuid.uuid4().hex[:12].upper()}",
            tx_type="DEBIT",
            amount=plan.price_ngn,
            balance_before=balance_before,
            balance_after=wallet.balance,
            description=f"Subscription: {plan.name} ({plan.duration_days} Days / {plan.monthly_ai_credits} AI Credits)",
            status="COMPLETED",
        )

        membership.activate_plan(plan)

    messages.success(
        request,
        f"Welcome to {plan.name}! Your Pro badge is active and {membership.credits_remaining} AI credits are ready.",
    )
    return redirect("premium:studio")


@login_required
@require_POST
def api_ai_advert_writer(request):
    """
    AJAX endpoint for the AI Advert Writer.
    Requires active Pro membership with at least 1 credit (staff/superusers can test freely).
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        payload = request.POST

    raw_notes = str(payload.get("notes", "")).strip()
    category_name = str(payload.get("category", "")).strip()
    condition_label = str(payload.get("condition", "")).strip()
    price_ngn = str(payload.get("price", "")).strip()

    if len(raw_notes) < 4:
        return JsonResponse(
            {"ok": False, "error": "Please enter a few words describing your item first."},
            status=400,
        )

    membership, _ = UserProMembership.objects.get_or_create(user=request.user)
    is_staff_bypass = request.user.is_staff or request.user.is_superuser

    if not is_staff_bypass:
        if not membership.is_pro_active:
            return JsonResponse(
                {
                    "ok": False,
                    "requires_pro": True,
                    "error": "Active NaijaSale Pro membership required to use the AI Advert Writer.",
                },
                status=403,
            )
        if not membership.has_credits(1):
            return JsonResponse(
                {
                    "ok": False,
                    "requires_pro": True,
                    "error": "You have 0 AI credits remaining this cycle. Renew or top up your Pro plan.",
                },
                status=403,
            )

    result = generate_advert_copy(
        raw_notes=raw_notes,
        category_name=category_name,
        condition_label=condition_label,
        price_ngn=price_ngn,
    )

    if not is_staff_bypass:
        membership.consume_credit(1)

    AIUsageLog.objects.create(
        user=request.user,
        tool="ad_writer",
        prompt_text=raw_notes[:1000],
        response_summary=result.get("title", "")[:500],
        credits_used=0 if is_staff_bypass else 1,
        used_fallback=bool(result.get("used_fallback", False)),
    )

    return JsonResponse(
        {
            "ok": True,
            "title": result["title"],
            "description": result["description"],
            "suggested_category": result["suggested_category"],
            "keywords": result["keywords"],
            "credits_remaining": membership.credits_remaining if not is_staff_bypass else 999,
        }
    )


@login_required
@require_POST
def api_ai_shopping_assistant(request):
    """
    AJAX endpoint for the AI Shopping Assistant & Voice Search.
    Parses budget, location, and keywords from natural speech/text and returns matching live listings.
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        payload = request.POST

    query_text = str(payload.get("query", "")).strip()
    if len(query_text) < 2:
        return JsonResponse(
            {"ok": False, "error": "Ask a question or speak what you are looking for first."},
            status=400,
        )

    membership, _ = UserProMembership.objects.get_or_create(user=request.user)
    is_staff_bypass = request.user.is_staff or request.user.is_superuser

    if not is_staff_bypass:
        if not membership.is_pro_active:
            return JsonResponse(
                {
                    "ok": False,
                    "requires_pro": True,
                    "error": "Active NaijaSale Pro membership required for the AI Shopping Assistant.",
                },
                status=403,
            )
        if not membership.has_credits(1):
            return JsonResponse(
                {
                    "ok": False,
                    "requires_pro": True,
                    "error": "You have 0 AI credits remaining this cycle. Renew your Pro plan to continue.",
                },
                status=403,
            )

    search_data = search_and_recommend_listings(query_text=query_text, limit=6)

    serialized_items = []
    for item in search_data["listings"]:
        cover = item.images.first()
        image_url = cover.image.url if (cover and cover.image) else ""
        loc_parts = [p for p in [item.area.name if item.area else "", item.state.name if item.state else ""] if p]
        serialized_items.append(
            {
                "id": item.id,
                "title": item.title,
                "price_formatted": item.salary_display,
                "condition": item.get_condition_display() if item.condition else "Standard",
                "location": ", ".join(loc_parts) or "Nigeria",
                "seller": item.seller.get_full_name() or item.seller.username,
                "url": item.get_absolute_url(),
                "image_url": image_url,
                "is_featured": item.is_currently_featured,
            }
        )

    if not is_staff_bypass:
        membership.consume_credit(1)

    AIUsageLog.objects.create(
        user=request.user,
        tool="shopping_assistant",
        prompt_text=query_text[:1000],
        response_summary=search_data["summary"][:500],
        credits_used=0 if is_staff_bypass else 1,
        used_fallback=False,
    )

    return JsonResponse(
        {
            "ok": True,
            "summary": search_data["summary"],
            "budget": f"₦{search_data['budget']:,.0f}" if search_data["budget"] else "",
            "location_hint": search_data["location_hint"],
            "listings": serialized_items,
            "credits_remaining": membership.credits_remaining if not is_staff_bypass else 999,
        }
    )