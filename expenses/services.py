import calendar
import datetime
import re
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Q, Sum
from django.db.models.functions import ExtractMonth, ExtractYear
from django.utils import timezone

from .models import Category, CreditCard, Expense, TrackerSettings

DEFAULT_CATEGORIES = [
    {'name': 'Food & Dining', 'icon': 'utensils', 'color': '#f97316'},
    {'name': 'Transport', 'icon': 'car', 'color': '#0ea5e9'},
    {'name': 'Housing & Rent', 'icon': 'home', 'color': '#6366f1'},
    {'name': 'Utilities', 'icon': 'zap', 'color': '#eab308'},
    {'name': 'Shopping', 'icon': 'shopping-bag', 'color': '#ec4899'},
    {'name': 'Health', 'icon': 'heart', 'color': '#10b981'},
    {'name': 'Entertainment', 'icon': 'film', 'color': '#8b5cf6'},
    {'name': 'Subscriptions', 'icon': 'repeat', 'color': '#14b8a6'},
    {'name': 'Other', 'icon': 'tag', 'color': '#64748b'},
]

CURRENCY_OPTIONS = [
    {'code': 'USD', 'symbol': '$', 'label': 'USD ($)'},
    {'code': 'INR', 'symbol': '₹', 'label': 'INR (₹)'},
    {'code': 'EUR', 'symbol': '€', 'label': 'EUR (€)'},
    {'code': 'GBP', 'symbol': '£', 'label': 'GBP (£)'},
    {'code': 'JPY', 'symbol': '¥', 'label': 'JPY (¥)'},
    {'code': 'CAD', 'symbol': 'CA$', 'label': 'CAD (CA$)'},
    {'code': 'AUD', 'symbol': 'A$', 'label': 'AUD (A$)'},
]

HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


def ensure_default_data():
    """Create default settings and categories if none exist yet."""
    TrackerSettings.get_solo()
    if not Category.objects.exists():
        for item in DEFAULT_CATEGORIES:
            Category.objects.create(is_default=True, **item)


def parse_month_param(month_str):
    """Parse 'YYYY-MM' or 'all'. Returns (mode, year, month, normalized_str)."""
    if month_str == 'all':
        return 'all', None, None, 'all'
    if month_str and re.match(r'^\d{4}-\d{2}$', month_str):
        year, month = map(int, month_str.split('-'))
        if 1970 <= year <= 2100 and 1 <= month <= 12:
            return 'month', year, month, f'{year:04d}-{month:02d}'
    today = timezone.localdate()
    return 'month', today.year, today.month, f'{today.year:04d}-{today.month:02d}'


def previous_month(year, month):
    if month == 1:
        return year - 1, 12
    return year, month - 1


def next_month(year, month):
    if month == 12:
        return year + 1, 1
    return year, month + 1


def get_card_cycle_window(card, year, month):
    """Compute (cycle_start, cycle_end, payment_due_date) for a card's statement month."""
    start_day = card.billing_cycle_start_day
    if start_day <= 1:
        cycle_start = datetime.date(year, month, 1)
        cycle_end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    else:
        py, pm = previous_month(year, month)
        clamped_start = min(start_day, calendar.monthrange(py, pm)[1])
        cycle_start = datetime.date(py, pm, clamped_start)
        next_start = datetime.date(
            year,
            month,
            min(start_day, calendar.monthrange(year, month)[1]),
        )
        cycle_end = next_start - datetime.timedelta(days=1)

    due_day = card.payment_due_day
    if due_day > cycle_end.day:
        due_y, due_m = cycle_end.year, cycle_end.month
    else:
        due_y, due_m = next_month(cycle_end.year, cycle_end.month)
    clamped_due = min(due_day, calendar.monthrange(due_y, due_m)[1])
    payment_due_date = datetime.date(due_y, due_m, clamped_due)
    return cycle_start, cycle_end, payment_due_date


def _apply_period_filter(qs, mode, year, month, basis, credit_card_id):
    if mode != 'month':
        if credit_card_id:
            return qs.filter(credit_card_id=credit_card_id)
        return qs

    if basis == 'cycle':
        if credit_card_id:
            card = CreditCard.objects.filter(pk=credit_card_id).first()
            if card:
                c_start, c_end, _ = get_card_cycle_window(card, year, month)
                return qs.filter(credit_card_id=credit_card_id, date__gte=c_start, date__lte=c_end)
            return qs.filter(credit_card_id=credit_card_id, date__year=year, date__month=month)

        cycle_q = Q(credit_card__isnull=True, date__year=year, date__month=month)
        for card in CreditCard.objects.all():
            c_start, c_end, _ = get_card_cycle_window(card, year, month)
            cycle_q |= Q(credit_card=card, date__gte=c_start, date__lte=c_end)
        return qs.filter(cycle_q)

    # Calendar month mode
    qs = qs.filter(date__year=year, date__month=month)
    if credit_card_id:
        qs = qs.filter(credit_card_id=credit_card_id)
    return qs


def filter_expenses(params):
    """Apply query filters (including billing cycle basis) to Expense queryset."""
    mode, year, month, normalized_month = parse_month_param(params.get('month'))
    basis = params.get('basis', '').strip().lower()
    if basis not in ('cycle', 'calendar'):
        basis = 'cycle'

    credit_card_param = params.get('credit_card')
    credit_card_id = (
        int(credit_card_param)
        if credit_card_param and str(credit_card_param).isdigit()
        else None
    )

    qs = Expense.objects.select_related('category', 'credit_card').all()
    qs = _apply_period_filter(qs, mode, year, month, basis, credit_card_id)

    category_id = params.get('category')
    if category_id and str(category_id).isdigit():
        qs = qs.filter(category_id=int(category_id))

    payment_method = params.get('payment_method', '').strip()
    valid_methods = {choice[0] for choice in Expense.PAYMENT_METHOD_CHOICES}
    if payment_method in valid_methods:
        qs = qs.filter(payment_method=payment_method)

    recurring = params.get('recurring', '').strip().lower()
    if recurring in ('true', '1', 'yes'):
        qs = qs.filter(is_recurring=True)
    elif recurring in ('false', '0', 'no'):
        qs = qs.filter(is_recurring=False)

    search = params.get('q', '').strip()
    if search:
        qs = qs.filter(Q(title__icontains=search) | Q(notes__icontains=search))

    return qs, {
        'mode': mode,
        'year': year,
        'month': month,
        'month_str': normalized_month,
        'basis': basis,
        'credit_card': credit_card_id,
        'category': int(category_id) if category_id and str(category_id).isdigit() else None,
        'payment_method': payment_method if payment_method in valid_methods else '',
        'q': search,
        'recurring': recurring,
    }


def serialize_category(cat):
    return {
        'id': cat.id,
        'name': cat.name,
        'slug': cat.slug,
        'icon': cat.icon,
        'color': cat.color,
        'is_default': cat.is_default,
    }


def serialize_credit_card(card, year=None, month=None):
    today = timezone.localdate()
    ref_year = year or today.year
    ref_month = month or today.month
    c_start, c_end, due_date = get_card_cycle_window(card, ref_year, ref_month)

    agg = Expense.objects.filter(
        credit_card=card,
        date__gte=c_start,
        date__lte=c_end,
    ).aggregate(total=Sum('amount'), count=Count('id'))

    return {
        'id': card.id,
        'name': card.name,
        'last_four': card.last_four,
        'billing_cycle_start_day': card.billing_cycle_start_day,
        'payment_due_day': card.payment_due_day,
        'has_statement_password': bool(card.statement_password),
        'color': card.color,
        'cycle_start': c_start.isoformat(),
        'cycle_end': c_end.isoformat(),
        'cycle_label': f'{c_start.strftime("%b %d")} – {c_end.strftime("%b %d, %Y")}',
        'payment_due_date': due_date.isoformat(),
        'payment_due_label': due_date.strftime('%b %d, %Y'),
        'days_until_due': (due_date - today).days,
        'cycle_spend': float(agg['total'] or Decimal('0.00')),
        'cycle_tx_count': agg['count'] or 0,
    }


def serialize_expense(exp):
    return {
        'id': exp.id,
        'title': exp.title,
        'amount': float(exp.amount),
        'category_id': exp.category_id,
        'category_name': exp.category.name,
        'category_color': exp.category.color,
        'category_icon': exp.category.icon,
        'credit_card_id': exp.credit_card_id,
        'credit_card_name': exp.credit_card.name if exp.credit_card else None,
        'credit_card_color': exp.credit_card.color if exp.credit_card else None,
        'date': exp.date.isoformat(),
        'payment_method': exp.payment_method,
        'payment_method_label': exp.get_payment_method_display(),
        'notes': exp.notes,
        'is_recurring': exp.is_recurring,
        'created_at': exp.created_at.isoformat(),
    }


def serialize_settings(settings_obj):
    return {
        'currency_code': settings_obj.currency_code,
        'currency_symbol': settings_obj.currency_symbol,
    }


def build_summary(filtered_qs, filter_meta):
    """Aggregate KPIs, credit card billing cycle spend, category breakdown, and trends."""
    agg = filtered_qs.aggregate(total=Sum('amount'), count=Count('id'))
    total_spent = agg['total'] or Decimal('0.00')
    tx_count = agg['count'] or 0
    avg_expense = (total_spent / tx_count) if tx_count > 0 else Decimal('0.00')

    today = timezone.localdate()
    ref_year = filter_meta['year'] or today.year
    ref_month = filter_meta['month'] or today.month

    cards_summary = [
        serialize_credit_card(card, ref_year, ref_month)
        for card in CreditCard.objects.all()
    ]
    card_cycle_total = round(sum(c['cycle_spend'] for c in cards_summary), 2)

    upcoming_cards = sorted(
        [c for c in cards_summary if c['days_until_due'] >= 0],
        key=lambda c: c['payment_due_date'],
    )
    next_payment_due = upcoming_cards[0] if upcoming_cards else (cards_summary[0] if cards_summary else None)

    active_cycle_info = None
    if filter_meta['mode'] == 'month' and filter_meta['basis'] == 'cycle' and filter_meta['credit_card']:
        matched = next((c for c in cards_summary if c['id'] == filter_meta['credit_card']), None)
        if matched:
            active_cycle_info = {
                'card_name': matched['name'],
                'cycle_label': matched['cycle_label'],
                'payment_due_label': matched['payment_due_label'],
                'days_until_due': matched['days_until_due'],
            }

    prev_total = None
    month_change_pct = None
    if filter_meta['mode'] == 'month':
        py, pm = previous_month(filter_meta['year'], filter_meta['month'])
        prev_qs = _apply_period_filter(
            Expense.objects.all(),
            'month',
            py,
            pm,
            filter_meta['basis'],
            filter_meta['credit_card'],
        )
        prev_agg = prev_qs.aggregate(total=Sum('amount'))
        prev_total = prev_agg['total'] or Decimal('0.00')
        if prev_total > 0:
            month_change_pct = round(float((total_spent - prev_total) / prev_total * 100), 1)

    cat_rows = (
        filtered_qs.values(
            'category_id',
            'category__name',
            'category__color',
            'category__icon',
        )
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('-total')
    )
    category_breakdown = []
    for row in cat_rows:
        cat_total = row['total'] or Decimal('0.00')
        pct = round(float(cat_total / total_spent * 100), 1) if total_spent > 0 else 0.0
        category_breakdown.append({
            'id': row['category_id'],
            'name': row['category__name'],
            'color': row['category__color'],
            'icon': row['category__icon'],
            'total': float(cat_total),
            'count': row['count'],
            'pct': pct,
        })

    top_category = category_breakdown[0] if category_breakdown else None

    daily_trend = []
    if filter_meta['mode'] == 'month':
        if filter_meta['basis'] == 'cycle' and filter_meta['credit_card']:
            card = CreditCard.objects.filter(pk=filter_meta['credit_card']).first()
            if card:
                span_start, span_end, _ = get_card_cycle_window(card, filter_meta['year'], filter_meta['month'])
            else:
                span_start = datetime.date(filter_meta['year'], filter_meta['month'], 1)
                span_end = datetime.date(filter_meta['year'], filter_meta['month'], calendar.monthrange(filter_meta['year'], filter_meta['month'])[1])
        elif filter_meta['basis'] == 'cycle' and cards_summary:
            all_starts = [datetime.date.fromisoformat(c['cycle_start']) for c in cards_summary]
            all_ends = [datetime.date.fromisoformat(c['cycle_end']) for c in cards_summary]
            span_start = min(all_starts + [datetime.date(filter_meta['year'], filter_meta['month'], 1)])
            span_end = max(all_ends + [datetime.date(filter_meta['year'], filter_meta['month'], calendar.monthrange(filter_meta['year'], filter_meta['month'])[1])])
        else:
            span_start = datetime.date(filter_meta['year'], filter_meta['month'], 1)
            span_end = datetime.date(filter_meta['year'], filter_meta['month'], calendar.monthrange(filter_meta['year'], filter_meta['month'])[1])

        daily_map = {
            row['date']: float(row['total'])
            for row in filtered_qs.values('date').annotate(total=Sum('amount'))
        }
        cur = span_start
        while cur <= span_end:
            daily_trend.append({
                'label': cur.strftime('%b %d') if (span_end - span_start).days > 31 else str(cur.day),
                'date': cur.isoformat(),
                'total': daily_map.get(cur, 0.0),
            })
            cur += datetime.timedelta(days=1)
    else:
        recent_days = (
            filtered_qs.values('date')
            .annotate(total=Sum('amount'))
            .order_by('date')
        )
        for row in recent_days:
            daily_trend.append({
                'label': row['date'].strftime('%b %d'),
                'date': row['date'].isoformat(),
                'total': float(row['total']),
            })

    # 6-month trend ending at selected month (using the active spend basis)
    month_slots = []
    cy, cm = ref_year, ref_month
    for _ in range(6):
        month_slots.append((cy, cm))
        cy, cm = previous_month(cy, cm)
    month_slots.reverse()

    if filter_meta['basis'] == 'cycle' and CreditCard.objects.exists():
        monthly_trend = []
        for y, m in month_slots:
            m_qs = _apply_period_filter(
                Expense.objects.all(),
                'month',
                y,
                m,
                'cycle',
                filter_meta['credit_card'],
            )
            m_total = m_qs.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            monthly_trend.append({
                'month': f'{y:04d}-{m:02d}',
                'label': datetime.date(y, m, 1).strftime('%b %y'),
                'total': float(m_total),
            })
    else:
        start_date = datetime.date(month_slots[0][0], month_slots[0][1], 1)
        end_day = calendar.monthrange(month_slots[-1][0], month_slots[-1][1])[1]
        end_date = datetime.date(month_slots[-1][0], month_slots[-1][1], end_day)

        base_m_qs = Expense.objects.filter(date__gte=start_date, date__lte=end_date)
        if filter_meta['credit_card']:
            base_m_qs = base_m_qs.filter(credit_card_id=filter_meta['credit_card'])

        monthly_qs = (
            base_m_qs.annotate(y=ExtractYear('date'), m=ExtractMonth('date'))
            .values('y', 'm')
            .annotate(total=Sum('amount'))
        )
        monthly_map = {(row['y'], row['m']): float(row['total']) for row in monthly_qs}
        monthly_trend = [
            {
                'month': f'{y:04d}-{m:02d}',
                'label': datetime.date(y, m, 1).strftime('%b %y'),
                'total': monthly_map.get((y, m), 0.0),
            }
            for y, m in month_slots
        ]

    return {
        'total_spent': float(total_spent),
        'transaction_count': tx_count,
        'avg_expense': round(float(avg_expense), 2),
        'prev_month_total': float(prev_total) if prev_total is not None else None,
        'month_change_pct': month_change_pct,
        'top_category': top_category,
        'category_breakdown': category_breakdown,
        'daily_trend': daily_trend,
        'monthly_trend': monthly_trend,
        'cards_summary': cards_summary,
        'card_cycle_total': card_cycle_total,
        'next_payment_due': next_payment_due,
        'active_cycle_info': active_cycle_info,
    }


def parse_decimal(value, field_name, errors, allow_none=False, allow_negative=False):
    if value in (None, ''):
        if allow_none:
            return None
        errors[field_name] = 'This field is required.'
        return None
    try:
        dec = Decimal(str(value)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError, TypeError):
        errors[field_name] = 'Enter a valid monetary amount.'
        return None
    if dec == 0:
        errors[field_name] = 'Amount cannot be zero.'
        return None
    if not allow_negative and dec < 0:
        errors[field_name] = 'Amount must be greater than zero.'
        return None
    return dec


def parse_day_of_month(value, field_name, errors):
    try:
        day = int(value)
    except (ValueError, TypeError):
        errors[field_name] = 'Enter a day between 1 and 31.'
        return None
    if not 1 <= day <= 31:
        errors[field_name] = 'Day must be between 1 and 31.'
        return None
    return day


def parse_expense_payload(data):
    errors = {}
    cleaned = {}

    title = str(data.get('title', '')).strip()
    if not title:
        errors['title'] = 'Title is required.'
    elif len(title) > 150:
        errors['title'] = 'Title must be 150 characters or fewer.'
    else:
        cleaned['title'] = title

    amount = parse_decimal(data.get('amount'), 'amount', errors, allow_negative=True)
    if amount is not None:
        cleaned['amount'] = amount

    category_id = data.get('category_id')
    if not category_id:
        errors['category_id'] = 'Category is required.'
    else:
        try:
            cleaned['category'] = Category.objects.get(pk=int(category_id))
        except (Category.DoesNotExist, ValueError, TypeError):
            errors['category_id'] = 'Selected category does not exist.'

    credit_card_id = data.get('credit_card_id')
    if credit_card_id in (None, '', 0, '0'):
        cleaned['credit_card'] = None
    else:
        try:
            cleaned['credit_card'] = CreditCard.objects.get(pk=int(credit_card_id))
        except (CreditCard.DoesNotExist, ValueError, TypeError):
            errors['credit_card_id'] = 'Selected credit card does not exist.'

    date_val = data.get('date')
    if not date_val:
        cleaned['date'] = timezone.localdate()
    else:
        try:
            cleaned['date'] = datetime.date.fromisoformat(str(date_val))
        except ValueError:
            errors['date'] = 'Enter a valid date in YYYY-MM-DD format.'

    payment_method = str(data.get('payment_method', Expense.PAYMENT_CARD)).strip()
    valid_methods = {choice[0] for choice in Expense.PAYMENT_METHOD_CHOICES}
    if payment_method not in valid_methods:
        errors['payment_method'] = 'Invalid payment method.'
    else:
        cleaned['payment_method'] = payment_method

    cleaned['notes'] = str(data.get('notes', '') or '').strip()
    cleaned['is_recurring'] = bool(data.get('is_recurring', False))
    return cleaned, errors


def parse_category_payload(data, instance=None):
    errors = {}
    cleaned = {}

    name = str(data.get('name', '')).strip()
    if not name:
        errors['name'] = 'Category name is required.'
    elif len(name) > 60:
        errors['name'] = 'Category name must be 60 characters or fewer.'
    else:
        dup_qs = Category.objects.filter(name__iexact=name)
        if instance is not None:
            dup_qs = dup_qs.exclude(pk=instance.pk)
        if dup_qs.exists():
            errors['name'] = 'A category with this name already exists.'
        else:
            cleaned['name'] = name

    color = str(data.get('color', '#6366f1')).strip()
    if not HEX_COLOR_RE.match(color):
        errors['color'] = 'Use a valid 6-digit hex color (e.g. #6366f1).'
    else:
        cleaned['color'] = color

    icon = str(data.get('icon', 'tag')).strip()[:24] or 'tag'
    cleaned['icon'] = icon

    return cleaned, errors


def parse_credit_card_payload(data, instance=None):
    errors = {}
    cleaned = {}

    name = str(data.get('name', '')).strip()
    if not name:
        errors['name'] = 'Card name is required.'
    elif len(name) > 80:
        errors['name'] = 'Card name must be 80 characters or fewer.'
    else:
        dup_qs = CreditCard.objects.filter(name__iexact=name)
        if instance is not None:
            dup_qs = dup_qs.exclude(pk=instance.pk)
        if dup_qs.exists():
            errors['name'] = 'A credit card with this name already exists.'
        else:
            cleaned['name'] = name

    last_four = str(data.get('last_four', '') or '').strip()
    if last_four and (not last_four.isdigit() or len(last_four) != 4):
        errors['last_four'] = 'Last 4 digits must be exactly 4 numbers (or leave blank).'
    else:
        cleaned['last_four'] = last_four

    cycle_day = parse_day_of_month(
        data.get('billing_cycle_start_day'),
        'billing_cycle_start_day',
        errors,
    )
    if cycle_day is not None:
        cleaned['billing_cycle_start_day'] = cycle_day

    due_day = parse_day_of_month(
        data.get('payment_due_day'),
        'payment_due_day',
        errors,
    )
    if due_day is not None:
        cleaned['payment_due_day'] = due_day

    color = str(data.get('color', '#4f46e5')).strip()
    if not HEX_COLOR_RE.match(color):
        errors['color'] = 'Use a valid 6-digit hex color (e.g. #4f46e5).'
    else:
        cleaned['color'] = color

    if data.get('clear_statement_password'):
        cleaned['statement_password'] = ''
    elif 'statement_password' in data:
        pwd = str(data.get('statement_password') or '')
        if len(pwd) > 128:
            errors['statement_password'] = 'Statement password must be 128 characters or fewer.'
        elif pwd:
            cleaned['statement_password'] = pwd
        elif instance is None:
            cleaned['statement_password'] = ''

    return cleaned, errors


def parse_settings_payload(data):
    errors = {}
    cleaned = {}

    currency_code = str(data.get('currency_code', 'USD')).strip().upper()
    if not currency_code or len(currency_code) > 8:
        errors['currency_code'] = 'Enter a valid currency code (1-8 chars).'
    else:
        cleaned['currency_code'] = currency_code

    currency_symbol = str(data.get('currency_symbol', '$')).strip()
    if not currency_symbol or len(currency_symbol) > 8:
        errors['currency_symbol'] = 'Enter a valid currency symbol (1-8 chars).'
    else:
        cleaned['currency_symbol'] = currency_symbol

    return cleaned, errors
