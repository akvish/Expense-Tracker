from decimal import Decimal
from django.db import migrations
from django.utils.text import slugify


DEFAULT_CATEGORIES = [
    {'name': 'Food & Dining', 'icon': 'utensils', 'color': '#f97316', 'monthly_budget': Decimal('450.00')},
    {'name': 'Transport', 'icon': 'car', 'color': '#0ea5e9', 'monthly_budget': Decimal('200.00')},
    {'name': 'Housing & Rent', 'icon': 'home', 'color': '#6366f1', 'monthly_budget': Decimal('800.00')},
    {'name': 'Utilities', 'icon': 'zap', 'color': '#eab308', 'monthly_budget': Decimal('180.00')},
    {'name': 'Shopping', 'icon': 'shopping-bag', 'color': '#ec4899', 'monthly_budget': Decimal('250.00')},
    {'name': 'Health', 'icon': 'heart', 'color': '#10b981', 'monthly_budget': Decimal('150.00')},
    {'name': 'Entertainment', 'icon': 'film', 'color': '#8b5cf6', 'monthly_budget': Decimal('120.00')},
    {'name': 'Subscriptions', 'icon': 'repeat', 'color': '#14b8a6', 'monthly_budget': Decimal('80.00')},
    {'name': 'Other', 'icon': 'tag', 'color': '#64748b', 'monthly_budget': None},
]


def seed_defaults(apps, schema_editor):
    Category = apps.get_model('expenses', 'Category')
    TrackerSettings = apps.get_model('expenses', 'TrackerSettings')

    TrackerSettings.objects.get_or_create(
        pk=1,
        defaults={
            'currency_code': 'USD',
            'currency_symbol': '$',
            'overall_monthly_budget': Decimal('2000.00'),
        },
    )

    if not Category.objects.exists():
        for item in DEFAULT_CATEGORIES:
            Category.objects.create(
                slug=slugify(item['name']),
                is_default=True,
                **item,
            )


def unseed_defaults(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('expenses', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed_defaults, unseed_defaults),
    ]
