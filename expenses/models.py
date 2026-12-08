from decimal import Decimal
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


class Category(models.Model):
    """Spending category."""

    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=70, unique=True, blank=True)
    icon = models.CharField(max_length=24, default='tag')
    color = models.CharField(max_length=7, default='#6366f1')
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Categories'

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name) or 'category'
            slug = base_slug
            counter = 1
            while Category.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                counter += 1
                slug = f'{base_slug}-{counter}'
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class CreditCard(models.Model):
    """Credit card billing cycle and payment date configuration."""

    name = models.CharField(max_length=80, unique=True)
    last_four = models.CharField(max_length=4, blank=True, default='')
    billing_cycle_start_day = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
    )
    payment_due_day = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
    )
    statement_password = models.CharField(max_length=128, blank=True, default='')
    color = models.CharField(max_length=7, default='#4f46e5')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        suffix = f' •••• {self.last_four}' if self.last_four else ''
        return f'{self.name}{suffix}'


class Expense(models.Model):
    """Individual expense entry stored persistently in PostgreSQL."""

    PAYMENT_CARD = 'card'
    PAYMENT_CASH = 'cash'
    PAYMENT_UPI = 'upi'
    PAYMENT_BANK = 'bank'
    PAYMENT_OTHER = 'other'

    PAYMENT_METHOD_CHOICES = [
        (PAYMENT_CARD, 'Card'),
        (PAYMENT_CASH, 'Cash'),
        (PAYMENT_UPI, 'UPI / Instant'),
        (PAYMENT_BANK, 'Bank Transfer'),
        (PAYMENT_OTHER, 'Other'),
    ]

    title = models.CharField(max_length=150)
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='expenses',
    )
    credit_card = models.ForeignKey(
        CreditCard,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='expenses',
    )
    date = models.DateField(default=timezone.localdate, db_index=True)
    payment_method = models.CharField(
        max_length=16,
        choices=PAYMENT_METHOD_CHOICES,
        default=PAYMENT_CARD,
    )
    notes = models.TextField(blank=True, default='')
    is_recurring = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-created_at']
        indexes = [
            models.Index(fields=['-date', '-created_at']),
            models.Index(fields=['category', 'date']),
            models.Index(fields=['credit_card', 'date']),
        ]

    def __str__(self):
        return f'{self.title} ({self.amount}) on {self.date}'


class TrackerSettings(models.Model):
    """Persistent user currency preferences."""

    currency_code = models.CharField(max_length=8, default='USD')
    currency_symbol = models.CharField(max_length=8, default='$')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Tracker Settings'
        verbose_name_plural = 'Tracker Settings'

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f'{self.currency_code} ({self.currency_symbol})'
