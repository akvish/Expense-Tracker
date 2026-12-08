import datetime
import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone
from pypdf import PdfReader
from pypdf.errors import DependencyError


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
    'points summary',
    'reward points summary',
)

CREDIT_KEYWORDS = (
    'payment received',
    'netbanking transfer',
    'bbps payment',
    'upi payment',
    'neft payment',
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
        'eatclub', 'faasos', 'chai',
    ),
    'Transport': (
        'uber', 'ola', 'lyft', 'rapido', 'metro', 'transit', 'fuel', 'petrol',
        'diesel', 'shell', 'chevron', 'bpcl', 'hpcl', 'indianoil', 'airline',
        'indigo', 'air india', 'delta', 'united', 'irctc', 'rail', 'parking', 'toll',
        'fastag', 'makemytrip', 'goibibo', 'redbus',
    ),
    'Shopping': (
        'amazon', 'flipkart', 'myntra', 'ajio', 'walmart', 'target', 'best buy',
        'ikea', 'zara', 'uniqlo', 'apple store', 'nykaa', 'sephora', 'meesho',
        'reliance retail', 'dmart', 'croma',
    ),
    'Utilities': (
        'electricity', 'power', 'water', 'gas', 'airtel', 'jio', 'vi ', 'verizon',
        'at&t', 't-mobile', 'comcast', 'broadband', 'internet', 'wifi', 'recharge',
        'bescom', 'tatapower', 'adani', 'act fibernet',
    ),
    'Subscriptions': (
        'netflix', 'spotify', 'prime video', 'youtube', 'icloud', 'google one',
        'dropbox', 'openai', 'chatgpt', 'adobe', 'microsoft 365', 'hotstar', 'hulu',
        'apple.com/bill', 'google play',
    ),
    'Health': (
        'pharmacy', 'apollo', 'pharmeasy', '1mg', 'cvs', 'walgreens', 'hospital',
        'clinic', 'medical', 'dental', 'diagnostic', 'lab', 'doctor', 'medplus',
    ),
    'Entertainment': (
        'movie', 'cinema', 'pvr', 'inox', 'bookmyshow', 'amc', 'ticketmaster',
        'playstation', 'steam', 'xbox', 'nintendo', 'bowling', 'concert',
    ),
}

DATE_PATTERNS = [
    # YYYY-MM-DD (optional rest)
    re.compile(r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:\b|(?=\|))(.*)$'),
    # DD/MM/YYYY or DD-MM-YYYY or DD.MM.YYYY (or MM/DD/YYYY)
    re.compile(r'^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})(?:\b|(?=\|))(.*)$'),
    # DD MMM YYYY or DD-MMM-YYYY
    re.compile(r'^(\d{1,2})[\s\-]([A-Za-z]{3,4})[\s\-,]*(\d{2,4})(?:\b|(?=\|))(.*)$'),
    # MMM DD, YYYY
    re.compile(r'^([A-Za-z]{3,4})\s+(\d{1,2}),?\s+(\d{2,4})(?:\b|(?=\|))(.*)$'),
    # DD MMM (no year)
    re.compile(r'^(\d{1,2})[\s\-]([A-Za-z]{3,4})\b\s*(.*)$'),
    # MMM DD (no year)
    re.compile(r'^([A-Za-z]{3,4})\s+(\d{1,2})\b\s*(.*)$'),
]

# Match decimal monetary amount near the end, allowing optional trailing Cr/Dr,
# HDFC glyph artifacts ('l', 'C'), or trailing integer reward points column.
AMOUNT_EXTRACT_RE = re.compile(
    r'^(?P<desc>.+?)\s+'
    r'(?:(?P<sign>[+-])\s*)?'
    r'(?:(?:INR|USD|EUR|GBP|CAD|AUD|RS\.?)\s*)?'
    r'(?:[₹$€£¥C]\s*)?'
    r'(?P<amount>\d[\d,]*\.\d{2})'
    r'(?:\s*(?:\((?P<crdr_paren>CR|DR|Cr|Dr)\)|(?P<crdr>CR\.?|DR\.?|Cr\.?|Dr\.?)|[lC]))?'
    r'(?:\s+[+-]?\d{1,6}(?:\s*(?:pts?|points?))?)?'
    r'(?:\s*\|\s*[+-]?\d{1,6})?'
    r'\s*$'
)

TIMESTAMP_PREFIX_RE = re.compile(
    r'^[\|\s]*(?:\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?|null)[\|\s]*',
    re.IGNORECASE,
)


def extract_pdf_text(file_obj, password=''):
    """Read and optionally decrypt a PDF file, returning (default_text, layout_text, page_count)."""
    try:
        reader = PdfReader(file_obj)
    except Exception as exc:
        raise PdfParseError('Unable to open file as a valid PDF.') from exc

    if reader.is_encrypted:
        if not password:
            raise PdfPasswordError(
                'This PDF is password-protected. Enter the statement password or save it on the Credit Cards tab.'
            )
        candidates = [password]
        stripped = password.strip()
        if stripped and stripped != password:
            candidates.append(stripped)

        decrypted = False
        for candidate in candidates:
            try:
                result = reader.decrypt(candidate)
            except DependencyError as exc:
                raise PdfParseError(f'PDF decryption dependency missing: {exc}') from exc
            except Exception as exc:
                raise PdfPasswordError(f'Failed to decrypt the PDF: {exc}') from exc
            if result:
                decrypted = True
                break

        if not decrypted:
            raise PdfPasswordError('Incorrect PDF statement password.')

    default_pages = []
    layout_pages = []
    for page in reader.pages:
        try:
            default_pages.append(page.extract_text() or '')
        except Exception:
            default_pages.append('')
        try:
            layout_pages.append(page.extract_text(extraction_mode='layout') or '')
        except Exception:
            layout_pages.append('')

    default_text = '\n'.join(default_pages).strip()
    layout_text = '\n'.join(layout_pages).strip()
    if not default_text and not layout_text:
        raise PdfParseError(
            'No readable text could be extracted from this PDF (it may be a scanned image).'
        )
    return default_text, layout_text, len(reader.pages)


def _normalize_year(y_int):
    if y_int < 100:
        return 2000 + y_int
    return y_int


def _parse_date_and_rest(line, default_year):
    cleaned = re.sub(r'^[\|\s•·]+', '', line)
    for idx, pattern in enumerate(DATE_PATTERNS):
        m = pattern.match(cleaned)
        if not m:
            continue
        try:
            if idx == 0:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return datetime.date(y, mo, d), m.group(4).strip()
            if idx == 1:
                a, b, y = int(m.group(1)), int(m.group(2)), _normalize_year(int(m.group(3)))
                if a <= 12 and b > 12:
                    mo, d = a, b
                else:
                    d, mo = a, b
                return datetime.date(y, mo, d), m.group(4).strip()
            if idx == 2:
                d = int(m.group(1))
                mo = MONTH_MAP.get(m.group(2).lower())
                y = _normalize_year(int(m.group(3)))
                if mo:
                    return datetime.date(y, mo, d), m.group(4).strip()
            if idx == 3:
                mo = MONTH_MAP.get(m.group(1).lower())
                d = int(m.group(2))
                y = _normalize_year(int(m.group(3)))
                if mo:
                    return datetime.date(y, mo, d), m.group(4).strip()
            if idx == 4:
                d = int(m.group(1))
                mo = MONTH_MAP.get(m.group(2).lower())
                if mo:
                    return datetime.date(default_year, mo, d), m.group(3).strip()
            if idx == 5:
                mo = MONTH_MAP.get(m.group(1).lower())
                d = int(m.group(2))
                if mo:
                    return datetime.date(default_year, mo, d), m.group(3).strip()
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


def _clean_description(raw_desc):
    desc = TIMESTAMP_PREFIX_RE.sub('', raw_desc)
    desc = desc.replace('|', ' ')
    desc = re.sub(r'\s+', ' ', desc).strip(' -–—|')
    # Strip trailing rupee-glyph / currency / sign artifacts before amount
    desc = re.sub(r'\s+(?:INR|USD|EUR|GBP|RS\.?|C|\+|\-)$', '', desc, flags=re.IGNORECASE).strip()
    # Strip trailing integer reward points if they sat before the amount
    desc = re.sub(r'\s+[+-]?\d{1,5}$', '', desc).strip()
    return desc


def _parse_single_text(text, categories, default_category_id):
    today = timezone.localdate()
    raw_lines = [re.sub(r'\s+', ' ', raw).strip() for raw in text.splitlines()]
    raw_lines = [ln for ln in raw_lines if ln]

    # Merge split multi-line rows (e.g. Date on line 1, Description on line 2, Amount on line 3)
    merged_lines = []
    i = 0
    while i < len(raw_lines):
        cur = raw_lines[i]
        tx_date, rest = _parse_date_and_rest(cur, today.year)
        if tx_date and not re.search(r'\d[\d,]*\.\d{2}', rest):
            combined = cur
            lookahead = 1
            while lookahead <= 3 and (i + lookahead) < len(raw_lines):
                nxt = raw_lines[i + lookahead]
                nxt_date, _ = _parse_date_and_rest(nxt, today.year)
                if nxt_date:
                    break
                combined = f'{combined} {nxt}'
                lookahead += 1
                if re.search(r'\d[\d,]*\.\d{2}', nxt):
                    break
            merged_lines.append(combined)
            i += lookahead
        else:
            merged_lines.append(cur)
            i += 1

    transactions = []
    for line in merged_lines:
        lower = line.lower()
        if any(skip in lower for skip in SUMMARY_SKIP_KEYWORDS) or re.search(r'\bpage\s+\d+\b', lower):
            continue

        tx_date, rest = _parse_date_and_rest(line, today.year)
        if not tx_date or not rest:
            continue

        rest = TIMESTAMP_PREFIX_RE.sub('', rest).strip()
        amt_match = AMOUNT_EXTRACT_RE.match(rest)
        if not amt_match:
            continue

        desc = _clean_description(amt_match.group('desc'))
        if not desc or len(desc) < 2:
            continue

        try:
            amount = Decimal(amt_match.group('amount').replace(',', '')).quantize(Decimal('0.01'))
        except InvalidOperation:
            continue
        if amount <= 0:
            continue

        crdr = (amt_match.group('crdr') or amt_match.group('crdr_paren') or '').upper().rstrip('.')
        sign = amt_match.group('sign') or ''
        is_credit = (
            crdr == 'CR'
            or sign == '-'
            or any(kw in desc.lower() for kw in CREDIT_KEYWORDS)
        )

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


def parse_statement_transactions(default_text, layout_text, categories, default_category_id):
    """Extract candidate expense entries, trying layout text first then default text."""
    if layout_text:
        txs = _parse_single_text(layout_text, categories, default_category_id)
        if txs:
            return txs
    if default_text:
        return _parse_single_text(default_text, categories, default_category_id)
    return []


def summarize_unmatched_sample(text, limit=5):
    """Return a masked snippet of extracted lines to aid diagnosing unrecognized formats."""
    lines = [re.sub(r'\s+', ' ', ln).strip() for ln in (text or '').splitlines() if ln.strip()]
    masked = [re.sub(r'\d{6,}', '******', ln)[:90] for ln in lines[:limit]]
    return masked
