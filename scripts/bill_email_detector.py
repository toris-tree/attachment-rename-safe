#!/usr/bin/env python3
import argparse, json, os, re, shutil, subprocess, sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

WORKSPACE = Path('/home/tori/.openclaw/workspace')
STATE_DIR = WORKSPACE / 'runtime' / 'local' / 'bill-email-detector'
ARCHIVE_DIR = WORKSPACE / 'archive' / 'one-off-files' / 'bill-email-detector'
PROCESSED_IDS_PATH = STATE_DIR / 'processed-message-ids.json'
DEFAULT_SHEET_ID = '1W5R1kjA7vuao5Og_Fifk-1nHPtQzDYC7-PTVJt0w3P8'
DEFAULT_TAB = 'Bills'
DEFAULT_GMAIL_ACCOUNT = 'scehpa@gmail.com'
DEFAULT_SHEETS_ACCOUNT = 'tori.oc2660@gmail.com'
HEADERS = ['bill_or_due_date', 'company_name', 'category', 'amount', 'source_message_id']

COMPANY_RULES = [
    (re.compile(r'dominion|dominion energy|domenergy', re.I), 'Dominion Energy', 'utility'),
    (re.compile(r'verizon|fios', re.I), 'Verizon', 'internet'),
    (re.compile(r'virginia natural gas|vng\b|natural gas', re.I), 'Virginia Natural Gas', 'utility'),
    (re.compile(r'mortgage|rocket mortgage|mr cooper|freedom mortgage|pennymac|loan depot', re.I), None, 'mortgage'),
]
CATEGORY_KEYWORDS = [
    (re.compile(r'mortgage|escrow|loan payment|home loan', re.I), 'mortgage'),
    (re.compile(r'internet|wifi|wi-fi|broadband|fios|router', re.I), 'internet'),
    (re.compile(r'electric|energy|gas bill|natural gas|water|sewer|power|utility', re.I), 'utility'),
]
BILL_SIGNAL = re.compile(r'\b(bill|billing|statement|invoice|amount due|due date|autopay|auto pay|payment due|payment)\b', re.I)
DATE_PATTERNS = [
    re.compile(r'(?:due date|payment date|pay by)\s*[:\-]?\s*(\d{1,2}/\d{1,2}/\d{2,4})', re.I),
    re.compile(r'(?:statement date|billing date|bill date)\s*[:\-]?\s*(\d{1,2}/\d{1,2}/\d{2,4})', re.I),
]
AMOUNT_PATTERNS = [
    re.compile(r'\$\s*([0-9]{1,6}(?:,[0-9]{3})*(?:\.\d{2})?)'),
]
DUE_LABELS = [
    r'balance due', r'amount due', r'total due', r'payment due', r'total amount due', r'current charges'
]
NEGATIVE_AMOUNT_CONTEXT = re.compile(r'max(?:imum)?\s+payment|fee|credit/debit|credit card|bank account|limit', re.I)
POSITIVE_AMOUNT_CONTEXT = re.compile(r'balance due|amount due|total due|payment due|invoice', re.I)


def gog_bin():
    return os.getenv('GOG_BIN') or shutil.which('gog') or '/home/tori/.local/bin/gog'


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or f'command failed: {cmd}')
    return p.stdout


def run_json(cmd):
    out = run(cmd)
    return json.loads(out)


def normalize_date(s):
    s = s.strip()
    for fmt in ('%m/%d/%Y', '%m/%d/%y'):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return s


def extract_date(text, fallback_header_date=None):
    for pat in DATE_PATTERNS:
        m = pat.search(text)
        if m:
            return normalize_date(m.group(1))
    if fallback_header_date:
        try:
            return parsedate_to_datetime(fallback_header_date).date().isoformat()
        except Exception:
            pass
    return ''


def extract_amount(text):
    if not text:
        return ''
    t = re.sub(r'\s+', ' ', text)

    # 1) Prefer values near due-related labels.
    for label in DUE_LABELS:
        for m in re.finditer(label, t, re.I):
            window = t[m.end(): m.end() + 260]
            for am in AMOUNT_PATTERNS[0].finditer(window):
                val = am.group(1).replace(',', '')
                try:
                    amt = float(val)
                except ValueError:
                    continue
                if amt <= 0:
                    continue
                return f"{amt:.2f}"

    # 2) Score all amounts by nearby context; avoid policy/limit numbers.
    best = None
    best_score = -10**9
    for am in AMOUNT_PATTERNS[0].finditer(t):
        val = am.group(1).replace(',', '')
        try:
            amt = float(val)
        except ValueError:
            continue
        if amt <= 0:
            continue
        lo = max(0, am.start() - 120)
        hi = min(len(t), am.end() + 120)
        ctx = t[lo:hi]
        score = 0
        if POSITIVE_AMOUNT_CONTEXT.search(ctx):
            score += 5
        if NEGATIVE_AMOUNT_CONTEXT.search(ctx):
            score -= 6
        if score > best_score:
            best_score = score
            best = amt

    if best is not None and best_score >= 0:
        return f"{best:.2f}"
    return ''


def classify_company_and_category(text, from_header, subject):
    hay = ' '.join(x for x in [from_header, subject, text] if x)
    company = None
    category = None
    for pat, company_name, cat in COMPANY_RULES:
        if pat.search(hay):
            company = company_name or infer_company(from_header, subject)
            category = cat
            break
    if not company:
        company = infer_company(from_header, subject)
    if not category:
        for pat, cat in CATEGORY_KEYWORDS:
            if pat.search(hay):
                category = cat
                break
    if not category:
        category = 'other'
    return company or 'Unknown', category


def infer_company(from_header, subject):
    s = from_header or subject or ''
    m = re.search(r'^(.*?)\s*<', s)
    if m and m.group(1).strip():
        return m.group(1).strip().strip('"')
    m = re.search(r'@([A-Za-z0-9.-]+)', s)
    if m:
        domain = m.group(1).lower()
        domain = domain.replace('www.', '')
        base = domain.split('.')[-2] if '.' in domain else domain
        return base.replace('-', ' ').title()
    return 'Unknown'


def looks_bill_like(subject, body):
    return bool(BILL_SIGNAL.search((subject or '') + '\n' + (body or '')))


def get_existing_rows(sheet_id, tab, account):
    data = run_json([gog_bin(), 'sheets', 'get', sheet_id, f'{tab}!A:E', '--account', account, '--json', '--no-input'])
    return data.get('values', []) if isinstance(data, dict) else []


def ensure_header(sheet_id, tab, account):
    rows = get_existing_rows(sheet_id, tab, account)
    if not rows:
        run([gog_bin(), 'sheets', 'update', sheet_id, f'{tab}!A1:E1', '--account', account, '--values-json', json.dumps([HEADERS]), '--input', 'USER_ENTERED', '--json', '--no-input'])
        return [HEADERS]
    return rows


def row_key(row):
    row = list(row) + [''] * 5
    return (row[0].strip(), row[1].strip().lower(), row[3].strip(), row[4].strip())


def existing_keys(rows):
    out = set()
    for row in rows[1:] if rows and rows[0][:4] == HEADERS[:4] else rows:
        rk = row_key(row)
        if any(rk):
            out.add(rk)
    return out


def normalize_company_name(s):
    return re.sub(r'\s+', ' ', (s or '').strip()).lower()


def normalize_amount_value(s):
    try:
        return f"{float(str(s).replace(',', '').strip()):.2f}"
    except Exception:
        return ''


def parse_iso_date(s):
    try:
        return datetime.strptime((s or '').strip(), '%Y-%m-%d').date()
    except Exception:
        return None


def is_semantic_duplicate(candidate, rows, window_days=7):
    c_date = parse_iso_date(candidate[0])
    c_company = normalize_company_name(candidate[1])
    c_amount = normalize_amount_value(candidate[3])
    if not c_company or not c_amount:
        return False
    data_rows = rows[1:] if rows and rows[0][:4] == HEADERS[:4] else rows
    for row in data_rows:
        row = list(row) + [''] * 5
        r_company = normalize_company_name(row[1])
        r_amount = normalize_amount_value(row[3])
        if r_company != c_company or r_amount != c_amount:
            continue
        r_date = parse_iso_date(row[0])
        if c_date and r_date:
            if abs((c_date - r_date).days) <= window_days:
                return True
        else:
            return True
    return False


def existing_message_ids(rows):
    out = set()
    data_rows = rows[1:] if rows and rows[0][:4] == HEADERS[:4] else rows
    for row in data_rows:
        if len(row) >= 5:
            msgid = str(row[4]).strip()
            if msgid and msgid != 'source_message_id':
                out.add(msgid)
    return out


def load_processed_ids(path):
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_processed_ids(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    tmp.replace(path)


def append_rows(sheet_id, tab, rows, account):
    run([gog_bin(), 'sheets', 'append', sheet_id, f'{tab}!A:E', '--account', account, '--values-json', json.dumps(rows), '--insert', 'INSERT_ROWS', '--json', '--no-input'])


def archive_messages(account, message_ids):
    if not message_ids:
        return
    run([gog_bin(), 'gmail', 'batch', 'modify', *message_ids, '--account', account, '--remove', 'UNREAD', '--remove', 'INBOX', '--json', '--no-input'])


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + '\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--gmail-account', default=DEFAULT_GMAIL_ACCOUNT)
    ap.add_argument('--sheets-account', default=DEFAULT_SHEETS_ACCOUNT)
    ap.add_argument('--sheet-id', default=DEFAULT_SHEET_ID)
    ap.add_argument('--tab', default=DEFAULT_TAB)
    ap.add_argument('--max', type=int, default=25)
    ap.add_argument('--query', default='in:inbox newer_than:2d')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    rows = ensure_header(args.sheet_id, args.tab, args.sheets_account)
    seen = existing_keys(rows)
    seen_message_ids = existing_message_ids(rows)
    processed_ids = load_processed_ids(PROCESSED_IDS_PATH)

    search = run_json([gog_bin(), 'gmail', 'messages', 'search', args.query, '--max', str(args.max), '--account', args.gmail_account, '--json', '--no-input'])
    messages = search.get('messages', [])
    appended = []
    examined = []
    archive_after_success = []

    for msg in messages:
        msgid = msg.get('id')
        detail = run_json([gog_bin(), 'gmail', 'get', msgid, '--account', args.gmail_account, '--json', '--no-input'])
        body = detail.get('body', '') or ''
        headers = detail.get('headers', {}) or {}
        subject = headers.get('subject', '')
        from_header = headers.get('from', '')
        if not looks_bill_like(subject, body):
            continue
        date_val = extract_date(body, headers.get('date'))
        amount = extract_amount(body)
        company, category = classify_company_and_category(body, from_header, subject)
        candidate = [date_val, company, category, amount, msgid]
        key = row_key(candidate)
        already_local = msgid in processed_ids
        already_sheet = msgid in seen_message_ids
        already_semantic = is_semantic_duplicate(candidate, rows)
        already = already_local or already_sheet or already_semantic
        examined.append({
            'message_id': msgid,
            'subject': subject,
            'from': from_header,
            'parsed': {
                'bill_or_due_date': date_val,
                'company_name': company,
                'category': category,
                'amount': amount,
                'source_message_id': msgid,
            },
            'duplicate': already,
            'duplicate_reason': 'local_ledger' if already_local else ('sheet_message_id' if already_sheet else ('sheet_semantic_match' if already_semantic else '')),
        })
        if not amount:
            continue
        if already_sheet and not already_local and not args.dry_run:
            processed_ids[msgid] = {
                'recorded_at': datetime.now(timezone.utc).isoformat(),
                'source': 'sheet_backfill',
                'row': candidate,
            }
            archive_after_success.append(msgid)
            continue
        if already:
            continue
        appended.append(candidate)
        seen.add(key)
        seen_message_ids.add(msgid)

    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    save_json(ARCHIVE_DIR / f'run-{stamp}.json', {'query': args.query, 'examined': examined, 'append_candidates': appended})
    if not args.dry_run:
        if appended:
            append_rows(args.sheet_id, args.tab, appended, args.sheets_account)
            recorded_at = datetime.now(timezone.utc).isoformat()
            for row in appended:
                processed_ids[row[4]] = {
                    'recorded_at': recorded_at,
                    'source': 'append',
                    'row': row,
                }
                archive_after_success.append(row[4])
        if archive_after_success:
            save_processed_ids(PROCESSED_IDS_PATH, processed_ids)
            archive_messages(args.gmail_account, archive_after_success)
    summary = {
        'ok': True,
        'gmail_account': args.gmail_account,
        'sheet_id': args.sheet_id,
        'tab': args.tab,
        'query': args.query,
        'messages_seen': len(messages),
        'rows_appended': len(appended),
        'rows': appended,
        'archive': str(ARCHIVE_DIR / f'run-{stamp}.json'),
        'marked_read': len(archive_after_success),
    }
    save_json(STATE_DIR / 'last-run.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print(json.dumps({'ok': False, 'error': str(e)}), file=sys.stderr)
        raise
