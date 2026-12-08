import datetime
import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone
from pypdf import PdfReader


class PdfPasswordError(Exception):
    """Raised when a PDF is encrypted and password is missing or invalid."""


class PdfParseError(Exception):
    """Raised when a PDF cannot be read or contains no extractable text."""


MONTH_MAP = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'sept': 9, 'oct': 10, 'nov': 11, 'dec': 12,
}

SUMMARY_SKIP_KEYWORDS = (
    'opening balance',
    'closing balance',
    'previous balance',
    'new balance',
    'total amount due',
    'minimum amount due',
    'minimum payment',
    'credit limit',
    'available credit',
    'cash limit',
    'statement date',
    'payment due date',
    'reward points',
    'page ',
)

CREDIT_KEYWORDS = (
    'payment received',
    'autopay',
    'auto pay',
    'thank you',
    'refund',
    'cashback',
    'reversal',
)

CATEGORY_KEYWORDS = {
    'Food & Dining': (
        'swiggy', 'zomato', 'ubereats', 'uber eats', 'doordash', 'grubhub',
        'restaurant', 'cafe', 'coffee', 'starbucks', 'mcdonald', 'kfc',
        'domino', 'pizza', 'bakery', 'grocery', 'groceries', 'supermarket',
        'blinkit', 'zepto', 'instamart', 'bigbasket', 'whole foods', 'trader joe',
    ),
    'Transport': (
        'uber', 'ola', 'lyft', 'rapido', 'metro', 'transit', 'fuel', 'petrol',
        'diesel', 'shell', 'chevron', 'bpcl', 'hpcl', 'indianoil', 'airline',
        'indigo', 'air india', 'delta', 'united', 'irctc', 'rail', 'parking', 'toll',
    ),
    'Shopping': (
        'amazon', 'flipkart', 'myntra', 'ajio', 'walmart', 'target', 'best buy',
        'ikea', 'zara', 'uniqlo', 'apple store', 'nykaa', 'sephora',
    ),
    'Utilities': (
        'electricity', 'power', 'water', 'gas', 'airtel', 'jio', 'vi ', 'verizon',
        'at&t', 't-mobile', 'comcast', 'broadband', 'internet', 'wifi', 'recharge',
    ),
    'Subscriptions': (
        'netflix', 'spotify', 'prime video', 'youtube', 'icloud', 'google one',
        'dropbox', 'openai', 'chatgpt', 'adobe', 'microsoft 365', 'hotstar', 'hulu',
    ),
    'Health': (
        'pharmacy', 'apollo', 'pharmeasy', '1mg', 'cvs', 'walgreens', 'hospital',
        'clinic', 'medical', 'dental', 'diagnostic', 'lab', 'doctor',
    ),
    'Entertainment': (
        'movie', 'cinema', 'pvr', 'inox', 'bookmyshow', 'amc', 'ticketmaster',
        'playstation', 'steam', 'xbox', 'nintendo', 'bowling', 'concert',
    ),
}

DATE_PATTERNS = [
    # YYYY-MM-DD
    re.compile(r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b\s*(.+)$'),
    # DD/MM/YYYY or DD-MM-YYYY or DD.MM.YYYY (or MM/DD/YYYY)
    re.compile(r'^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b\s*(.+)$'),
    # DD MMM YYYY or DD-MMM-YYYY
    re.compile(r'^(\d{1,2})[\s\-]([A-Za-z]{3,4})[\s\-,]*(\d{2,4})\b\s*(.+)$'),
    # MMM DD, YYYY
    re.compile(r'^([A-Za-z]{3,4})\s+(\d{1,2}),?\s+(\d{2,4})\b\s*(.+)$'),
    # DD MMM (no year)
    re.compile(r'^(\d{1,2})[\s\-]([A-Za-z]{3,4})\b\s+(.+)$'),
    # MMM DD (no year)
    re.compile(r'^([A-Za-z]{3,4})\s+(\d{1,2})\b\s+(.+)$'),
]

AMOUNT_END_RE = re.compile(
    r'^(?P<desc>.+?)\s+'
    r'(?P<sign>[+-])?\s*'
    r'(?:(?:INR|USD|EUR|GBP|CAD|AUD|RS\.?)\s*)?'
    r'(?:[₹$€£¥]\s*)?'
    r'(?P<amount>\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+(?:\.\d{2}))'
    r'(?:\s*(?P<crdr>CR|DR|Cr|Dr))?\s*$'
)


def extract_pdf_text(file_obj, password=''):
    """Read and optionally decrypt a PDF file, returning (text, page_count)."""
    try:
        reader = PdfReader(file_obj)
    except Exception as exc:
        raise PdfParseError('Unable to open file as a valid PDF.') from exc

    if reader.is_encrypted:
        if not password:
            raise PdfPasswordError(
                'This PDF is password-protected. Enter the statement password or save it on the Credit Cards tab.'
            )
        try:
            result = reader.decrypt(password)
        except Exception as exc:
            raise PdfPasswordError('Failed to decrypt the PDF with the provided password.') from exc
        if not result:
            raise PdfPasswordError('Incorrect PDF statement password.')

    pages_text = []
    for page in reader.pages:
        try:
            pages_text.append(page.extract_text() or '')
        except Exception:
            pages_text.append('')

    full_text = '\n'.join(pages_text).strip()
    if not full_text:
        raise PdfParseError(
            'No readable text could be extracted from this PDF (it may be a scanned image).'
        )
    return full_text, len(reader.pages)


def _normalize_year(y_int):
    if y_int < 100:
        return 2000 + y_int
    return y_int


def _parse_date_and_rest(line, default_year):
    for idx, pattern in enumerate(DATE_PATTERNS):
        m = pattern.match(line)
        if not m:
            continue
        try:
            if idx == 0:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return datetime.date(y, mo, d), m.group(4)
            if idx == 1:
                a, b, y = int(m.group(1)), int(m.group(2)), _normalize_year(int(m.group(3)))
                if a <= 12 and b > 12:
                    mo, d = a, b
                else:
                    d, mo = a, b
                return datetime.date(y, mo, d), m.group(4)
            if idx == 2:
                d = int(m.group(1))
                mo = MONTH_MAP.get(m.group(2).lower())
                y = _normalize_year(int(m.group(3)))
                if mo:
                    return datetime.date(y, mo, d), m.group(4)
            if idx == 3:
                mo = MONTH_MAP.get(m.group(1).lower())
                d = int(m.group(2))
                y = _normalize_year(int(m.group(3)))
                if mo:
                    return datetime.date(y, mo, d), m.group(4)
            if idx == 4:
                d = int(m.group(1))
                mo = MONTH_MAP.get(m.group(2).lower())
                if mo:
                    return datetime.date(default_year, mo, d), m.group(3)
            if idx == 5:
                mo = MONTH_MAP.get(m.group(1).lower())
                d = int(m.group(2))
                if mo:
                    return datetime.date(default_year, mo, d), m.group(3)
        except ValueError:
            continue
    return None, None


def _guess_category_id(title, categories, default_category_id):
    lower = title.lower()
    cat_by_name = {c['name']: c['id'] for c in categories}
    for cat_name, keywords in CATEGORY_KEYWORDS.items():
        if cat_name in cat_by_name and any(kw in lower for kw in keywords):
            return cat_by_name[cat_name]
    return default_category_id


def parse_statement_transactions(text, categories, default_category_id):
    """Extract candidate expense entries from credit card statement text."""
    today = timezone.localdate()
    lines = [re.sub(r'\s+', ' ', raw).strip() for raw in text.splitlines()]
    lines = [ln for ln in lines if ln]

    transactions = []
    for line in lines:
        lower = line.lower()
        if any(skip in lower for skip in SUMMARY_SKIP_KEYWORDS):
            continue

        tx_date, rest = _parse_date_and_rest(line, today.year)
        if not tx_date or not rest:
            continue

        amt_match = AMOUNT_END_RE.match(rest)
        if not amt_match:
            continue

        desc = amt_match.group('desc').strip(' -–—|')
        # Strip trailing reference/card tokens if description has trailing currency marker
        desc = re.sub(r'\s+(?:INR|USD|EUR|GBP|RS\.?)$', '', desc, flags=re.IGNORECASE).strip()
        if not desc or len(desc) < 2:
            continue

        try:
            amount = Decimal(amt_match.group('amount').replace(',', '')).quantize(Decimal('0.01'))
        except InvalidOperation:
            continue
        if amount <= 0:
            continue

        crdr = (amt_match.group('crdr') or '').upper()
        sign = amt_match.group('sign') or ''
        is_credit = crdr == 'CR' or sign == '-' or any(kw in desc.lower() for kw in CREDIT_KEYWORDS)

        cat_id = _guess_category_id(desc, categories, default_category_id)
        transactions.append({
            'date': tx_date.isoformat(),
            'title': desc[:150],
            'amount': float(amount),
            'category_id': cat_id,
            'is_credit': is_credit,
            'selected': not is_credit,
        })

    return transactions
