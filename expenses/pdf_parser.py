import datetime
import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone
from pypdf import PdfReader
from pypdf.errors import DependencyError
from pypdf.generic import ArrayObject, ByteStringObject, ContentStream, NameObject, TextStringObject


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
    'total purchases',
    'total debits',
    'total credits',
)

BILL_PAYMENT_KEYWORDS = (
    'payment received',
    'netbanking transfer',
    'bbps payment',
    'upi payment',
    'neft payment',
    'autopay',
    'auto pay',
    'thank you',
)

REFUND_KEYWORDS = (
    'refund',
    'cashback',
    'reversal',
    'chargeback',
    'credit memo',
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
    # YYYY-MM-DD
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

# Leading prefixes that ICICI / combined statements place before the date
LEADING_PREFIX_PATTERNS = [
    re.compile(r'^[\|\s•·]+'),
    # Masked card number prefix: 4375XXXXXXXX1234 or 4375 XXXX XXXX 1234 or XXXX1234 or ****1234
    re.compile(r'^(?:\d{4}[\s\-]?[Xx*•]{4,10}[\s\-]?|[Xx*•]{4,12}[\s\-]*)\d{4}[\s\|]+'),
    # Serial or Reference number before date (only stripped when followed by a date)
    re.compile(r'^\d{1,16}[\.\)]?[\s\|]+'),
]

# Match decimal monetary amount near the end, allowing optional trailing Cr/Dr,
# glyph artifacts ('l', 'C'), or trailing reward points / placeholders ('-', 'NA', integers).
# Only treat '-' as a negative sign when directly attached to the currency/digits (not column '-' placeholders).
AMOUNT_EXTRACT_RE = re.compile(
    r'^(?P<desc>.+?)\s+'
    r'(?:(?P<sign>[+-])(?=(?:INR|USD|EUR|GBP|CAD|AUD|RS\.?|[₹$€£¥])?\d))?'
    r'(?:(?:INR|USD|EUR|GBP|CAD|AUD|RS\.?)\s*)?'
    r'(?:[₹$€£¥C]\s*)?'
    r'(?P<amount>\d[\d,]*\.\d{2})'
    r'(?:\s*(?:\((?P<crdr_paren>CR|DR|Cr|Dr)\)|(?P<crdr>CR\.?|DR\.?|Cr\.?|Dr\.?)|[lC]))?'
    r'(?:\s+(?:[+-]?\d[\d,]{0,7}(?:\s*(?:pts?|points?))?|--?|NA|Nil))?'
    r'(?:\s*\|\s*(?:[+-]?\d[\d,]{0,7}|--?|NA))?'
    r'\s*$'
)

STANDALONE_AMOUNT_RE = re.compile(
    r'^\s*(?:[+-]?\s*(?:INR|USD|EUR|GBP|CAD|AUD|RS\.?)?\s*[₹$€£¥C]?\s*)?\d[\d,]*\.\d{2}'
    r'(?:\s*(?:\((?:CR|DR|Cr|Dr)\)|CR\.?|DR\.?|Cr\.?|Dr\.?|[lC]))?\s*$'
)

TIMESTAMP_PREFIX_RE = re.compile(
    r'^[\|\s]*(?:\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?|null)[\|\s]*',
    re.IGNORECASE,
)

# Secondary posting date at start of rest (e.g. "20/11/2026 21/11/2026 MERCHANT 450.00")
SECONDARY_DATE_RE = re.compile(
    r'^(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}[\s\-][A-Za-z]{3,4}(?:[\s\-,]*\d{2,4})?)[\s\|]+'
)

# ICICI / bank card last-4 patterns in headers or row prefixes
CARD_LAST4_RE = re.compile(
    r'(?:'
    r'(?:\d{4}[\s\-]?[Xx*•]{4,10}[\s\-]?)'
    r'|(?:[Xx*•]{4,12}[\s\-]*)'
    r'|(?:card\s*(?:no\.?|number|#)?\s*[:\-]?\s*(?:[Xx*\d\s\-]{0,20})?)'
    r'|(?:ending\s*(?:in|with)?\s*[:\-]?\s*)'
    r')(\d{4})\b',
    re.IGNORECASE,
)


# ICICI statement PDFs render transaction amounts using the custom 'VartaSet2' font
# (digits 1-9, 0 mapped to H-P, Q) and embed an invisible (3 Tr) decoy text layer
# with scaled-down amounts.
VARTASET2_TEXT_TRANS = str.maketrans('HIJKLMNOPQ', '1234567890')
VARTASET2_BYTES_TRANS = bytes.maketrans(b'HIJKLMNOPQ', b'1234567890')
_TEXT_SHOW_OPERATORS = {b'Tj', b'TJ', b"'", b'"'}


def _decode_vartaset2_operand(operand):
    if isinstance(operand, str):
        return TextStringObject(operand.translate(VARTASET2_TEXT_TRANS))
    if isinstance(operand, bytes):
        return ByteStringObject(operand.translate(VARTASET2_BYTES_TRANS))
    if isinstance(operand, list):
        return ArrayObject([_decode_vartaset2_operand(item) for item in operand])
    return operand


def _page_font_base_names(page):
    resources = page.get('/Resources')
    if not resources:
        return {}
    resources = resources.get_object()
    fonts = resources.get('/Font')
    if not fonts:
        return {}
    fonts = fonts.get_object()
    base_names = {}
    for key, ref in fonts.items():
        try:
            font_obj = ref.get_object()
            base_names[str(key)] = str(font_obj.get('/BaseFont', '')).lower()
        except Exception:
            continue
    return base_names


def _sanitize_pdf_page(page, reader):
    """Strip invisible decoy text layers (when visible text exists) and decode VartaSet2 digits."""
    contents = page.get_contents()
    if contents is None:
        return

    cs = ContentStream(contents, reader)
    font_base_names = _page_font_base_names(page)

    # Only drop rendering-mode-3 (invisible) text when the page also has visible text,
    # so scanned PDFs that rely solely on an invisible OCR text layer remain readable.
    tr_stack = []
    tr_mode = 0
    has_visible_text = False
    has_invisible_text = False
    for operands, operator in cs.operations:
        if operator == b'q':
            tr_stack.append(tr_mode)
        elif operator == b'Q':
            if tr_stack:
                tr_mode = tr_stack.pop()
        elif operator == b'Tr' and operands:
            try:
                tr_mode = int(float(operands[0]))
            except (TypeError, ValueError):
                pass
        elif operator in _TEXT_SHOW_OPERATORS:
            if tr_mode == 3:
                has_invisible_text = True
            else:
                has_visible_text = True

    strip_invisible = has_visible_text and has_invisible_text
    need_decode = any('vartaset2' in name for name in font_base_names.values())
    if not strip_invisible and not need_decode:
        return

    state_stack = []
    tr_mode = 0
    current_font = None
    filtered_ops = []

    for operands, operator in cs.operations:
        if operator == b'q':
            state_stack.append((tr_mode, current_font))
        elif operator == b'Q':
            if state_stack:
                tr_mode, current_font = state_stack.pop()
        elif operator == b'Tr' and operands:
            try:
                tr_mode = int(float(operands[0]))
            except (TypeError, ValueError):
                pass
        elif operator == b'Tf' and operands:
            current_font = str(operands[0])
        elif operator in _TEXT_SHOW_OPERATORS:
            if strip_invisible and tr_mode == 3:
                continue
            if 'vartaset2' in font_base_names.get(current_font, ''):
                operands = [_decode_vartaset2_operand(opnd) for opnd in operands]
        filtered_ops.append((operands, operator))

    cs.operations = filtered_ops
    page[NameObject('/Contents')] = cs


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
            _sanitize_pdf_page(page, reader)
        except Exception:
            pass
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


def _match_date_at_start(text, default_year):
    for idx, pattern in enumerate(DATE_PATTERNS):
        m = pattern.match(text)
        if not m:
            continue
        try:
            if idx == 0:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return datetime.date(y, mo, d), m.group(4).strip()
            if idx == 1:
                a, b, y = int(m.group(1)), int(m.group(2)), _normalize_year(int(m.group(3)))
                if not (1 <= a <= 31 and 1 <= b <= 31):
                    continue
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


def _parse_date_and_rest(line, default_year):
    cleaned = re.sub(r'^[\|\s•·]+', '', line)
    tx_date, rest = _match_date_at_start(cleaned, default_year)
    if tx_date:
        return tx_date, rest

    # Try stripping optional leading card-number / serial / reference prefix (ICICI combined rows)
    candidate = cleaned
    for prefix_re in LEADING_PREFIX_PATTERNS[1:]:
        stripped = prefix_re.sub('', candidate, count=1)
        if stripped != candidate:
            tx_date, rest = _match_date_at_start(stripped, default_year)
            if tx_date:
                return tx_date, rest
            candidate = stripped
    return None, None


def _detect_card_id(line, credit_cards):
    if not credit_cards:
        return None
    by_last4 = {str(c['last_four']).strip(): c['id'] for c in credit_cards if c.get('last_four')}

    for m in CARD_LAST4_RE.finditer(line):
        last4 = m.group(1)
        if last4 in by_last4:
            return by_last4[last4]

    lower = line.lower()
    for c in credit_cards:
        cname = str(c.get('name', '')).strip().lower()
        if cname and len(cname) >= 4 and cname in lower:
            return c['id']
    return None


def _guess_category_id(title, categories, default_category_id):
    lower = title.lower()
    cat_by_name = {c['name']: c['id'] for c in categories}
    for cat_name, keywords in CATEGORY_KEYWORDS.items():
        if cat_name in cat_by_name and any(kw in lower for kw in keywords):
            return cat_by_name[cat_name]
    return default_category_id


def _clean_description(raw_desc):
    desc = TIMESTAMP_PREFIX_RE.sub('', raw_desc)
    desc = SECONDARY_DATE_RE.sub('', desc)
    desc = desc.replace('|', ' ')
    desc = re.sub(r'\s+', ' ', desc).strip(' -–—|')
    # Strip leading ICICI SerNo / RefNo (8-16 digits) at start of description
    desc = re.sub(r'^\d{7,16}\s+', '', desc).strip()
    # Strip trailing dash placeholders / rupee-glyph / currency artifacts before amount
    desc = re.sub(r'(?:\s+(?:INR|USD|EUR|GBP|RS\.?|C|\+|\-|--))+$', '', desc, flags=re.IGNORECASE).strip(' -–—|')
    # Strip trailing integer reward points if they sat before the amount
    desc = re.sub(r'\s+[+-]?\d{1,5}$', '', desc).strip()
    return desc


def _normalize_spaced_numbers(line):
    """Repair spaces inserted after commas in numbers by PDF layout extraction (e.g. '1, 234.56')."""
    prev = None
    cur = line
    while prev != cur:
        prev = cur
        cur = re.sub(r'(\d),\s+(\d{2,3}(?:,|\.\d{2}\b))', r'\1,\2', cur)
    return cur


def _parse_single_text(text, categories, default_category_id, credit_cards=None, default_card_id=None):
    today = timezone.localdate()
    raw_lines = [_normalize_spaced_numbers(re.sub(r'\s+', ' ', raw).strip()) for raw in text.splitlines()]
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
                    # Also consume an immediate standalone INR amount on the following line (e.g. after 'USD 20.00')
                    if (i + lookahead) < len(raw_lines) and STANDALONE_AMOUNT_RE.match(raw_lines[i + lookahead]):
                        combined = f'{combined} {raw_lines[i + lookahead]}'
                        lookahead += 1
                    break
            merged_lines.append(combined)
            i += lookahead
        elif tx_date and (i + 1) < len(raw_lines) and STANDALONE_AMOUNT_RE.match(raw_lines[i + 1]):
            merged_lines.append(f'{cur} {raw_lines[i + 1]}')
            i += 2
        else:
            merged_lines.append(cur)
            i += 1

    transactions = []
    active_card_id = default_card_id
    for line in merged_lines:
        detected_card = _detect_card_id(line, credit_cards)
        if detected_card is not None:
            active_card_id = detected_card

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
        desc_lower = desc.lower()
        is_bill_payment = any(kw in desc_lower for kw in BILL_PAYMENT_KEYWORDS)
        has_refund_kw = any(kw in desc_lower for kw in REFUND_KEYWORDS)
        is_credit = crdr == 'CR' or sign == '-' or is_bill_payment or has_refund_kw
        is_refund = has_refund_kw or (is_credit and not is_bill_payment)

        signed_amount = -float(amount) if is_credit else float(amount)
        row_card_id = detected_card if detected_card is not None else active_card_id
        cat_id = _guess_category_id(desc, categories, default_category_id)
        transactions.append({
            'date': tx_date.isoformat(),
            'title': desc[:150],
            'amount': signed_amount,
            'category_id': cat_id,
            'credit_card_id': row_card_id,
            'is_credit': is_credit,
            'is_refund': is_refund,
            'selected': not is_bill_payment,
        })

    return transactions


def parse_statement_transactions(
    default_text,
    layout_text,
    categories,
    default_category_id,
    credit_cards=None,
    default_card_id=None,
):
    """Extract candidate expense entries, preferring default text unless layout finds strictly more rows."""
    default_txs = (
        _parse_single_text(default_text, categories, default_category_id, credit_cards, default_card_id)
        if default_text
        else []
    )
    layout_txs = (
        _parse_single_text(layout_text, categories, default_category_id, credit_cards, default_card_id)
        if layout_text
        else []
    )
    return layout_txs if len(layout_txs) > len(default_txs) else default_txs


def summarize_unmatched_sample(text, limit=8):
    """Return a masked snippet of extracted lines to aid diagnosing unrecognized formats."""
    lines = [re.sub(r'\s+', ' ', ln).strip() for ln in (text or '').splitlines() if ln.strip()]
    prioritized = [ln for ln in lines if re.search(r'\d', ln)] or lines
    masked = [re.sub(r'\d{6,}', '******', ln)[:90] for ln in prioritized[:limit]]
    return masked
