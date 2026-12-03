import uuid
from decimal import Decimal
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class ProPlan(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, default="NaijaSale Pro Monthly")
    slug = models.SlugField(max_length=120, unique=True, default="pro-monthly")
    price_ngn = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("3500.00"))
    duration_days = models.PositiveIntegerField(default=30)
    monthly_ai_credits = models.PositiveIntegerField(
        default=60,
        help_text="Total AI generations/assistant queries allowed per billing cycle",
    )
    description = models.TextField(
        default="AI Advert Writer, AI Shopping Assistant, Voice Search & Priority Marketplace Tools."
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["price_ngn"]
        verbose_name = "NaijaSale Pro Plan"
        verbose_name_plural = "NaijaSale Pro Plans"

    def __str__(self):
        return f"{self.name} — ₦{self.price_ngn:,.0f} ({self.monthly_ai_credits} AI credits)"


class UserProMembership(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="pro_membership",
    )
    plan = models.ForeignKey(
        ProPlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="memberships",
    )
    credits_remaining = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Pro Membership"
        verbose_name_plural = "User Pro Memberships"

    @property
    def is_pro_active(self) -> bool:
        if not self.expires_at:
            return False
        return timezone.now() < self.expires_at

    def has_credits(self, cost: int = 1) -> bool:
        return self.is_pro_active and self.credits_remaining >= cost

    def consume_credit(self, cost: int = 1) -> bool:
        if not self.has_credits(cost):
            return False
        self.credits_remaining -= cost
        self.save(update_fields=["credits_remaining", "updated_at"])
        return True

    def activate_plan(self, plan: ProPlan):
        now = timezone.now()
        was_active = self.is_pro_active
        base_time = self.expires_at if was_active else now
        self.plan = plan
        self.starts_at = now
        self.expires_at = base_time + timezone.timedelta(days=plan.duration_days)
        self.credits_remaining = (
            self.credits_remaining + plan.monthly_ai_credits
            if was_active
            else plan.monthly_ai_credits
        )
        self.save()

    def __str__(self):
        status = "ACTIVE" if self.is_pro_active else "INACTIVE"
        return f"{self.user.username} — {status} ({self.credits_remaining} credits)"


class AIUsageLog(models.Model):
    TOOL_CHOICES = (
        ("ad_writer", "AI Advert Writer"),
        ("shopping_assistant", "AI Shopping Assistant"),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="ai_usage_logs")
    tool = models.CharField(max_length=30, choices=TOOL_CHOICES, db_index=True)
    prompt_text = models.TextField()
    response_summary = models.TextField(blank=True)
    credits_used = models.PositiveSmallIntegerField(default=1)
    used_fallback = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "AI Usage Log"
        verbose_name_plural = "AI Usage Logs"

    def __str__(self):
        return f"{self.user.username} [{self.get_tool_display()}] @ {self.created_at.strftime('%Y-%m-%d %H:%M')}"


class BuyerRequest(models.Model):
    STATUS_CHOICES = (
        ("OPEN", "Open"),
        ("FULFILLED", "Fulfilled"),
        ("CLOSED", "Closed"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    buyer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="buyer_requests",
    )
    title = models.CharField(max_length=140)
    category_name = models.CharField(max_length=100, blank=True)
    details = models.TextField(max_length=1000)
    budget_ngn = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    location_text = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="OPEN", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Buyer Request"
        verbose_name_plural = "Buyer Requests"

    def __str__(self):
        return f"{self.title} ({self.buyer.username})"


class BuyerRequestOffer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    buyer_request = models.ForeignKey(
        BuyerRequest,
        on_delete=models.CASCADE,
        related_name="offers",
    )
    seller = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="submitted_request_offers",
    )
    offer_price_ngn = models.DecimalField(max_digits=12, decimal_places=2)
    message = models.TextField(max_length=600)
    contact_phone = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Buyer Request Offer"
        verbose_name_plural = "Buyer Request Offers"

    def __str__(self):
        return f"Offer by {self.seller.username} on {self.buyer_request.title}"


class TradeInListing(models.Model):
    STATUS_CHOICES = (
        ("OPEN", "Open for Swap"),
        ("SWAPPED", "Swapped"),
        ("CLOSED", "Closed"),
    )

    TOPUP_CHOICES = (
        ("NONE", "Direct Swap (No Cash)"),
        ("WILL_ADD", "I Will Add Cash Top-Up"),
        ("NEED_TOPUP", "Buyer Must Add Cash Top-Up"),
    )

    BOOST_TIER_CHOICES = (
        ("NONE", "Standard"),
        ("LIFT_24H", "Top Lift (24h)"),
        ("SPOTLIGHT_72H", "Spotlight Top (72h)"),
        ("MEGA_7D", "Mega Top Push (7d)"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="trade_in_listings",
    )
    have_item = models.CharField(max_length=140, help_text="Item you currently have")
    want_item = models.CharField(max_length=140, help_text="Item you want in exchange")
    item_image = models.ImageField(upload_to="swap_items/", blank=True, null=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    condition = models.CharField(max_length=60, default="Foreign Used (Tokunbo)")
    details = models.TextField(max_length=1000)
    topup_direction = models.CharField(max_length=20, choices=TOPUP_CHOICES, default="NONE")
    topup_amount_ngn = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    location_text = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="OPEN", db_index=True)

    boost_tier = models.CharField(max_length=20, choices=BOOST_TIER_CHOICES, default="NONE", db_index=True)
    boost_weight = models.PositiveSmallIntegerField(default=0, db_index=True)
    boost_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    boost_started_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-boost_weight", "-boost_started_at", "-created_at"]
        verbose_name = "Trade-In Listing"
        verbose_name_plural = "Trade-In Listings"

    @property
    def is_boost_active(self) -> bool:
        return bool(
            self.boost_tier != "NONE"
            and self.boost_weight > 0
            and self.boost_expires_at
            and timezone.now() < self.boost_expires_at
        )

    def __str__(self):
        return f"{self.have_item} -> {self.want_item} ({self.owner.username})"


class TradeInPhoto(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trade_in = models.ForeignKey(
        TradeInListing,
        on_delete=models.CASCADE,
        related_name="gallery_photos",
    )
    image = models.ImageField(upload_to="swap_items/")
    order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "created_at"]
        verbose_name = "Trade-In Photo"
        verbose_name_plural = "Trade-In Photos"

    def __str__(self):
        return f"Photo {self.order + 1} for {self.trade_in.have_item}"


class TradeInProposal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trade_in = models.ForeignKey(
        TradeInListing,
        on_delete=models.CASCADE,
        related_name="proposals",
    )
    proposer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="submitted_trade_proposals",
    )
    offered_item = models.CharField(max_length=140)
    cash_difference_ngn = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    message = models.TextField(max_length=600)
    contact_phone = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Trade-In Proposal"
        verbose_name_plural = "Trade-In Proposals"

    def __str__(self):
        return f"Swap proposal by {self.proposer.username} on {self.trade_in.have_item}"