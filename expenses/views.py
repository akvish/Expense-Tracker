import csv
import json

from django.db import transaction
from django.db.models import ProtectedError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from .models import Category, CreditCard, Expense, TrackerSettings
from .pdf_parser import (
    PdfParseError,
    PdfPasswordError,
    extract_pdf_text,
    parse_statement_transactions,
    summarize_unmatched_sample,
)
from .services import (
    CURRENCY_OPTIONS,
    build_summary,
    ensure_default_data,
    filter_expenses,
    parse_category_payload,
    parse_credit_card_payload,
    parse_expense_payload,
    parse_month_param,
    parse_settings_payload,
    serialize_category,
    serialize_credit_card,
    serialize_expense,
    serialize_settings,
)


def _json_body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


@ensure_csrf_cookie
def dashboard(request):
    """Render the main Expense Tracker workspace."""
    ensure_default_data()
    filtered_qs, filter_meta = filter_expenses(request.GET)
    categories = [serialize_category(c) for c in Category.objects.all()]
    settings_data = serialize_settings(TrackerSettings.get_solo())
    summary = build_summary(filtered_qs, filter_meta)
    expenses_list = [serialize_expense(e) for e in filtered_qs[:250]]

    context = {
        'initial_state': {
            'expenses': expenses_list,
            'categories': categories,
            'credit_cards': summary['cards_summary'],
            'settings': settings_data,
            'summary': summary,
            'filters': {
                'month': filter_meta['month_str'],
                'basis': filter_meta['basis'],
                'credit_card': filter_meta['credit_card'] or '',
                'category': filter_meta['category'] or '',
                'payment_method': filter_meta['payment_method'],
                'q': filter_meta['q'],
                'recurring': filter_meta['recurring'],
            },
            'payment_methods': [
                {'value': val, 'label': label}
                for val, label in Expense.PAYMENT_METHOD_CHOICES
            ],
            'currency_options': CURRENCY_OPTIONS,
            'today': timezone.localdate().isoformat(),
        },
        'current_month': timezone.localdate().strftime('%Y-%m'),
    }
    return render(request, 'expenses/dashboard.html', context)


@require_http_methods(['GET', 'POST'])
def api_expenses(request):
    """List filtered expenses (with summary) or create a new expense."""
    ensure_default_data()
    if request.method == 'GET':
        filtered_qs, filter_meta = filter_expenses(request.GET)
        summary = build_summary(filtered_qs, filter_meta)
        return JsonResponse({
            'expenses': [serialize_expense(e) for e in filtered_qs[:500]],
            'summary': summary,
            'credit_cards': summary['cards_summary'],
            'filters': {
                'month': filter_meta['month_str'],
                'basis': filter_meta['basis'],
                'credit_card': filter_meta['credit_card'] or '',
                'category': filter_meta['category'] or '',
                'payment_method': filter_meta['payment_method'],
                'q': filter_meta['q'],
                'recurring': filter_meta['recurring'],
            },
        })

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_expense_payload(payload)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    expense = Expense.objects.create(**cleaned)
    return JsonResponse({'expense': serialize_expense(expense)}, status=201)


@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_expense_detail(request, expense_id):
    """Update or delete an existing expense."""
    expense = get_object_or_404(Expense, pk=expense_id)

    if request.method == 'DELETE':
        expense.delete()
        return JsonResponse({'deleted': True, 'id': expense_id})

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_expense_payload(payload)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    for field, val in cleaned.items():
        setattr(expense, field, val)
    expense.save()
    return JsonResponse({'expense': serialize_expense(expense)})


@require_http_methods(['GET', 'POST'])
def api_categories(request):
    """List all categories or create a new category."""
    ensure_default_data()
    if request.method == 'GET':
        return JsonResponse({
            'categories': [serialize_category(c) for c in Category.objects.all()],
        })

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_category_payload(payload)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    category = Category.objects.create(**cleaned)
    return JsonResponse({'category': serialize_category(category)}, status=201)


@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_category_detail(request, category_id):
    """Update or delete a category (blocked if expenses still reference it)."""
    category = get_object_or_404(Category, pk=category_id)

    if request.method == 'DELETE':
        try:
            category.delete()
        except ProtectedError:
            return JsonResponse(
                {'error': 'Cannot delete a category that still has expenses assigned.'},
                status=409,
            )
        return JsonResponse({'deleted': True, 'id': category_id})

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_category_payload(payload, instance=category)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    for field, val in cleaned.items():
        setattr(category, field, val)
    category.save()
    return JsonResponse({'category': serialize_category(category)})


@require_http_methods(['GET', 'POST'])
def api_credit_cards(request):
    """List all credit cards (with cycle spend for month) or create a new card."""
    _, year, month, _ = parse_month_param(request.GET.get('month'))
    if request.method == 'GET':
        return JsonResponse({
            'credit_cards': [
                serialize_credit_card(card, year, month)
                for card in CreditCard.objects.all()
            ],
        })

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_credit_card_payload(payload)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    card = CreditCard.objects.create(**cleaned)
    return JsonResponse({'credit_card': serialize_credit_card(card, year, month)}, status=201)


@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_credit_card_detail(request, card_id):
    """Update or delete a credit card (linked expenses keep their records with card cleared)."""
    card = get_object_or_404(CreditCard, pk=card_id)

    if request.method == 'DELETE':
        card.delete()
        return JsonResponse({'deleted': True, 'id': card_id})

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_credit_card_payload(payload, instance=card)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    for field, val in cleaned.items():
        setattr(card, field, val)
    card.save()
    _, year, month, _ = parse_month_param(request.GET.get('month'))
    return JsonResponse({'credit_card': serialize_credit_card(card, year, month)})


@require_http_methods(['GET', 'PUT', 'PATCH'])
def api_settings(request):
    """Read or update persistent currency settings."""
    settings_obj = TrackerSettings.get_solo()
    if request.method == 'GET':
        return JsonResponse({'settings': serialize_settings(settings_obj)})

    payload = _json_body(request)
    if payload is None:
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    cleaned, errors = parse_settings_payload(payload)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    for field, val in cleaned.items():
        setattr(settings_obj, field, val)
    settings_obj.save()
    return JsonResponse({'settings': serialize_settings(settings_obj)})


@require_http_methods(['GET'])
def export_csv(request):
    """Download filtered expenses as a CSV file."""
    filtered_qs, filter_meta = filter_expenses(request.GET)
    filename = f'expenses-{filter_meta["month_str"]}.csv'

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow(['Date', 'Title', 'Category', 'Amount', 'Payment Method', 'Credit Card', 'Recurring', 'Notes'])
    for exp in filtered_qs:
        writer.writerow([
            exp.date.isoformat(),
            exp.title,
            exp.category.name,
            f'{exp.amount:.2f}',
            exp.get_payment_method_display(),
            exp.credit_card.name if exp.credit_card else '',
            'Yes' if exp.is_recurring else 'No',
            exp.notes,
        ])
    return response


@require_http_methods(['POST'])
def api_import_pdf_statement(request):
    """Upload and parse a credit card PDF statement using saved or override password."""
    ensure_default_data()
    pdf_file = request.FILES.get('pdf_file')
    if not pdf_file:
        return JsonResponse({'error': 'Please choose a PDF statement file to upload.'}, status=400)

    if not pdf_file.name.lower().endswith('.pdf'):
        return JsonResponse({'error': 'Only .pdf files are supported.'}, status=400)

    if pdf_file.size > 15 * 1024 * 1024:
        return JsonResponse({'error': 'PDF file size must be 15 MB or smaller.'}, status=400)

    card = None
    card_id = request.POST.get('credit_card_id')
    if card_id and str(card_id).isdigit():
        card = CreditCard.objects.filter(pk=int(card_id)).first()

    override_password = request.POST.get('password', '')
    effective_password = override_password if override_password else (card.statement_password if card else '')

    try:
        default_text, layout_text, page_count = extract_pdf_text(pdf_file, password=effective_password)
    except PdfPasswordError as exc:
        return JsonResponse({'error': str(exc), 'needs_password': True}, status=400)
    except PdfParseError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    categories = [serialize_category(c) for c in Category.objects.all()]
    default_cat_id = request.POST.get('default_category_id')
    if default_cat_id and str(default_cat_id).isdigit() and any(c['id'] == int(default_cat_id) for c in categories):
        fallback_cat_id = int(default_cat_id)
    else:
        other_cat = next((c for c in categories if c['name'].lower() == 'other'), None)
        fallback_cat_id = other_cat['id'] if other_cat else (categories[0]['id'] if categories else None)

    credit_cards = [
        {'id': c.id, 'name': c.name, 'last_four': c.last_four}
        for c in CreditCard.objects.all()
    ]
    transactions = parse_statement_transactions(
        default_text,
        layout_text,
        categories,
        fallback_cat_id,
        credit_cards=credit_cards,
        default_card_id=card.id if card else None,
    )
    if not transactions:
        sample = summarize_unmatched_sample(layout_text or default_text)
        hint = f' Sample lines: {" | ".join(sample)}' if sample else ''
        return JsonResponse(
            {'error': f'PDF was decrypted and read, but no transaction lines matched.{hint}'},
            status=400,
        )

    return JsonResponse({
        'transactions': transactions,
        'page_count': page_count,
        'credit_card_id': card.id if card else None,
        'credit_card_name': card.name if card else None,
    })


@require_http_methods(['POST'])
def api_import_pdf_confirm(request):
    """Bulk-create reviewed transactions extracted from a PDF statement."""
    payload = _json_body(request)
    if payload is None or not isinstance(payload.get('items'), list):
        return JsonResponse({'error': 'Invalid import payload.'}, status=400)

    items = payload['items']
    if not items:
        return JsonResponse({'error': 'Select at least one transaction to import.'}, status=400)

    card_id = payload.get('credit_card_id')
    created_expenses = []
    validation_errors = []

    for idx, item in enumerate(items):
        cleaned, errors = parse_expense_payload({
            'title': item.get('title'),
            'amount': item.get('amount'),
            'category_id': item.get('category_id'),
            'credit_card_id': item.get('credit_card_id') or card_id,
            'date': item.get('date'),
            'payment_method': Expense.PAYMENT_CARD,
            'notes': item.get('notes', 'Imported from PDF statement'),
            'is_recurring': bool(item.get('is_recurring', False)),
        })
        if errors:
            validation_errors.append({'row': idx + 1, 'errors': errors})
        else:
            created_expenses.append(Expense(**cleaned))

    if validation_errors:
        return JsonResponse(
            {'error': f'Row {validation_errors[0]["row"]} has invalid data.', 'row_errors': validation_errors},
            status=400,
        )

    with transaction.atomic():
        Expense.objects.bulk_create(created_expenses)

    return JsonResponse({'imported_count': len(created_expenses)}, status=201)
