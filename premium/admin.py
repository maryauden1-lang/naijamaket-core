from django.contrib import admin
from .models import (
    AIUsageLog,
    BuyerRequest,
    BuyerRequestOffer,
    ProPlan,
    TradeInListing,
    TradeInProposal,
    UserProMembership,
)


@admin.register(ProPlan)
class ProPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "price_ngn", "duration_days", "monthly_ai_credits", "is_active")
    list_filter = ("is_active",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(UserProMembership)
class UserProMembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "plan", "credits_remaining", "starts_at", "expires_at", "is_pro_active")
    search_fields = ("user__username", "user__email")
    list_filter = ("plan",)


@admin.register(AIUsageLog)
class AIUsageLogAdmin(admin.ModelAdmin):
    list_display = ("user", "tool", "credits_used", "used_fallback", "created_at")
    list_filter = ("tool", "used_fallback", "created_at")
    search_fields = ("user__username", "prompt_text")


@admin.register(BuyerRequest)
class BuyerRequestAdmin(admin.ModelAdmin):
    list_display = ("title", "buyer", "budget_ngn", "location_text", "status", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("title", "details", "location_text", "buyer__username")


@admin.register(BuyerRequestOffer)
class BuyerRequestOfferAdmin(admin.ModelAdmin):
    list_display = ("buyer_request", "seller", "offer_price_ngn", "contact_phone", "created_at")
    list_filter = ("created_at",)
    search_fields = ("buyer_request__title", "seller__username", "message")


@admin.register(TradeInListing)
class TradeInListingAdmin(admin.ModelAdmin):
    list_display = ("have_item", "want_item", "owner", "topup_direction", "topup_amount_ngn", "status", "created_at")
    list_filter = ("status", "topup_direction", "created_at")
    search_fields = ("have_item", "want_item", "details", "location_text", "owner__username")


@admin.register(TradeInProposal)
class TradeInProposalAdmin(admin.ModelAdmin):
    list_display = ("trade_in", "proposer", "offered_item", "cash_difference_ngn", "contact_phone", "created_at")
    list_filter = ("created_at",)
    search_fields = ("trade_in__have_item", "proposer__username", "offered_item")