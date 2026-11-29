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
