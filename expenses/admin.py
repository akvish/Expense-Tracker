from django.contrib import admin
from .models import Category, CreditCard, Expense, TrackerSettings


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'icon', 'color', 'is_default')
    search_fields = ('name',)
    prepopulated_fields = {'slug': ('name',)}


@admin.register(CreditCard)
class CreditCardAdmin(admin.ModelAdmin):
    list_display = ('name', 'last_four', 'billing_cycle_start_day', 'payment_due_day', 'color')
    search_fields = ('name', 'last_four')
    exclude = ('statement_password',)


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ('title', 'amount', 'category', 'credit_card', 'date', 'payment_method', 'is_recurring')
    list_filter = ('category', 'credit_card', 'payment_method', 'is_recurring', 'date')
    search_fields = ('title', 'notes')
    date_hierarchy = 'date'


@admin.register(TrackerSettings)
class TrackerSettingsAdmin(admin.ModelAdmin):
    list_display = ('currency_code', 'currency_symbol', 'updated_at')
