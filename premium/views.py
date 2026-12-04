import json
import uuid
from decimal import Decimal
from django.apps import apps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Case, F, IntegerField, Q, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from marketplace.image_processor import process_and_watermark_image
from marketplace.models import Category, Message, SiteSetting
from marketplace.models_wallet import UserWallet, WalletTransaction

from .ai_engine import generate_advert_copy, search_and_recommend_listings
from .models import (
    AIUsageLog,
    BuyerRequest,
    BuyerRequestOffer,
    ProPlan,
    TradeInListing,
    TradeInPhoto,
    TradeInProposal,
    UserProMembership,
)


SWAP_BOOST_PACKAGES = (
    {
        "key": "LIFT_24H",
        "label": "Top Lift (24h)",
        "price": Decimal("500.00"),
        "hours": 24,
        "weight": 10,
        "badge": "Top Lift",
    },
    {
        "key": "SPOTLIGHT_72H",
        "label": "Spotlight Top (72h)",
        "price": Decimal("1200.00"),
        "hours": 72,
        "weight": 20,
        "badge": "Spotlight",
    },
    {
        "key": "MEGA_7D",
        "label": "Mega Top Push (7d)",
        "price": Decimal("2500.00"),
        "hours": 168,
        "weight": 30,
        "badge": "Mega Boost",
    },
)
SWAP_BOOST_MAP = {pkg["key"]: pkg for pkg in SWAP_BOOST_PACKAGES}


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
- Buyer Request Board (Post needs & pitch Pro seller offers)
- Trade-In / Swap Marketplace (Swap items + optional cash top-up)
    """
    site_settings = SiteSetting.objects.first()
    plans = _get_or_init_default_plans()
    membership, _ = UserProMembership.objects.get_or_create(user=request.user)
    wallet, _ = UserWallet.objects.get_or_create(user=request.user)
    categories = Category.objects.all()
    recent_logs = AIUsageLog.objects.filter(user=request.user)[:6]
    buyer_requests = (
        BuyerRequest.objects.select_related("buyer")
        .prefetch_related("offers__seller")
        .filter(status="OPEN")[:25]
    )
    trade_listings = (
        TradeInListing.objects.select_related("owner")
        .prefetch_related("proposals__proposer", "gallery_photos")
        .filter(status="OPEN")[:25]
    )

    context = {
        "site_settings": site_settings,
        "plans": plans,
        "membership": membership,
        "wallet": wallet,
        "categories": categories,
        "recent_logs": recent_logs,
        "buyer_requests": buyer_requests,
        "trade_listings": trade_listings,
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


@login_required
@require_POST
def create_buyer_request_view(request):
    title = request.POST.get("title", "").strip()
    category_name = request.POST.get("category_name", "").strip()
    details = request.POST.get("details", "").strip()
    location_text = request.POST.get("location_text", "").strip()
    raw_budget = request.POST.get("budget_ngn", "").replace(",", "").strip()

    if len(title) < 4 or len(details) < 5:
        messages.error(request, "Please enter a clear title and details for what you want to buy.")
        return redirect("/pro/?tab=requests")

    budget_val = None
    if raw_budget:
        try:
            budget_val = Decimal(raw_budget)
        except Exception:
            budget_val = None

    BuyerRequest.objects.create(
        buyer=request.user,
        title=title[:140],
        category_name=category_name[:100],
        details=details[:1000],
        budget_ngn=budget_val,
        location_text=location_text[:120],
    )
    messages.success(request, "Your Buyer Request is live! Pro sellers can now send you offers.")
    return redirect("/pro/?tab=requests")


@login_required
@require_POST
def submit_request_offer_view(request, request_id):
    buyer_req = get_object_or_404(BuyerRequest, id=request_id, status="OPEN")

    if buyer_req.buyer == request.user:
        messages.error(request, "You cannot submit a seller offer on your own buyer request.")
        return redirect("/pro/?tab=requests")

    membership, _ = UserProMembership.objects.get_or_create(user=request.user)
    is_pro = membership.is_pro_active or request.user.is_staff or request.user.is_superuser
    if not is_pro:
        messages.error(request, "Active NaijaSale Pro membership required to pitch offers to buyers.")
        return redirect("/pro/?tab=requests")

    raw_price = request.POST.get("offer_price_ngn", "").replace(",", "").strip()
    message_text = request.POST.get("message", "").strip()
    contact_phone = request.POST.get("contact_phone", "").strip()

    try:
        offer_price = Decimal(raw_price)
        if offer_price <= 0:
            raise ValueError()
    except Exception:
        messages.error(request, "Please enter a valid offer price in Naira.")
        return redirect("/pro/?tab=requests")

    if len(message_text) < 4:
        messages.error(request, "Please write a short note describing your item condition and availability.")
        return redirect("/pro/?tab=requests")

    BuyerRequestOffer.objects.create(
        buyer_request=buyer_req,
        seller=request.user,
        offer_price_ngn=offer_price,
        message=message_text[:600],
        contact_phone=contact_phone[:40],
    )
    messages.success(request, f"Your offer of ₦{offer_price:,.0f} was sent to {buyer_req.buyer.username}!")
    return redirect("/pro/?tab=requests")


@login_required
@require_POST
def mark_request_fulfilled_view(request, request_id):
    buyer_req = get_object_or_404(BuyerRequest, id=request_id, buyer=request.user)
    buyer_req.status = "FULFILLED"
    buyer_req.save(update_fields=["status"])
    messages.success(request, "Buyer request marked as Fulfilled and closed.")
    return redirect("/pro/?tab=requests")


@login_required
@require_POST
def create_trade_in_view(request):
    """Publishes a new Trade-In / Swap listing inside Pro Studio."""
    have_item = request.POST.get("have_item", "").strip()
    want_item = request.POST.get("want_item", "").strip()
    condition = request.POST.get("condition", "Foreign Used (Tokunbo)").strip()
    details = request.POST.get("details", "").strip()
    topup_direction = request.POST.get("topup_direction", "NONE").strip()
    location_text = request.POST.get("location_text", "").strip()
    raw_topup = request.POST.get("topup_amount_ngn", "").replace(",", "").strip()

    if len(have_item) < 3 or len(want_item) < 3:
        messages.error(request, "Please specify both the item you have and the item you want in exchange.")
        return redirect("/pro/?tab=tradein")

    if topup_direction not in ("NONE", "WILL_ADD", "NEED_TOPUP"):
        topup_direction = "NONE"

    topup_val = None
    if raw_topup and topup_direction != "NONE":
        try:
            topup_val = Decimal(raw_topup)
        except Exception:
            topup_val = None

    TradeInListing.objects.create(
        owner=request.user,
        have_item=have_item[:140],
        want_item=want_item[:140],
        condition=condition[:60],
        details=(details or f"Clean {have_item} available for swap.")[:1000],
        topup_direction=topup_direction,
        topup_amount_ngn=topup_val,
        location_text=location_text[:120],
    )
    messages.success(request, "Your Trade-In / Swap listing is now live!")
    return redirect("/pro/?tab=tradein")


@login_required
@require_POST
def submit_trade_proposal_view(request, trade_id):
    """Allows a user to propose a swap on an open Trade-In listing."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, status="OPEN")

    if trade_obj.owner == request.user:
        messages.error(request, "You cannot submit a swap proposal on your own Trade-In listing.")
        return redirect("/pro/?tab=tradein")

    offered_item = request.POST.get("offered_item", "").strip()
    message_text = request.POST.get("message", "").strip()
    contact_phone = request.POST.get("contact_phone", "").strip()
    raw_cash = request.POST.get("cash_difference_ngn", "0").replace(",", "").strip()

    if len(offered_item) < 3 or len(message_text) < 4:
        messages.error(request, "Please enter the item you are offering and a brief condition note.")
        return redirect("/pro/?tab=tradein")

    try:
        cash_diff = Decimal(raw_cash or "0")
    except Exception:
        cash_diff = Decimal("0.00")

    TradeInProposal.objects.create(
        trade_in=trade_obj,
        proposer=request.user,
        offered_item=offered_item[:140],
        cash_difference_ngn=cash_diff,
        message=message_text[:600],
        contact_phone=contact_phone[:40],
    )
    messages.success(request, f"Your swap proposal was sent to {trade_obj.owner.username}!")
    return redirect("/pro/?tab=tradein")


@login_required
@require_POST
def mark_trade_swapped_view(request, trade_id):
    """Marks a Trade-In listing as completed/swapped."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, owner=request.user)
    trade_obj.status = "SWAPPED"
    trade_obj.save(update_fields=["status"])
    messages.success(request, "Trade-In listing marked as Swapped!")
    return redirect("/pro/?tab=tradein")


def _clean_ng_whatsapp_digits(raw_phone: str) -> str:
    digits = "".join(ch for ch in (raw_phone or "") if ch.isdigit())
    if digits.startswith("0") and len(digits) == 11:
        digits = "234" + digits[1:]
    return digits


def _compress_swap_photo(uploaded_file, owner_user):
    display_name = (owner_user.get_full_name() or owner_user.username or "").strip()
    try:
        return process_and_watermark_image(
            uploaded_file,
            seller_name=display_name,
            add_watermark=True,
            max_dimension=1200,
            target_max_kb=165,
        )
    except Exception:
        uploaded_file.seek(0)
        return uploaded_file


def _rank_swap_queryset(qs):
    """
    Ranks active boosted swaps to the top by boost weight and boost recency,
    followed by newer organic listings. Expired boosts automatically lose top weight.
    """
    now = timezone.now()
    return qs.annotate(
        effective_boost_weight=Case(
            When(
                boost_weight__gt=0,
                boost_expires_at__gt=now,
                then=F("boost_weight"),
            ),
            default=Value(0),
            output_field=IntegerField(),
        )
    ).order_by("-effective_boost_weight", "-boost_started_at", "-created_at")


def _create_marketplace_message_safe(sender_user, recipient_user, text_body: str):
    """Safely creates an inbox message matching marketplace.Message fields."""
    msg_fields = {f.name: f for f in Message._meta.get_fields() if hasattr(f, "attname")}
    kwargs = {}

    if "sender" in msg_fields:
        kwargs["sender"] = sender_user
    elif "user" in msg_fields:
        kwargs["user"] = sender_user

    if "recipient" in msg_fields:
        kwargs["recipient"] = recipient_user
    elif "receiver" in msg_fields:
        kwargs["receiver"] = recipient_user

    for text_col in ("body", "content", "text", "message"):
        if text_col in msg_fields:
            kwargs[text_col] = text_body[:2000]
            break

    for rel_col in ("conversation", "thread", "chat"):
        if rel_col in msg_fields:
            rel_model = msg_fields[rel_col].related_model
            conv_fields = {f.name for f in rel_model._meta.get_fields()}
            if {"buyer", "seller"}.issubset(conv_fields):
                conv = (
                    rel_model.objects.filter(buyer=sender_user, seller=recipient_user).first()
                    or rel_model.objects.filter(buyer=recipient_user, seller=sender_user).first()
                )
                if conv is None:
                    conv_kwargs = {"buyer": sender_user, "seller": recipient_user}
                    if "listing" in conv_fields:
                        ListingModel = apps.get_model("marketplace", "Listing")
                        conv_kwargs["listing"] = (
                            ListingModel.objects.filter(seller=recipient_user).first()
                            or ListingModel.objects.first()
                        )
                    conv = rel_model.objects.create(**conv_kwargs)
                kwargs[rel_col] = conv
            elif {"user1", "user2"}.issubset(conv_fields):
                conv = (
                    rel_model.objects.filter(user1=sender_user, user2=recipient_user).first()
                    or rel_model.objects.filter(user1=recipient_user, user2=sender_user).first()
                )
                if conv is None:
                    conv = rel_model.objects.create(user1=sender_user, user2=recipient_user)
                kwargs[rel_col] = conv

    Message.objects.create(**kwargs)


def _build_enriched_trade_row(request, trade):
    page_url = request.build_absolute_uri(reverse("swap:community"))
    detail_url = request.build_absolute_uri(reverse("swap:detail", kwargs={"trade_id": trade.id}))

    photos = []
    if trade.item_image and trade.item_image.name:
        photos.append(request.build_absolute_uri(trade.item_image.url))
    for gp in trade.gallery_photos.all()[:5]:
        if gp.image and gp.image.name:
            abs_url = request.build_absolute_uri(gp.image.url)
            if abs_url not in photos:
                photos.append(abs_url)
    photos = photos[:5]

    poster_phone = (trade.contact_phone or "").strip()
    profile = getattr(trade.owner, "seller_profile", None)
    if not poster_phone and profile is not None:
        poster_phone = (
            getattr(profile, "whatsapp_number", "")
            or getattr(profile, "phone_number", "")
            or ""
        ).strip()

    wa_digits = _clean_ng_whatsapp_digits(poster_phone)
    msg_lines = [
        f"Hello {trade.owner.first_name or trade.owner.username}, I saw your swap post on NaijaSale:",
        f"HAS: {trade.have_item} | WANTS: {trade.want_item}",
        f"Swap Details: {detail_url}",
        f"Swap Page: {page_url}",
    ]
    if photos:
        msg_lines.append(f"Item Photo: {photos[0]}")

    wa_url = ""
    if wa_digits:
        wa_url = f"https://wa.me/{wa_digits}?" + urlencode({"text": "\n".join(msg_lines)})

    if trade.topup_direction == "WILL_ADD":
        topup_label = (
            f"+ ₦{trade.topup_amount_ngn:,.0f} top-up"
            if trade.topup_amount_ngn is not None
            else "+ Cash top-up"
        )
    elif trade.topup_direction == "NEED_TOPUP":
        topup_label = (
            f"Wants +₦{trade.topup_amount_ngn:,.0f}"
            if trade.topup_amount_ngn is not None
            else "Top-up negotiable"
        )
    else:
        topup_label = "Even swap"

    boost_pkg = SWAP_BOOST_MAP.get(trade.boost_tier)
    boost_badge = boost_pkg["badge"] if (trade.is_boost_active and boost_pkg) else ("Boosted" if trade.is_boost_active else "")

    return {
        "obj": trade,
        "photos": photos,
        "photo_count": len(photos),
        "is_owner": request.user.is_authenticated and trade.owner_id == request.user.id,
        "offer_count": trade.proposals.count(),
        "poster_phone": poster_phone,
        "wa_url": wa_url,
        "topup_label": topup_label,
        "boost_badge": boost_badge,
        "detail_url": reverse("swap:detail", kwargs={"trade_id": trade.id}),
        "default_chat_text": (
            f"Hi {trade.owner.first_name or trade.owner.username}, I'm interested in swapping for your "
            f"{trade.have_item} (wanting {trade.want_item}) on NaijaSale Swap Community."
        ),
    }


def _safe_swap_redirect(request, fallback_trade_id=None):
    next_path = (request.POST.get("next_url") or "").strip()
    if next_path.startswith("/") and not next_path.startswith("//"):
        return redirect(next_path)
    if fallback_trade_id:
        return redirect("swap:detail", trade_id=fallback_trade_id)
    return redirect("swap:community")


def swap_community_view(request):
    """Public free Swap & Trade-In Community feed with category icon filters and top boost ranking."""
    site_settings = SiteSetting.objects.first()
    q = request.GET.get("q", "").strip().lower()
    filter_tag = request.GET.get("filter", "all").strip().lower()
    sort_tag = request.GET.get("sort", "default").strip().lower()

    qs = (
        TradeInListing.objects.select_related("owner")
        .prefetch_related("proposals__proposer", "gallery_photos")
        .filter(status="OPEN")
    )

    category_keywords = {
        "phones": ["iphone", "promax", "pro max", "samsung", "galaxy", "tecno", "infinix", "redmi", "xiaomi", "pixel", "itel", "oppo", "vivo", "phone", "11", "12", "13", "14", "15", "16"],
        "laptops": ["laptop", "macbook", "mac", "hp", "dell", "lenovo", "thinkpad", "asus", "acer", "elitebook", "pc", "ipad"],
        "cars": ["car", "toyota", "honda", "lexus", "benz", "mercedes", "camry", "corolla", "accord", "suv", "hyundai", "kia", "ford", "bus", "bike"],
        "properties": ["house", "flat", "apartment", "land", "plot", "shop", "office", "duplex", "bungalow", "selfcon", "room"],
        "fashion": ["shoe", "sneaker", "bag", "watch", "cloth", "dress", "shirt", "jean", "wig", "hair", "gold", "chain", "perfume"],
        "furniture": ["chair", "sofa", "couch", "bed", "mattress", "table", "desk", "wardrobe", "cabinet", "shelf", "tv", "fridge", "ac"],
    }

    if filter_tag == "direct":
        qs = qs.filter(topup_direction="NONE")
    elif filter_tag in category_keywords:
        keyword_q = Q()
        for kw in category_keywords[filter_tag]:
            keyword_q |= (
                Q(have_item__icontains=kw)
                | Q(want_item__icontains=kw)
                | Q(details__icontains=kw)
            )
        qs = qs.filter(keyword_q)

    if sort_tag == "newest":
        qs = qs.order_by("-created_at")
    else:
        qs = _rank_swap_queryset(qs)

    raw_trades = list(qs[:40])
    if q:
        raw_trades = [
            t for t in raw_trades
            if q in t.have_item.lower()
            or q in t.want_item.lower()
            or q in t.details.lower()
            or q in t.location_text.lower()
            or q in t.owner.username.lower()
            or q in (t.owner.first_name or "").lower()
        ]

    enriched_trades = [_build_enriched_trade_row(request, trade) for trade in raw_trades]

    context = {
        "site_settings": site_settings,
        "enriched_trades": enriched_trades,
        "total_count": len(enriched_trades),
        "search_query": request.GET.get("q", "").strip(),
        "active_filter": filter_tag,
        "active_sort": sort_tag,
    }
    return render(request, "premium/swap_community.html", context)


def swap_detail_view(request, trade_id):
    """Dedicated lightweight detail page for a single swap listing."""
    site_settings = SiteSetting.objects.first()
    trade = get_object_or_404(
        TradeInListing.objects.select_related("owner").prefetch_related("proposals__proposer", "gallery_photos"),
        id=trade_id,
    )
    row = _build_enriched_trade_row(request, trade)

    similar_qs = _rank_swap_queryset(
        TradeInListing.objects.select_related("owner")
        .prefetch_related("proposals__proposer", "gallery_photos")
        .filter(status="OPEN")
        .exclude(id=trade.id)
    )[:4]
    similar_swaps = [_build_enriched_trade_row(request, item) for item in similar_qs]

    wallet_balance = None
    if row["is_owner"]:
        wallet, _ = UserWallet.objects.get_or_create(user=request.user)
        wallet_balance = wallet.balance

    return render(
        request,
        "premium/swap_detail.html",
        {
            "site_settings": site_settings,
            "row": row,
            "trade": trade,
            "similar_swaps": similar_swaps,
            "wallet_balance": wallet_balance,
            "boost_packages": SWAP_BOOST_PACKAGES,
        },
    )


@login_required
@require_POST
def post_swap_deal_view(request):
    """Free swap posting from the /swap/ community page with compressed WebP photos."""
    have_item = request.POST.get("have_item", "").strip()
    want_item = request.POST.get("want_item", "").strip()
    condition = request.POST.get("condition", "Foreign Used (Tokunbo)").strip()
    details = request.POST.get("details", "").strip()
    topup_direction = request.POST.get("topup_direction", "NONE").strip()
    location_text = request.POST.get("location_text", "").strip()
    contact_phone = request.POST.get("contact_phone", "").strip()
    raw_topup = request.POST.get("topup_amount_ngn", "").replace(",", "").strip()
    uploaded_imgs = request.FILES.getlist("item_images")[:5]

    if len(have_item) < 3 or len(want_item) < 3:
        messages.error(request, "Enter both the item you have and what you want to swap for.")
        return redirect("swap:community")

    if topup_direction not in ("NONE", "WILL_ADD", "NEED_TOPUP"):
        topup_direction = "NONE"

    topup_val = None
    if raw_topup and topup_direction != "NONE":
        try:
            topup_val = Decimal(raw_topup)
        except Exception:
            topup_val = None

    compressed_files = [_compress_swap_photo(img_file, request.user) for img_file in uploaded_imgs]
    first_img = compressed_files[0] if compressed_files else None

    trade = TradeInListing.objects.create(
        owner=request.user,
        have_item=have_item[:140],
        want_item=want_item[:140],
        item_image=first_img,
        contact_phone=contact_phone[:40],
        condition=condition[:60],
        details=(details or f"{have_item} ready for clean swap.")[:1000],
        topup_direction=topup_direction,
        topup_amount_ngn=topup_val,
        location_text=location_text[:120],
    )

    for idx, c_file in enumerate(compressed_files):
        c_file.seek(0)
        TradeInPhoto.objects.create(
            trade_in=trade,
            image=c_file,
            order=idx,
        )

    messages.success(request, "Your swap deal is now live with fast compressed photos!")
    return redirect("swap:community")


@login_required
@require_POST
def edit_swap_deal_view(request, trade_id):
    """Poster-only edit action for swap details, terms, and photos."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, owner=request.user)

    have_item = request.POST.get("have_item", "").strip()
    want_item = request.POST.get("want_item", "").strip()
    condition = request.POST.get("condition", trade_obj.condition).strip()
    details = request.POST.get("details", "").strip()
    topup_direction = request.POST.get("topup_direction", trade_obj.topup_direction).strip()
    location_text = request.POST.get("location_text", "").strip()
    contact_phone = request.POST.get("contact_phone", "").strip()
    raw_topup = request.POST.get("topup_amount_ngn", "").replace(",", "").strip()
    uploaded_imgs = request.FILES.getlist("item_images")[:5]

    if len(have_item) < 3 or len(want_item) < 3:
        messages.error(request, "Enter both the item you have and what you want.")
        return _safe_swap_redirect(request, trade_id)

    if topup_direction not in ("NONE", "WILL_ADD", "NEED_TOPUP"):
        topup_direction = "NONE"

    if topup_direction == "NONE":
        topup_val = None
    elif raw_topup:
        try:
            topup_val = Decimal(raw_topup)
        except Exception:
            topup_val = trade_obj.topup_amount_ngn
    else:
        topup_val = trade_obj.topup_amount_ngn

    trade_obj.have_item = have_item[:140]
    trade_obj.want_item = want_item[:140]
    trade_obj.condition = condition[:60]
    trade_obj.details = (details or trade_obj.details)[:1000]
    trade_obj.topup_direction = topup_direction
    trade_obj.topup_amount_ngn = topup_val
    trade_obj.location_text = location_text[:120]
    trade_obj.contact_phone = contact_phone[:40]

    if uploaded_imgs:
        compressed_files = [_compress_swap_photo(img_file, request.user) for img_file in uploaded_imgs]
        compressed_files[0].seek(0)
        trade_obj.item_image = compressed_files[0]
        trade_obj.gallery_photos.all().delete()
        for idx, c_file in enumerate(compressed_files):
            c_file.seek(0)
            TradeInPhoto.objects.create(
                trade_in=trade_obj,
                image=c_file,
                order=idx,
            )

    trade_obj.save()
    messages.success(request, "Swap deal updated!")
    return _safe_swap_redirect(request, trade_id)


@login_required
@require_POST
def boost_swap_with_wallet_view(request, trade_id):
    """Poster-only boost action funded directly from the user's account wallet balance."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, owner=request.user, status="OPEN")
    tier_key = (request.POST.get("boost_tier") or "LIFT_24H").strip().upper()
    pkg = SWAP_BOOST_MAP.get(tier_key)
    if not pkg:
        messages.error(request, "Please select a valid boost package.")
        return _safe_swap_redirect(request, trade_id)

    with transaction.atomic():
        wallet, _ = UserWallet.objects.select_for_update().get_or_create(user=request.user)
        locked_trade = TradeInListing.objects.select_for_update().get(pk=trade_obj.pk)

        if wallet.balance < pkg["price"]:
            shortfall = pkg["price"] - wallet.balance
            messages.error(
                request,
                f"Insufficient wallet balance (₦{wallet.balance:,.0f}) for {pkg['label']} "
                f"(₦{pkg['price']:,.0f}). Top up at least ₦{shortfall:,.0f} first.",
            )
            return _safe_swap_redirect(request, trade_id)

        balance_before = wallet.balance
        wallet.balance = balance_before - pkg["price"]
        wallet.save(update_fields=["balance", "updated_at"])

        WalletTransaction.objects.create(
            wallet=wallet,
            user=request.user,
            reference=f"SWAPBOOST-{uuid.uuid4().hex[:10].upper()}",
            tx_type="DEBIT",
            amount=pkg["price"],
            balance_before=balance_before,
            balance_after=wallet.balance,
            description=f"Swap Boost ({pkg['label']}): {locked_trade.have_item}",
            status="COMPLETED",
        )

        now = timezone.now()
        base_expiry = (
            locked_trade.boost_expires_at
            if locked_trade.boost_expires_at and locked_trade.boost_expires_at > now
            else now
        )
        locked_trade.boost_tier = tier_key
        locked_trade.boost_weight = max(int(locked_trade.boost_weight or 0), pkg["weight"])
        locked_trade.boost_started_at = now
        locked_trade.boost_expires_at = base_expiry + timezone.timedelta(hours=pkg["hours"])
        locked_trade.save(
            update_fields=[
                "boost_tier",
                "boost_weight",
                "boost_started_at",
                "boost_expires_at",
                "updated_at",
            ]
        )

    messages.success(
        request,
        f"Boosted to the top with {pkg['label']} (₦{pkg['price']:,.0f} deducted from wallet).",
    )
    return _safe_swap_redirect(request, trade_id)


@login_required
@require_POST
def delete_swap_deal_view(request, trade_id):
    """Poster-only delete action for a swap listing."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, owner=request.user)
    trade_obj.delete()
    messages.success(request, "Swap listing deleted.")
    return redirect("swap:community")


@login_required
@require_POST
def send_direct_swap_message_view(request, trade_id):
    """Sends a direct website inbox message to the swap post owner."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, status="OPEN")
    if trade_obj.owner == request.user:
        messages.error(request, "You cannot send a direct swap message to your own post.")
        return _safe_swap_redirect(request, trade_id)

    body_text = request.POST.get("message_body", "").strip()
    if len(body_text) < 2:
        messages.error(request, "Please write a message before sending.")
        return _safe_swap_redirect(request, trade_id)

    detail_url = request.build_absolute_uri(reverse("swap:detail", kwargs={"trade_id": trade_obj.id}))
    full_msg = f"[Swap: {trade_obj.have_item} -> {trade_obj.want_item}]\n{body_text}\nLink: {detail_url}"

    try:
        _create_marketplace_message_safe(request.user, trade_obj.owner, full_msg)
        messages.success(request, f"Direct message sent to {trade_obj.owner.first_name or trade_obj.owner.username}!")
    except Exception:
        TradeInProposal.objects.create(
            trade_in=trade_obj,
            proposer=request.user,
            offered_item=f"Direct Inquiry ({trade_obj.want_item})"[:140],
            cash_difference_ngn=Decimal("0.00"),
            message=body_text[:600],
        )
        messages.success(request, f"Your direct message was delivered privately to {trade_obj.owner.first_name or trade_obj.owner.username}!")

    return _safe_swap_redirect(request, trade_id)


@login_required
@require_POST
def propose_swap_view(request, trade_id):
    """Submit a swap offer on an open community trade deal."""
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, status="OPEN")
    if trade_obj.owner == request.user:
        messages.error(request, "You cannot propose a swap on your own deal.")
        return _safe_swap_redirect(request, trade_id)

    offered_item = request.POST.get("offered_item", "").strip()
    message_text = request.POST.get("message", "").strip()
    contact_phone = request.POST.get("contact_phone", "").strip()
    raw_cash = request.POST.get("cash_difference_ngn", "0").replace(",", "").strip()

    if len(offered_item) < 3 or len(message_text) < 3:
        messages.error(request, "Enter your swap item and a quick condition note.")
        return _safe_swap_redirect(request, trade_id)

    try:
        cash_diff = Decimal(raw_cash or "0")
    except Exception:
        cash_diff = Decimal("0.00")

    TradeInProposal.objects.create(
        trade_in=trade_obj,
        proposer=request.user,
        offered_item=offered_item[:140],
        cash_difference_ngn=cash_diff,
        message=message_text[:600],
        contact_phone=contact_phone[:40],
    )
    messages.success(request, f"Swap offer sent to {trade_obj.owner.username}!")
    return _safe_swap_redirect(request, trade_id)


@login_required
@require_POST
def mark_swap_completed_view(request, trade_id):
    trade_obj = get_object_or_404(TradeInListing, id=trade_id, owner=request.user)
    trade_obj.status = "SWAPPED"
    trade_obj.save(update_fields=["status"])
    messages.success(request, "Marked as Swapped.")
    return _safe_swap_redirect(request, trade_id)