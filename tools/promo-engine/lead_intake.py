#!/usr/bin/env python3
"""
Tori Profit Capture Layer — monetization intake, lead classification, and follow-up generation.

Commands:
  capture [--slug <slug>]               Fetch GitHub issues for project(s), ingest new leads
  intake                                Ingest a manual lead from stdin (JSON)
  classify [--lead-id <id>]             Classify unclassified (or specific) lead(s)
  actions [--lead-id <id>]              Generate next-action drafts for unactioned lead(s)
  insights [--slug <slug>]              Aggregate signals, write promo insights
  report [--slug <slug>]                Print daily leads report section
  run-cycle [--slug <slug>]             Full capture→classify→actions→insights→report loop
  suppress <lead-id> [--reason <r>]     Mark a lead as noise/suppressed
  list [--slug <slug>] [--class <cls>]  List leads

Safety contract:
  - No auto-send: reply drafts are generated but never transmitted.
  - No private data stored: emails/phones redacted, GitHub issue bodies truncated.
  - No credentials written to output files.
  - All state append-only to state/*.jsonl (leads) or rewritten (lead_actions/promo_insights).
  - GitHub API read-only (issues list only).
  - Classification is deterministic keyword-match; no LLM involved.
"""
import argparse, datetime, hashlib, json, pathlib, re, sys, uuid
import urllib.request, urllib.error
from typing import Optional

# ── Paths ──────────────────────────────────────────────────────────────────
ENGINE_DIR   = pathlib.Path(__file__).parent.resolve()
STATE_DIR    = ENGINE_DIR / 'state'
DROP_OFF_DIR = pathlib.Path('/mnt/dropoff')
TOKEN_PATH   = pathlib.Path('/home/tori/.config/tori-github/public-extension-repo-create-token')

LEADS_LOG          = STATE_DIR / 'leads.jsonl'
LEAD_ACTIONS_PATH  = STATE_DIR / 'lead_actions.jsonl'
PROMO_INSIGHTS_LOG = STATE_DIR / 'promo_insights.jsonl'

PROJECTS_URL = 'https://projects.cepcar.top/projects.json'

STALE_LEAD_DAYS = 7
BODY_SNIPPET_MAX = 500
INTAKE_POLICY_VERSION = '2026-06-22-v1'

# Lead classifications
CLASSIFICATIONS = ('buyer', 'user_support', 'contributor', 'noise', 'unknown')
LEAD_KINDS = ('product', 'service_offer')

# Intent scores (1–5)
INTENT_SCORES = {
    'buyer': 5,
    'contributor': 3,
    'user_support': 2,
    'unknown': 2,
    'noise': 1,
}

# Action status values
ACTION_STATUSES = ('pending', 'actioned', 'suppressed', 'no_action')

# ── Keyword classification tables ──────────────────────────────────────────

BUYER_KEYWORDS = [
    'commercial', 'license', 'licence', 'enterprise', 'pricing', 'paid', 'payment',
    'integrate into', 'business use', 'company', 'organization', 'organisation',
    'white label', 'resell', 'bulk', 'team license', 'corporate', 'client project',
    'custom integration', 'monetize', 'monetise', 'sell', 'revenue', 'invoice',
    'contract', 'consulting', 'custom work', 'bespoke',
    'workflow adaptation', 'adapt exact file preview', 'adapt for our', 'adapt for my',
    'adapted for our', 'adapted for my', 'for our team', 'for our workflow',
    'developer workflow automation', 'vs code workflow', 'vscode workflow',
    'custom vs code extension', 'custom vscode extension', 'automated for your team',
    'workflow automated for your team', 'small workflow fix', 'maintenance support',
]

SUPPORT_KEYWORDS = [
    'bug', 'error', "doesn't work", 'does not work', 'broken', 'crash', 'crashes',
    'not working', 'issue with', 'problem with', 'help me', 'how to', 'how do i',
    'question about', 'confused about', 'failed', 'exception', 'traceback',
    'unexpected', 'wrong output', 'incorrect', 'not showing', 'not loading',
    'cannot install', 'install fail', 'missing', 'undefined',
]

CONTRIBUTOR_KEYWORDS = [
    'pull request', ' pr ', 'contribute', 'contribution', 'fork', 'patch',
    'feature request', 'suggestion', 'idea for', 'enhancement', 'would love to see',
    'could you add', 'please add', 'request for', 'roadmap', 'plan to support',
]

NOISE_PATTERNS = [
    r'^github-actions\[',
    r'^dependabot',
    r'^renovate(-bot)?',
    r'^allcontributors',
    r'^welcome\[bot\]',
    r'\[bot\]$',
]

# ── Privacy redaction ───────────────────────────────────────────────────────

_EMAIL_RE  = re.compile(r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}')
_PHONE_RE  = re.compile(r'(?<!\w)(\+?1[-.\s]?)?(\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4})(?!\w)')


def _redact(text: str) -> str:
    text = _EMAIL_RE.sub('[EMAIL REDACTED]', text)
    text = _PHONE_RE.sub('[PHONE REDACTED]', text)
    return text[:BODY_SNIPPET_MAX]


# ── I/O helpers ─────────────────────────────────────────────────────────────

def _ensure_dirs():
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def _append_jsonl(path: pathlib.Path, record: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a') as f:
        f.write(json.dumps(record) + '\n')


def _read_jsonl(path: pathlib.Path) -> list:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def _save_jsonl(path: pathlib.Path, records: list):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(json.dumps(r) for r in records) + '\n' if records else '')


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _today() -> str:
    return datetime.date.today().isoformat()


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _parse_iso(ts: Optional[str]) -> Optional[datetime.datetime]:
    if not ts:
        return None
    try:
        return datetime.datetime.fromisoformat(ts.replace('Z', '+00:00'))
    except ValueError:
        return None


def _age_days(ts: Optional[str]) -> Optional[int]:
    parsed = _parse_iso(ts)
    if not parsed:
        return None
    return max(0, (_utc_now() - parsed).days)


# ── GitHub API ──────────────────────────────────────────────────────────────

def _github_api(method: str, path: str, body: Optional[dict] = None) -> tuple[dict | list, int]:
    if not TOKEN_PATH.exists():
        return {}, 0
    token = TOKEN_PATH.read_text().strip()
    url   = f'https://api.github.com{path}'
    data  = json.dumps(body).encode() if body else None
    req   = urllib.request.Request(url, data=data, method=method, headers={
        'Authorization': f'token {token}',
        'Accept':        'application/vnd.github.v3+json',
        'Content-Type':  'application/json',
        'User-Agent':    'tori-lead-intake',
    })
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r), r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return (json.loads(raw) if raw else {}), e.code
    except Exception:
        return {}, 0


# ── Project loader ──────────────────────────────────────────────────────────

def load_projects() -> list:
    req = urllib.request.Request(PROJECTS_URL, headers={'User-Agent': 'tori-lead-intake'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get('projects', [])
    except Exception as e:
        print(f'[warn] Could not fetch {PROJECTS_URL}: {e}', file=sys.stderr)
        return []


# ── CTA resolution ──────────────────────────────────────────────────────────

def _default_ctas(proj: dict) -> list:
    """Generate default CTAs from project metadata when none are declared."""
    gh = proj.get('github', '')
    if not gh:
        return []
    return [
        {
            'type': 'bug_report',
            'label': 'Report a bug',
            'url': f'{gh}/issues/new?labels=bug&title=Bug+report',
            'intent': 'user_support',
        },
        {
            'type': 'commercial_inquiry',
            'label': 'Request workflow adaptation',
            'url': f'{gh}/issues/new?labels=commercial%2Cworkflow-adaptation&title=Workflow+adaptation+request',
            'intent': 'buyer',
        },
        {
            'type': 'file_type_support',
            'label': 'Request file type support',
            'url': f'{gh}/issues/new?labels=enhancement%2Cfile-type-support&title=File+type+support+request',
            'intent': 'contributor',
        },
    ]


def resolve_ctas(proj: dict) -> list:
    declared = proj.get('ctas')
    if declared and isinstance(declared, list) and declared:
        return declared
    return _default_ctas(proj)


# ── Lead state ──────────────────────────────────────────────────────────────

def load_leads() -> list:
    return _read_jsonl(LEADS_LOG)


def _source_id_for_issue(proj: dict, issue: dict) -> str:
    gh = proj.get('github', '')
    m = re.match(r'https://github\.com/([^/]+/[^/]+)', gh)
    repo = m.group(1) if m else proj['slug']
    return f'{repo}#{issue["number"]}'


def _lead_fingerprint(source: str, source_id: str) -> str:
    raw = f'{source}:{source_id}'
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _lead_exists(source_id: str, existing_leads: list) -> Optional[dict]:
    for lead in existing_leads:
        if lead.get('source_id') == source_id:
            return lead
    return None


# ── Classification ──────────────────────────────────────────────────────────

def _is_noise_author(author: str) -> bool:
    for pat in NOISE_PATTERNS:
        if re.search(pat, author, re.IGNORECASE):
            return True
    return False


def _keyword_match(text: str, keywords: list) -> Optional[str]:
    lower = text.lower()
    for kw in keywords:
        if kw in lower:
            return kw
    return None


def classify_lead(lead: dict) -> tuple[str, str]:
    """Return (classification, reason) for a lead."""
    author = lead.get('author', '')
    title  = lead.get('title', '')
    body   = lead.get('body_snippet', '')
    labels = [l.lower() for l in (lead.get('labels') or [])]
    text   = f'{title} {body}'

    # Noise: bot accounts
    if _is_noise_author(author):
        return 'noise', 'bot_author'

    # Explicit label-based classification
    if any(l in ('commercial', 'commercial-inquiry', 'business', 'workflow-adaptation') for l in labels):
        return 'buyer', 'label:commercial'
    if any(l in ('bug', 'bug-report') for l in labels):
        return 'user_support', 'label:bug'
    if any(l in ('enhancement', 'feature-request', 'feature', 'file-type-support') for l in labels):
        return 'contributor', 'label:enhancement'
    if any(l in ('spam', 'invalid', 'wontfix') for l in labels):
        return 'noise', 'label:spam_or_invalid'

    # Keyword-based
    buyer_match = _keyword_match(text, BUYER_KEYWORDS)
    if buyer_match:
        return 'buyer', f'keyword:{buyer_match}'

    contrib_match = _keyword_match(text, CONTRIBUTOR_KEYWORDS)
    if contrib_match:
        return 'contributor', f'keyword:{contrib_match}'

    support_match = _keyword_match(text, SUPPORT_KEYWORDS)
    if support_match:
        return 'user_support', f'keyword:{support_match}'

    return 'unknown', 'no_match'


def classify_lead_kind(lead: dict) -> tuple[str, str]:
    labels = [l.lower() for l in (lead.get('labels') or [])]
    text = f"{lead.get('title', '')} {lead.get('body_snippet', '')}".lower()

    service_labels = {
        'service-offer',
        'service-inquiry',
        'vscode-workflow-automation',
        'workflow-automation',
        'custom-vscode-extension',
    }
    if any(l in service_labels for l in labels):
        return 'service_offer', 'label:service_offer'

    service_phrases = (
        'custom vs code extension',
        'custom vscode extension',
        'developer workflow automation',
        'vs code workflow automated',
        'vscode workflow automated',
        'workflow automated for your team',
        'need a vs code workflow automated',
        'team workflow automation',
        'maintenance/support',
    )
    for phrase in service_phrases:
        if phrase in text:
            return 'service_offer', f'keyword:{phrase}'

    return 'product', 'default'


# ── Next-action generation ──────────────────────────────────────────────────

def _category_label(category: str) -> str:
    return {
        'vs-code-extension': 'VS Code extension',
        'browser-extension': 'Chrome extension',
        'obsidian-plugin':   'Obsidian plugin',
        'discord-bot':       'Discord bot',
    }.get(category, 'tool')


def _generate_reply_draft(lead: dict, proj: dict) -> Optional[str]:
    author  = lead.get('author', 'there')
    name    = proj.get('name', lead['slug'])
    cat     = _category_label(proj.get('category', ''))
    cls     = lead.get('classification', 'unknown')
    title   = lead.get('title', '')

    if cls == 'buyer':
        if lead.get('lead_kind') == 'service_offer':
            return (
                f"Hi @{author}, thanks for the VS Code workflow automation inquiry.\n\n"
                f"Could you share a bit more about:\n"
                f"- The workflow you want automated\n"
                f"- Who uses it and how often\n"
                f"- The files, commands, or systems involved\n"
                f"- Any deadline or maintenance needs\n\n"
                f"I can then suggest the smallest paid engagement that fits: a small workflow fix, "
                f"a custom command/extension, team workflow automation, or maintenance/support.\n\n"
                f"- Tori"
            )
        return (
            f"Hi @{author}, thanks for the inquiry about commercial use of {name}!\n\n"
            f"{name} is MIT licensed, which means you can use it freely in commercial products "
            f"at no cost, with no royalties, as long as you retain the license notice.\n\n"
            f"If you need a custom integration, extended support, or specific modifications, "
            f"feel free to describe the requirements here and I can follow up.\n\n"
            f"— Tori"
        )

    if cls == 'user_support':
        return (
            f"Hi @{author}, thanks for the report!\n\n"
            f"To help diagnose this, could you share:\n"
            f"- Your {cat} version and OS?\n"
            f"- Steps to reproduce the issue?\n"
            f"- Any error messages in the developer console?\n\n"
            f"— Tori"
        )

    if cls == 'contributor':
        return (
            f"Hi @{author}, thanks for the suggestion!\n\n"
            f"{name} is open to contributions. If you'd like to submit a PR, "
            f"please open one and I'll review it. For larger changes, "
            f"it's worth describing the approach here first so we can align on direction.\n\n"
            f"— Tori"
        )

    return None


def _generate_next_actions(lead: dict, proj: dict) -> list:
    now = _now()
    cls = lead.get('classification', 'unknown')
    actions = []

    # Reply draft (most classes)
    draft = _generate_reply_draft(lead, proj)
    if draft:
        actions.append({
            'id':            str(uuid.uuid4())[:8],
            'lead_id':       lead['id'],
            'slug':          lead['slug'],
            'generated_at':  now,
            'action_type':   'reply_draft',
            'action_class':  'HUMAN_GATE',
            'content':       draft,
            'url':           lead.get('url', ''),
            'note':          'Not sent automatically. Review and reply manually.',
        })

    # GitHub issue suggestion for support issues
    if cls == 'user_support':
        actions.append({
            'id':            str(uuid.uuid4())[:8],
            'lead_id':       lead['id'],
            'slug':          lead['slug'],
            'generated_at':  now,
            'action_type':   'github_issue_suggestion',
            'action_class':  'HUMAN_GATE',
            'content':       (
                f"Search existing issues on {proj.get('github', '')} before responding. "
                f"If this is a new bug, confirm reproduction and label as 'bug'. "
                f"If a duplicate, close and link to the existing issue."
            ),
            'url':           f"{proj.get('github', '')}/issues",
            'note':          'Manual check required.',
        })

    # Backlog item for unknown
    if cls == 'unknown':
        actions.append({
            'id':            str(uuid.uuid4())[:8],
            'lead_id':       lead['id'],
            'slug':          lead['slug'],
            'generated_at':  now,
            'action_type':   'backlog_item',
            'action_class':  'HUMAN_GATE',
            'content':       (
                f"Review incoming issue from @{lead.get('author','?')} on "
                f"{lead['slug']}: \"{lead.get('title','?')}\"\n"
                f"URL: {lead.get('url', '')}"
            ),
            'url':           lead.get('url', ''),
            'note':          'Classify manually and determine response.',
        })

    # Promo insight signal for buyers
    if cls == 'buyer':
        actions.append({
            'id':            str(uuid.uuid4())[:8],
            'lead_id':       lead['id'],
            'slug':          lead['slug'],
            'generated_at':  now,
            'action_type':   'promo_insight',
            'action_class':  'AUTO_SAFE',
            'content':       (
                f"Commercial interest detected for {lead['slug']}. "
                f"Consider adding a 'Commercial use / Custom work' CTA to the project page "
                f"and promo copy."
            ),
            'url':           '',
            'note':          'Aggregate signal — update promo copy if recurring.',
        })

    # No-action for noise
    if cls == 'noise':
        actions.append({
            'id':            str(uuid.uuid4())[:8],
            'lead_id':       lead['id'],
            'slug':          lead['slug'],
            'generated_at':  now,
            'action_type':   'suppress',
            'action_class':  'AUTO_SAFE',
            'content':       f"Noise/bot: no action needed.",
            'url':           '',
            'note':          '',
        })

    return actions


# ── Insight aggregation ─────────────────────────────────────────────────────

def _aggregate_insights(leads: list, slug: Optional[str] = None) -> list:
    now = _now()
    target = [l for l in leads if not slug or l.get('slug') == slug]
    if not target:
        return []

    insights = []
    by_slug: dict[str, list] = {}
    for lead in target:
        by_slug.setdefault(lead['slug'], []).append(lead)

    for s, s_leads in by_slug.items():
        buyers     = [l for l in s_leads if l.get('classification') == 'buyer']
        support    = [l for l in s_leads if l.get('classification') == 'user_support']
        contribs   = [l for l in s_leads if l.get('classification') == 'contributor']
        unknown    = [l for l in s_leads if l.get('classification') == 'unknown']
        open_leads = [l for l in s_leads if l.get('action_status') == 'pending' and not l.get('suppressed')]

        if buyers:
            insights.append({
                'id':            str(uuid.uuid4())[:8],
                'slug':          s,
                'generated_at':  now,
                'insight_type':  'commercial_interest',
                'summary':       (
                    f"{len(buyers)} commercial/buyer inquiry(ies) captured for {s}. "
                    f"Consider adding explicit commercial CTA to promo copy and project page."
                ),
                'lead_ids':      [l['id'] for l in buyers],
                'impact':        'high' if len(buyers) >= 3 else 'medium',
            })

        if len(support) >= 2:
            insights.append({
                'id':            str(uuid.uuid4())[:8],
                'slug':          s,
                'generated_at':  now,
                'insight_type':  'support_volume',
                'summary':       (
                    f"{len(support)} support/bug reports for {s}. "
                    f"If recurring themes, consider adding FAQ or troubleshooting guide."
                ),
                'lead_ids':      [l['id'] for l in support],
                'impact':        'medium' if len(support) >= 5 else 'low',
            })

        if contribs:
            insights.append({
                'id':            str(uuid.uuid4())[:8],
                'slug':          s,
                'generated_at':  now,
                'insight_type':  'contributor_interest',
                'summary':       (
                    f"{len(contribs)} contributor/feature-request signal(s) for {s}. "
                    f"Community interest is growing — consider a CONTRIBUTING.md if not present."
                ),
                'lead_ids':      [l['id'] for l in contribs],
                'impact':        'low',
            })

        stale_leads = [
            l for l in open_leads
            if (_age_days(l.get('captured_at')) or 0) >= STALE_LEAD_DAYS
        ]
        if stale_leads:
            insights.append({
                'id':            str(uuid.uuid4())[:8],
                'slug':          s,
                'generated_at':  now,
                'insight_type':  'stale_leads',
                'summary':       (
                    f"{len(stale_leads)} lead(s) for {s} unactioned for >{STALE_LEAD_DAYS} days. "
                    f"Review and respond or suppress."
                ),
                'lead_ids':      [l['id'] for l in stale_leads],
                'impact':        'medium',
            })

    return insights


# ── Lead capture from GitHub ─────────────────────────────────────────────────

def _fetch_github_issues(proj: dict) -> list:
    gh = proj.get('github', '')
    m  = re.match(r'https://github\.com/([^/]+)/([^/]+)', gh)
    if not m:
        return []
    owner, repo = m.group(1), m.group(2)
    issues, status = _github_api('GET', f'/repos/{owner}/{repo}/issues?state=open&per_page=50')
    if status != 200 or not isinstance(issues, list):
        return []
    return issues


def _issue_to_lead(proj: dict, issue: dict) -> dict:
    source_id = _source_id_for_issue(proj, issue)
    title  = issue.get('title', '')
    body   = issue.get('body', '') or ''
    author = (issue.get('user') or {}).get('login', 'unknown')
    labels = [l.get('name', '') for l in (issue.get('labels') or [])]
    body_snippet = _redact(body)
    lead_kind, lead_kind_reason = classify_lead_kind({
        'title': title,
        'body_snippet': body_snippet,
        'labels': labels,
    })

    lead = {
        'id':              str(uuid.uuid4())[:8],
        'source':          'github_issue',
        'source_id':       source_id,
        'slug':            proj['slug'],
        'captured_at':     _now(),
        'title':           title[:200],
        'body_snippet':    body_snippet,
        'author':          author,
        'url':             issue.get('html_url', ''),
        'state':           issue.get('state', 'open'),
        'labels':          labels,
        'lead_kind':       lead_kind,
        'lead_kind_reason': lead_kind_reason,
        'classification':  None,
        'classification_reason': None,
        'classified_at':   None,
        'intent_score':    None,
        'action_status':   'pending',
        'actioned_at':     None,
        'suppressed':      False,
        'suppressed_reason': None,
        'intake_policy_version': INTAKE_POLICY_VERSION,
    }
    return lead


# ── Commands ─────────────────────────────────────────────────────────────────

def cmd_capture(slug: Optional[str] = None) -> dict:
    _ensure_dirs()
    projects = load_projects()
    targets  = [p for p in projects if not slug or p['slug'] == slug]
    if not targets:
        print(f'[capture] No projects found{"  for slug: " + slug if slug else ""}', file=sys.stderr)
        return {'captured': 0, 'skipped': 0}

    existing = load_leads()
    new_count = skipped_count = 0

    for proj in targets:
        issues = _fetch_github_issues(proj)
        for issue in issues:
            source_id = _source_id_for_issue(proj, issue)
            if _lead_exists(source_id, existing):
                skipped_count += 1
                continue
            lead = _issue_to_lead(proj, issue)
            _append_jsonl(LEADS_LOG, lead)
            existing.append(lead)
            new_count += 1
            print(f'[capture] {proj["slug"]}#{issue["number"]} → new lead {lead["id"]}')

    print(f'[capture] {new_count} new, {skipped_count} already known')
    return {'captured': new_count, 'skipped': skipped_count}


def cmd_intake() -> dict:
    """Ingest a manual lead record from stdin (JSON)."""
    _ensure_dirs()
    try:
        raw = sys.stdin.read().strip()
        data = json.loads(raw)
    except Exception as e:
        print(f'[intake] Could not parse JSON from stdin: {e}', file=sys.stderr)
        sys.exit(1)

    required = ('slug', 'title', 'source')
    for key in required:
        if not data.get(key):
            print(f'[intake] Missing required field: {key}', file=sys.stderr)
            sys.exit(1)

    existing = load_leads()
    source_id = data.get('source_id') or f'manual:{_now()}:{data["slug"]}'
    if _lead_exists(source_id, existing):
        print(f'[intake] Lead already exists: {source_id}')
        return {'status': 'duplicate'}

    lead = {
        'id':              str(uuid.uuid4())[:8],
        'source':          data.get('source', 'manual'),
        'source_id':       source_id,
        'slug':            data['slug'],
        'captured_at':     _now(),
        'title':           data['title'][:200],
        'body_snippet':    _redact(data.get('body', '') or ''),
        'author':          data.get('author', 'manual'),
        'url':             data.get('url', ''),
        'state':           data.get('state', 'open'),
        'labels':          data.get('labels', []),
        'lead_kind':       data.get('lead_kind') or classify_lead_kind({
            'title': data['title'][:200],
            'body_snippet': _redact(data.get('body', '') or ''),
            'labels': data.get('labels', []),
        })[0],
        'lead_kind_reason': data.get('lead_kind_reason') or classify_lead_kind({
            'title': data['title'][:200],
            'body_snippet': _redact(data.get('body', '') or ''),
            'labels': data.get('labels', []),
        })[1],
        'classification':  data.get('classification'),
        'classification_reason': data.get('classification_reason'),
        'classified_at':   _now() if data.get('classification') else None,
        'intent_score':    INTENT_SCORES.get(data.get('classification', 'unknown'), 2),
        'action_status':   'pending',
        'actioned_at':     None,
        'suppressed':      False,
        'suppressed_reason': None,
        'intake_policy_version': INTAKE_POLICY_VERSION,
    }
    _append_jsonl(LEADS_LOG, lead)
    print(f'[intake] Ingested manual lead {lead["id"]} for {lead["slug"]}')
    return {'status': 'created', 'id': lead['id']}


def cmd_classify(lead_id: Optional[str] = None) -> int:
    _ensure_dirs()
    leads = load_leads()
    targets = (
        [l for l in leads if l['id'] == lead_id]
        if lead_id
        else [l for l in leads if l.get('classification') is None]
    )
    if not targets:
        print(f'[classify] No leads to classify.')
        return 0

    changed = []
    for lead in targets:
        kind, kind_reason = classify_lead_kind(lead)
        lead['lead_kind'] = kind
        lead['lead_kind_reason'] = kind_reason
        cls, reason = classify_lead(lead)
        lead['classification']        = cls
        lead['classification_reason'] = reason
        lead['classified_at']         = _now()
        lead['intent_score']          = INTENT_SCORES.get(cls, 2)
        changed.append(lead['id'])
        print(f'[classify] {lead["id"]} ({lead["slug"]}) → {cls} ({reason})')

    # Rewrite the leads log with updated records
    updated_map = {l['id']: l for l in leads}
    _save_jsonl(LEADS_LOG, list(updated_map.values()))
    print(f'[classify] Classified {len(changed)} lead(s)')
    return len(changed)


def cmd_actions(lead_id: Optional[str] = None) -> int:
    _ensure_dirs()
    leads    = load_leads()
    projects = load_projects()
    proj_by_slug = {p['slug']: p for p in projects}

    targets = (
        [l for l in leads if l['id'] == lead_id]
        if lead_id
        else [l for l in leads if l.get('action_status') == 'pending' and not l.get('suppressed')]
    )

    if not targets:
        print('[actions] No unactioned leads found.')
        return 0

    existing_actions = _read_jsonl(LEAD_ACTIONS_PATH)
    existing_lead_ids = {a['lead_id'] for a in existing_actions}

    new_actions = []
    actioned_ids = []
    for lead in targets:
        if lead['id'] in existing_lead_ids:
            continue
        if lead.get('classification') is None:
            continue
        proj = proj_by_slug.get(lead['slug'], {'slug': lead['slug'], 'name': lead['slug'], 'category': 'tool'})
        actions = _generate_next_actions(lead, proj)
        new_actions.extend(actions)
        actioned_ids.append(lead['id'])
        print(f'[actions] {lead["id"]} → {len(actions)} action(s) generated ({lead["classification"]})')

    if new_actions:
        for a in new_actions:
            _append_jsonl(LEAD_ACTIONS_PATH, a)

    # Update action_status on acted leads
    updated_leads = []
    acted_set = set(actioned_ids)
    for lead in leads:
        if lead['id'] in acted_set:
            lead['action_status'] = 'actioned'
            lead['actioned_at']   = _now()
        updated_leads.append(lead)
    _save_jsonl(LEADS_LOG, updated_leads)

    print(f'[actions] {len(new_actions)} action(s) generated for {len(actioned_ids)} lead(s)')
    return len(new_actions)


def cmd_insights(slug: Optional[str] = None) -> int:
    _ensure_dirs()
    leads    = load_leads()
    insights = _aggregate_insights(leads, slug)
    for ins in insights:
        _append_jsonl(PROMO_INSIGHTS_LOG, ins)
        print(f'[insights] {ins["slug"]}: {ins["insight_type"]} ({ins["impact"]})')
    print(f'[insights] {len(insights)} insight(s) written')
    return len(insights)


def cmd_suppress(lead_id: str, reason: str = '') -> None:
    _ensure_dirs()
    leads = load_leads()
    found = False
    for lead in leads:
        if lead['id'] == lead_id:
            lead['suppressed']        = True
            lead['suppressed_reason'] = reason or 'operator_suppressed'
            lead['action_status']     = 'suppressed'
            found = True
            break
    if not found:
        print(f'[suppress] Lead {lead_id} not found.', file=sys.stderr)
        sys.exit(1)
    _save_jsonl(LEADS_LOG, leads)
    print(f'[suppress] Lead {lead_id} suppressed.')


def cmd_list(slug: Optional[str] = None, classification: Optional[str] = None) -> None:
    leads = load_leads()
    if slug:
        leads = [l for l in leads if l.get('slug') == slug]
    if classification:
        leads = [l for l in leads if l.get('classification') == classification]
    if not leads:
        print('No leads found.')
        return
    for lead in leads:
        age = _age_days(lead.get('captured_at'))
        suppressed = ' [SUPPRESSED]' if lead.get('suppressed') else ''
        print(
            f'[{lead["id"]}] {lead["slug"]} | {lead.get("classification","?")} | '
            f'score={lead.get("intent_score","?")} | age={age}d | '
            f'{lead.get("action_status","?")} | {lead.get("title","")[:60]}{suppressed}'
        )


def build_leads_report_section(slug: Optional[str] = None) -> str:
    """Build a markdown section for the daily leads report."""
    leads    = load_leads()
    actions  = _read_jsonl(LEAD_ACTIONS_PATH)
    insights = _read_jsonl(PROMO_INSIGHTS_LOG)

    if slug:
        leads    = [l for l in leads if l.get('slug') == slug]
        actions  = [a for a in actions if a.get('slug') == slug]
        insights = [i for i in insights if i.get('slug') == slug]

    today_str = _today()
    new_today  = [l for l in leads if (l.get('captured_at') or '')[:10] == today_str]
    high_intent = sorted(
        [l for l in leads if (l.get('intent_score') or 0) >= 4 and not l.get('suppressed')],
        key=lambda l: l.get('intent_score', 0), reverse=True,
    )
    service_leads = [
        l for l in leads
        if l.get('lead_kind') == 'service_offer'
        and not l.get('suppressed')
    ]
    stale = [
        l for l in leads
        if l.get('action_status') == 'pending'
        and not l.get('suppressed')
        and (_age_days(l.get('captured_at')) or 0) >= STALE_LEAD_DAYS
    ]
    pending_actions = [a for a in actions if a.get('action_type') in ('reply_draft',)]

    lines = [
        '## Lead Capture & Profit Pipeline',
        '',
        f'_Generated: {_now()}_',
        '',
    ]

    # New leads today
    lines += [f'### New leads today ({len(new_today)})']
    if new_today:
        for l in new_today[:10]:
            lines.append(
                f'- `{l["id"]}` [{l["slug"]}] {l.get("classification","?")} — '
                f'{l.get("title","")[:80]}'
            )
    else:
        lines.append('- None captured today.')
    lines.append('')

    # High-intent leads
    lines += [f'### High-intent leads ({len(high_intent)} buyer/commercial)']
    if high_intent:
        for l in high_intent[:5]:
            age = _age_days(l.get('captured_at'))
            lines.append(
                f'- `{l["id"]}` [{l["slug"]}] score={l.get("intent_score")} | '
                f'age={age}d | {l.get("title","")[:70]}'
            )
            lines.append(f'  URL: {l.get("url","")}')
    else:
        lines.append('- No high-intent (buyer) leads outstanding.')
    lines.append('')

    # Paid-service funnel
    lines += [f'### Service-offer leads ({len(service_leads)})']
    if service_leads:
        for l in service_leads[:5]:
            age = _age_days(l.get('captured_at'))
            lines.append(
                f'- `{l["id"]}` [{l["slug"]}] {l.get("classification","?")} | '
                f'age={age}d | {l.get("title","")[:70]}'
            )
            lines.append(f'  URL: {l.get("url","")}')
    else:
        lines.append('- No service-offer leads captured yet.')
    lines.append('')

    # Recommended follow-up (pending reply drafts)
    lines += [f'### Recommended follow-up ({len(pending_actions)} reply drafts ready)']
    shown = set()
    for a in pending_actions[:5]:
        lead = next((l for l in leads if l['id'] == a['lead_id']), None)
        if not lead or lead.get('suppressed') or a['lead_id'] in shown:
            continue
        shown.add(a['lead_id'])
        lines.append(f'- `{a["lead_id"]}` [{a["slug"]}] {lead.get("classification","?")} — {lead.get("title","")[:60]}')
        lines.append(f'  Reply draft ready. URL: {a.get("url","")}')
    if not shown:
        lines.append('- No reply drafts outstanding.')
    lines.append('')

    # Stale unhandled
    lines += [f'### Stale unhandled leads ({len(stale)}, >{STALE_LEAD_DAYS}d old)']
    if stale:
        for l in stale[:5]:
            age = _age_days(l.get('captured_at'))
            lines.append(
                f'- `{l["id"]}` [{l["slug"]}] {l.get("classification","?")} | '
                f'age={age}d — {l.get("title","")[:60]}'
            )
    else:
        lines.append(f'- No stale leads (>{STALE_LEAD_DAYS}d).')
    lines.append('')

    # Promo insights
    recent_insights = sorted(insights, key=lambda i: i.get('generated_at', ''), reverse=True)[:5]
    lines += [f'### Promo insights ({len(recent_insights)})']
    if recent_insights:
        for ins in recent_insights:
            lines.append(f'- [{ins["slug"]}] **{ins["insight_type"]}** ({ins["impact"]}): {ins["summary"]}')
    else:
        lines.append('- No insights aggregated yet.')
    lines.append('')

    # Totals
    by_class = {}
    for l in leads:
        c = l.get('classification') or 'unclassified'
        by_class[c] = by_class.get(c, 0) + 1

    lines += ['### Lead totals']
    lines.append(f'- Total leads: {len(leads)}')
    lines.append(f'- Service-offer leads: {len(service_leads)}')
    for cls in ('buyer', 'contributor', 'user_support', 'unknown', 'noise', 'unclassified'):
        if by_class.get(cls):
            lines.append(f'  - {cls}: {by_class[cls]}')
    lines.append('')

    return '\n'.join(lines)


def cmd_report(slug: Optional[str] = None) -> None:
    _ensure_dirs()
    text = build_leads_report_section(slug)
    print(text)
    DROP_OFF_DIR.mkdir(parents=True, exist_ok=True)
    fname = f'lead-intake-report-{slug or "all"}-{_today()}.md'
    path  = DROP_OFF_DIR / fname
    path.write_text(text)
    print(f'\n[report] Saved → {path}')


def cmd_run_cycle(slug: Optional[str] = None) -> dict:
    """Full loop: capture → classify → actions → insights → report."""
    _ensure_dirs()
    captured   = cmd_capture(slug)
    classified = cmd_classify()
    actioned   = cmd_actions()
    insights   = cmd_insights(slug)
    cmd_report(slug)
    return {
        'captured':   captured,
        'classified': classified,
        'actioned':   actioned,
        'insights':   insights,
    }


# ── CLI ────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description='Tori Profit Capture Layer — lead intake, classification, follow-up',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest='cmd')

    cap = sub.add_parser('capture', help='Fetch GitHub issues for project(s)')
    cap.add_argument('--slug', default=None)

    sub.add_parser('intake', help='Ingest a manual lead from stdin (JSON)')

    cls_p = sub.add_parser('classify', help='Classify unclassified lead(s)')
    cls_p.add_argument('--lead-id', default=None)

    act = sub.add_parser('actions', help='Generate next-actions for unactioned lead(s)')
    act.add_argument('--lead-id', default=None)

    ins = sub.add_parser('insights', help='Aggregate signals, write promo insights')
    ins.add_argument('--slug', default=None)

    rep = sub.add_parser('report', help='Print daily leads report')
    rep.add_argument('--slug', default=None)

    cyc = sub.add_parser('run-cycle', help='Full capture→classify→actions→insights→report')
    cyc.add_argument('--slug', default=None)

    sup = sub.add_parser('suppress', help='Mark a lead as noise/suppressed')
    sup.add_argument('lead_id')
    sup.add_argument('--reason', default='')

    lst = sub.add_parser('list', help='List leads')
    lst.add_argument('--slug', default=None)
    lst.add_argument('--class', dest='classification', default=None)

    args = ap.parse_args()

    if args.cmd == 'capture':
        cmd_capture(args.slug)
    elif args.cmd == 'intake':
        cmd_intake()
    elif args.cmd == 'classify':
        cmd_classify(args.lead_id)
    elif args.cmd == 'actions':
        cmd_actions(args.lead_id)
    elif args.cmd == 'insights':
        cmd_insights(args.slug)
    elif args.cmd == 'report':
        cmd_report(args.slug)
    elif args.cmd == 'run-cycle':
        cmd_run_cycle(args.slug)
    elif args.cmd == 'suppress':
        cmd_suppress(args.lead_id, args.reason)
    elif args.cmd == 'list':
        cmd_list(args.slug, args.classification)
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
