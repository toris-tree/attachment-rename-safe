#!/usr/bin/env python3
"""
Tori Promotion Engine — autonomous launch asset generation and submission management.

Commands:
  detect                     List projects not yet fully processed or refreshed
  generate <slug>            Build full launch pack (copy, UTM links, target queue)
  submit <slug>              Run AUTO_SAFE submissions (own infra only)
  queue [<slug>]             Show pending HUMAN_GATE items with ready-to-paste copy
  complete <item-id>         Mark a queue item as submitted (optionally --outcome=<note>)
  suppress <slug> <target>   Suppress a HUMAN_GATE target intentionally being skipped
  track [<slug>]             Fetch current GitHub stats and record them
  report [<slug>]            Generate next-action recommendation report
  run-cycle                  Detect changes, refresh packs, run AUTO_SAFE, and report

Safety contract:
  - AUTO_SAFE submissions: only own infrastructure (GitHub release description, UTM log, stats, owned-page verification)
  - AUTO_APPROVABLE actions: deterministic, reversible, non-external packet generation + validation only
  - Public posting, outreach, credentials, paid channels, app-store publishing, and reputation-risk actions stay HUMAN_GATE
  - No credentials written to output files
  - All state append-only to state/*.jsonl; output/* is gitignored
"""
import argparse, base64, datetime, hashlib, json, os, pathlib, re, sys, textwrap, uuid
import urllib.request, urllib.error
from typing import Optional

# ── Paths ──────────────────────────────────────────────────────────────────
ENGINE_DIR   = pathlib.Path(__file__).parent.resolve()
TARGETS_PATH = ENGINE_DIR / 'targets.json'
STATE_DIR    = ENGINE_DIR / 'state'
OUTPUT_DIR   = ENGINE_DIR / 'output'

SUBMISSIONS_LOG = STATE_DIR / 'submissions.jsonl'
QUEUE_LOG       = STATE_DIR / 'queue.jsonl'
STATS_LOG       = STATE_DIR / 'stats.jsonl'
TRACKING_PATH   = STATE_DIR / 'tracking.json'
SUPPRESSIONS_PATH = STATE_DIR / 'suppressions.json'
EXECUTIONS_LOG  = STATE_DIR / 'executions.jsonl'
DROP_OFF_DIR = pathlib.Path('/mnt/dropoff')

PROJECTS_URL = 'https://projects.cepcar.top/projects.json'
TOKEN_PATH   = pathlib.Path('/home/tori/.config/tori-github/public-extension-repo-create-token')
GITHUB_OWNER = 'toris-tree'
STALE_QUEUE_DAYS = 7
ACTION_CLASSES = ('AUTO_SAFE', 'AUTO_APPROVABLE', 'HUMAN_GATE', 'SUPPRESSED')
ENGINE_POLICY_VERSION = '2026-06-22-phase2.6'

UTM_SOURCE_MAP = {
    'hacker-news-show-hn':  'hackernews',
    'lobsters':             'lobsters',
    'devhunt':              'devhunt',
    'product-hunt':         'producthunt',
    'alternativeto':        'alternativeto',
    'saashub':              'saashub',
    'vscode-marketplace':   'vscode_marketplace',
    'open-vsx':             'open_vsx',
    'awesome-vscode':       'awesome_vscode',
    'awesome-chrome-extensions': 'awesome_chrome',
    'awesome-obsidian':     'awesome_obsidian',
    'obsidian-community-plugins': 'obsidian_plugins',
    'chrome-web-store':     'chrome_store',
    'tldr-dev':             'tldr',
    'bytes-dev':            'bytes',
    'programming-digest':   'progdigest',
}


# ── I/O helpers ────────────────────────────────────────────────────────────

def _ensure_dirs():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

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
    delta = _utc_now() - parsed
    return max(0, delta.days)

def _project_fingerprint(proj: dict) -> str:
    relevant = {
        'slug': proj.get('slug'),
        'name': proj.get('name'),
        'tagline': proj.get('tagline'),
        'status': proj.get('status'),
        'category': proj.get('category'),
        'tags': proj.get('tags') or [],
        'github': proj.get('github'),
        'project_page': proj.get('project_page'),
        'dedicated_site': proj.get('dedicated_site'),
        'download': proj.get('download') or {},
        'release_page': proj.get('release_page'),
        'version': proj.get('version'),
        'released': proj.get('released'),
    }
    raw = json.dumps(relevant, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]

def _normalize_tracking(data: dict) -> dict:
    if not isinstance(data, dict):
        return {'projects': {}}
    if 'projects' in data and isinstance(data['projects'], dict):
        data.setdefault('projects', {})
        return data
    return {'projects': data}

def _project_state(tracking: dict, slug: str) -> dict:
    projects = tracking.setdefault('projects', {})
    if slug not in projects or not isinstance(projects[slug], dict):
        projects[slug] = {}
    return projects[slug]

def _queue_key(slug: str, target_id: str, window_key: str) -> str:
    return f'{slug}:{target_id}:{window_key}'

def _target_window_key(proj: dict, target_entry: dict) -> str:
    frequency = target_entry.get('frequency') or 'once_per_project'
    if frequency == 'per_release':
        version = proj.get('version') or proj.get('released') or _project_fingerprint(proj)
        return f'per_release:{version}'
    if frequency == 'per_project':
        return 'per_project'
    return frequency

def _queue_item_is_stale(item: dict, stale_days: int = STALE_QUEUE_DAYS) -> bool:
    if item.get('status') != 'pending':
        return False
    ref = item.get('last_refreshed') or item.get('created')
    age = _age_days(ref)
    return age is not None and age >= stale_days

def _save_queue(items: list[dict]) -> None:
    QUEUE_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not items:
        if QUEUE_LOG.exists():
            QUEUE_LOG.unlink()
        return
    QUEUE_LOG.write_text('\n'.join(json.dumps(r) for r in items) + '\n')

def load_suppressions() -> dict:
    if SUPPRESSIONS_PATH.exists():
        try:
            data = json.loads(SUPPRESSIONS_PATH.read_text())
        except json.JSONDecodeError:
            data = {}
    else:
        data = {}
    items = data.get('items')
    if not isinstance(items, list):
        items = []
    return {'items': items}

def _save_suppressions(data: dict):
    SUPPRESSIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUPPRESSIONS_PATH.write_text(json.dumps({'items': data.get('items', [])}, indent=2) + '\n')

def _find_suppression(slug: str, target_id: str, window_key: str) -> Optional[dict]:
    now = _utc_now()
    for item in load_suppressions().get('items', []):
        if item.get('slug') != slug:
            continue
        if item.get('target_id') != target_id:
            continue
        if item.get('window_key') not in (None, '', window_key):
            continue
        until = _parse_iso(item.get('until'))
        if until and until < now:
            continue
        return item
    return None

def _classify_project_work(projects: Optional[list] = None) -> list[dict]:
    projects = projects if projects is not None else load_projects()
    tracking = load_tracking()
    out = []
    for proj in projects:
        slug = proj['slug']
        fingerprint = _project_fingerprint(proj)
        state = tracking.get('projects', {}).get(slug, {})
        prior = state.get('last_generated_fingerprint')
        prior_policy = state.get('last_policy_version')
        if prior == fingerprint and prior_policy == ENGINE_POLICY_VERSION:
            continue
        change_type = 'new' if not prior else 'changed'
        if prior == fingerprint and prior_policy != ENGINE_POLICY_VERSION:
            change_type = 'policy'
        out.append({
            'project': proj,
            'slug': slug,
            'fingerprint': fingerprint,
            'change_type': change_type,
            'previous_fingerprint': prior,
        })
    return out


# ── GitHub API ─────────────────────────────────────────────────────────────

def _github_api(method: str, path: str, body: Optional[dict] = None) -> tuple[dict, int]:
    if not TOKEN_PATH.exists():
        return {'error': 'no token'}, 0
    token = TOKEN_PATH.read_text().strip()
    url  = f'https://api.github.com{path}'
    data = json.dumps(body).encode() if body else None
    req  = urllib.request.Request(url, data=data, method=method, headers={
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json',
        'Content-Type': 'application/json',
        'User-Agent': 'tori-promo-engine',
    })
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r), r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return (json.loads(raw) if raw else {}), e.code


# ── Data loading ────────────────────────────────────────────────────────────

def load_projects() -> list:
    req = urllib.request.Request(PROJECTS_URL, headers={'User-Agent': 'tori-promo-engine'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get('projects', [])
    except Exception as e:
        print(f'[warn] Could not fetch {PROJECTS_URL}: {e}', file=sys.stderr)
        return []

def load_targets() -> list:
    return json.loads(TARGETS_PATH.read_text()).get('targets', [])

def load_submissions() -> list:
    return _read_jsonl(SUBMISSIONS_LOG)

def load_queue() -> list:
    return _read_jsonl(QUEUE_LOG)

def load_tracking() -> dict:
    if TRACKING_PATH.exists():
        try:
            return _normalize_tracking(json.loads(TRACKING_PATH.read_text()))
        except json.JSONDecodeError:
            return {'projects': {}}
    return {'projects': {}}

def _save_tracking(data: dict):
    TRACKING_PATH.parent.mkdir(parents=True, exist_ok=True)
    TRACKING_PATH.write_text(json.dumps(_normalize_tracking(data), indent=2) + '\n')

def _record_execution(record: dict):
    _append_jsonl(EXECUTIONS_LOG, record)

def _target_state(project_state: dict, target_id: str) -> dict:
    states = project_state.setdefault('target_states', {})
    if target_id not in states or not isinstance(states[target_id], dict):
        states[target_id] = {}
    return states[target_id]

def _artifact_dir(slug: str) -> pathlib.Path:
    path = OUTPUT_DIR / slug / 'actions'
    path.mkdir(parents=True, exist_ok=True)
    return path

def _artifact_path(slug: str, target_id: str) -> pathlib.Path:
    safe = re.sub(r'[^a-zA-Z0-9._-]+', '-', target_id).strip('-')
    return _artifact_dir(slug) / f'{safe}.json'


# ── Copy templates ─────────────────────────────────────────────────────────

def _category_label(category: str) -> str:
    return {
        'vs-code-extension': 'VS Code extension',
        'browser-extension': 'Chrome extension',
        'obsidian-plugin':   'Obsidian plugin',
        'discord-bot':       'Discord bot',
    }.get(category, 'tool')

def _category_audience(category: str) -> str:
    return {
        'vs-code-extension': 'developers who use VS Code',
        'browser-extension': 'developers who use GitHub',
        'obsidian-plugin':   'Obsidian users',
        'discord-bot':       'Discord communities',
    }.get(category, 'developers')

def _download_cta(proj: dict) -> str:
    dl = proj.get('download') or {}
    if dl.get('url'):
        ext = pathlib.Path(dl['url']).suffix
        return f"Download the {ext} from GitHub"
    if proj.get('dedicated_site'):
        return f"Visit {proj['dedicated_site']}"
    return f"See {proj.get('project_page', proj.get('github', ''))}"

def _primary_url(proj: dict) -> str:
    return (proj.get('project_page')
            or proj.get('github')
            or proj.get('dedicated_site', ''))

def _short_pitch(proj: dict) -> str:
    name     = proj['name']
    tagline  = proj['tagline'].rstrip('.')
    dl       = proj.get('download', {}) or {}
    dl_url   = dl.get('url', '')
    ext      = pathlib.Path(dl_url).suffix if dl_url else ''
    ext_note = f' Install via {ext}.' if ext else ''
    return f"{name} — {tagline}.{ext_note} Free and open-source. {_primary_url(proj)}"[:280]

def _hn_title(proj: dict) -> str:
    cat = _category_label(proj['category'])
    return f"Show HN: {proj['name']} – {cat} to {proj['tagline'].split(' – ')[0].lower().rstrip('.')}"

def _hn_body(proj: dict) -> str:
    name     = proj['name']
    tagline  = proj['tagline']
    cat      = _category_label(proj['category'])
    version  = proj.get('version', 'beta')
    page_url = _primary_url(proj)
    gh_url   = proj.get('github', page_url)
    tags     = proj.get('tags', [])

    tech_detail = {
        'vs-code-extension': (
            "The extension uses VS Code's webview API with a data: URL so no local server "
            "is needed. The sandbox attribute on the iframe is set to empty string, which "
            "blocks all script execution — HTML renders with CSS but nothing executes. "
            "SVG files are shown via <img src=\"data:image/svg+xml;base64,...\"> so embedded "
            "scripts are also inert. All file I/O is read-only; no network calls are made."
        ),
        'browser-extension': (
            "The extension is pure MV3 with a single content script — no background service worker, "
            "no permissions beyond the GitHub URLs it runs on, no network calls, no storage of "
            "any kind except a single localStorage key for the toggle state. "
            "Classification uses relay node IDs from the DOM, with a fallback to octicon+text "
            "pattern matching and fail-safe unknown→visible handling."
        ),
        'obsidian-plugin': (
            "The plugin resolves file paths from wikilinks and Markdown image/link syntax, "
            "previews the proposed rename before applying, writes changes only to files it "
            "can resolve, and records every rename in a local undo log stored in plugin data. "
            "It never touches files not referenced in the current note."
        ),
        'discord-bot': (
            "The bot uses versioned slash command custom IDs so changes don't break "
            "existing menus, includes self-healing for common failure modes, and "
            "exposes diagnostic commands for operators. "
            "Raid data is backed up before migrations."
        ),
    }.get(proj['category'], "The implementation is straightforward and dependency-free.")

    motivation = {
        'vs-code-extension': (
            "The common alternative (Live Server) starts a dev server and serves from root, "
            "which means you sometimes get a different result than opening the file directly. "
            "I wanted something that works before a project's toolchain is set up — "
            "open any file and see exactly what it contains, sandboxed."
        ),
        'browser-extension': (
            "GitHub issue timelines accumulate a lot of noise: label changes, assignment changes, "
            "project status moves, bot comments. Finding the actual conversation gets harder "
            "as issues age. This extension strips the noise while keeping every human comment "
            "and review, with a one-click toggle to show everything."
        ),
        'obsidian-plugin': (
            "Attachment filenames in Obsidian can get messy over time — screenshots, exports, "
            "and dropped files land with auto-generated names. Renaming them by hand means "
            "updating every link that references them. This plugin finds all referenced "
            "attachments, proposes new names, shows you the diff, and applies it only "
            "if you confirm."
        ),
        'discord-bot': (
            "Lost Ark raid scheduling in plain Discord channels gets unwieldy — "
            "tracking who signed up for which role, sending reminders, handling waitlists. "
            "This bot formalizes the process with slash commands so raid leads "
            "spend less time on logistics."
        ),
    }.get(proj['category'], "This solves a specific workflow friction I kept hitting.")

    lines = [
        f"I built {name} to solve a specific problem: {motivation}",
        "",
        f"What it does: {tagline}",
        "",
        f"Technical notes: {tech_detail}",
        "",
        f"It's a small, focused {cat} ({version}). No dependencies, no telemetry, no accounts.",
        "",
        f"Landing page: {page_url}",
        f"Code + release: {gh_url}",
    ]
    return '\n'.join(lines)

def _product_hunt_tagline(proj: dict) -> str:
    name    = proj['name']
    tagline = proj['tagline'].rstrip('.')
    return f"{name} — {tagline}"[:60]

def _product_hunt_description(proj: dict) -> str:
    cat      = _category_label(proj['category'])
    name     = proj['name']
    tagline  = proj['tagline'].rstrip('.')
    page_url = _primary_url(proj)
    dl       = proj.get('download', {}) or {}
    dl_label = dl.get('label', 'free download')
    lines = [
        f"{name} is a free, open-source {cat}.",
        "",
        tagline + ".",
        "",
        f"Free beta — {dl_label.lower()} from the GitHub releases page.",
        f"No account, no telemetry, no backend.",
        "",
        f"Landing page: {page_url}",
    ]
    return '\n'.join(lines)

def _directory_listing(proj: dict) -> dict:
    return {
        'tagline':           proj['tagline'][:100],
        'description_short': proj['tagline'],
        'description_long':  (
            f"{proj['name']} is a free, open-source {_category_label(proj['category'])}. "
            f"{proj['tagline']} "
            f"No account required, no telemetry, no backend services."
        ),
        'keywords': proj.get('tags', []),
        'homepage': _primary_url(proj),
        'download': (proj.get('download', {}) or {}).get('url', ''),
        'license':  'MIT',
        'price':    'Free',
    }

def _awesome_list_line(proj: dict, target: dict) -> str:
    return f"- [{proj['name']}]({proj.get('github', _primary_url(proj))}) - {proj['tagline'].rstrip('.')}"

def _awesome_list_pr_body(proj: dict) -> str:
    return textwrap.dedent(f"""\
        Adds {proj['name']} to the list.

        **What it does:** {proj['tagline']}

        **Why it fits:**
        - Free and open-source
        - Active beta release with automated tests
        - MIT licensed

        **Links:**
        - GitHub: {proj.get('github', '')}
        - Landing page: {_primary_url(proj)}
    """)

def _release_description(proj: dict, pack: dict) -> str:
    name     = proj['name']
    version  = proj.get('version', 'beta')
    tagline  = proj['tagline']
    page_url = _primary_url(proj)
    dl       = proj.get('download', {}) or {}
    dl_url   = dl.get('url', '')
    dl_label = dl.get('label', 'Download')

    lines = [
        f"## {name} {version}",
        "",
        f"> {tagline}",
        "",
        "### Install",
    ]
    if dl_url:
        lines.append(f"**[{dl_label}]({dl_url})**")
        if proj['category'] == 'vs-code-extension':
            lines += [
                "",
                "Manual install:",
                "1. Download the `.vsix` file above",
                "2. In VS Code: Extensions → `⋯` menu → **Install from VSIX…**",
            ]
        elif proj['category'] == 'browser-extension':
            lines += [
                "",
                "Manual install (Chrome):",
                "1. Download and unzip the `.zip` file",
                "2. Open `chrome://extensions`, enable **Developer mode**",
                "3. Click **Load unpacked** and select the unzipped folder",
            ]
        elif proj['category'] == 'obsidian-plugin':
            lines += [
                "",
                "Manual install (Obsidian):",
                "1. Download and unzip into `.obsidian/plugins/<plugin-name>/`",
                "2. Reload Obsidian and enable the plugin in Settings → Community plugins",
            ]

    lines += [
        "",
        "### What's in this release",
        f"- Initial public beta of {name}",
        "- Automated test suite passes",
        "",
        f"**Landing page:** {page_url}",
    ]
    return '\n'.join(lines)

def _newsletter_tip(proj: dict) -> str:
    name    = proj['name']
    tagline = proj['tagline'].rstrip('.')
    url     = _primary_url(proj)
    return f"{name}: {tagline}. Free, open-source beta. {url}"

def _seo_suggestions(proj: dict) -> list:
    slug = proj['slug']
    name = proj['name']
    cat  = proj['category']
    suggestions = []
    if cat == 'vs-code-extension':
        suggestions = [
            {
                'page':    f'{slug}/preview-html-without-server',
                'keyword': 'preview html file vscode without server',
                'title':   f'{name} – Preview HTML without a dev server',
                'rationale': 'High-intent search; matches the core use case.',
            },
            {
                'page':    f'{slug}/sandboxed-webview-vscode',
                'keyword': 'vscode sandboxed webview extension',
                'title':   f'{name} – Sandboxed file preview webview for VS Code',
                'rationale': 'Targets developers searching for security-conscious preview tools.',
            },
        ]
    elif cat == 'browser-extension':
        suggestions = [
            {
                'page':    f'{slug}/hide-github-noise',
                'keyword': 'hide github label assignment noise timeline',
                'title':   f'{name} – Clean up GitHub issue timelines',
                'rationale': 'Matches the exact user pain point.',
            },
        ]
    elif cat == 'obsidian-plugin':
        suggestions = [
            {
                'page':    f'{slug}/rename-attachments-obsidian',
                'keyword': 'rename attachments obsidian plugin',
                'title':   f'{name} – Bulk rename attachments in Obsidian',
                'rationale': 'Direct-match for users searching the Obsidian community.',
            },
        ]
    return suggestions


# ── UTM link builder ────────────────────────────────────────────────────────

def _build_utm_links(proj: dict, targets: list) -> dict:
    base_url = _primary_url(proj)
    links = {}
    for t in targets:
        tid = t['id']
        src = UTM_SOURCE_MAP.get(tid, tid.replace('-', '_'))
        if 'utm_source' in base_url:
            continue
        sep = '&' if '?' in base_url else '?'
        links[tid] = (
            f"{base_url}{sep}utm_source={src}"
            f"&utm_medium={t['category']}"
            f"&utm_campaign=launch_{proj['slug']}"
        )
    return links


# ── Target copy generator ──────────────────────────────────────────────────

def _generate_target_copy(proj: dict, target: dict, pack: dict) -> Optional[dict]:
    tid  = target['id']
    tmpl = target.get('copy_template')

    if tmpl == 'show_hn':
        return {
            'title': _hn_title(proj),
            'url':   pack['utm_links'].get(tid, _primary_url(proj)),
            'body':  _hn_body(proj),
        }
    if tmpl == 'product_hunt':
        return {
            'tagline':     _product_hunt_tagline(proj),
            'description': _product_hunt_description(proj),
            'url':         pack['utm_links'].get(tid, _primary_url(proj)),
        }
    if tmpl == 'directory_listing':
        dl = _directory_listing(proj)
        dl['url'] = pack['utm_links'].get(tid, _primary_url(proj))
        return dl
    if tmpl == 'awesome_list_pr':
        return {
            'line_to_add': _awesome_list_line(proj, target),
            'pr_title':    f"Add {proj['name']}",
            'pr_body':     _awesome_list_pr_body(proj),
            'target_repo': target.get('url', ''),
        }
    if tmpl == 'obsidian_release_pr':
        return {
            'pr_title':  f"Add {proj['name']} plugin",
            'pr_body':   _awesome_list_pr_body(proj),
            'target_repo': target.get('url', ''),
            'note':      'Add entry to community-plugins.json following existing format.',
        }
    if tmpl == 'marketplace_listing':
        return {
            'tagline':     proj['tagline'][:100],
            'description': _product_hunt_description(proj),
            'categories':  proj.get('tags', []),
        }
    if tmpl == 'newsletter_tip':
        return {
            'text': _newsletter_tip(proj),
            'url':  pack['utm_links'].get(tid, _primary_url(proj)),
        }
    if tmpl == 'release_description':
        return {'body': _release_description(proj, pack)}
    if tmpl == 'community_post':
        return {
            'title': f"{proj['name']} – {proj['tagline'][:80]}",
            'url':   pack['utm_links'].get(tid, _primary_url(proj)),
            'body':  _hn_body(proj),
        }
    return None


# ── Applicable target filter ────────────────────────────────────────────────

def _applicable_targets(proj: dict, all_targets: list) -> list:
    cat = proj['category']
    return [
        t for t in all_targets
        if 'all' in t.get('applicable_categories', [])
        or cat in t.get('applicable_categories', [])
    ]


def _classify_target_action(proj: dict, target: dict) -> tuple[str, str]:
    if target.get('lane') == 'AUTO_SAFE':
        return 'AUTO_SAFE', 'owned_reversible'

    category = target.get('category')
    submission_method = target.get('submission_method')
    risk = target.get('risk')

    # Low-risk public forms are still external, but the safe/autonomous portion
    # is deterministic packet preparation and validation. The loop completes
    # that work and retires it unless validation fails.
    if category in ('directory', 'newsletter') and risk == 'low':
        return 'AUTO_APPROVABLE', 'deterministic_packet_only'

    if category == 'community':
        return 'HUMAN_GATE', 'public_reputation_risk'
    if category == 'awesome-list':
        return 'HUMAN_GATE', 'external_pr_public_posting'
    if category == 'app-store':
        return 'HUMAN_GATE', 'credentials_or_paid_or_review_gate'
    if submission_method in ('github_pr', 'cli_vsce', 'cli_ovsx', 'web_form'):
        return 'HUMAN_GATE', 'external_submission'
    return 'HUMAN_GATE', 'manual_review_required'


def _validate_auto_approvable_packet(target_entry: dict, packet: dict) -> list[str]:
    issues: list[str] = []
    copy = packet.get('copy') or {}
    tmpl = target_entry.get('copy_template')

    if tmpl == 'directory_listing':
        required = ['tagline', 'description_short', 'description_long', 'homepage', 'url']
        for key in required:
            if not copy.get(key):
                issues.append(f'missing:{key}')
        if not str(copy.get('homepage', '')).startswith('http'):
            issues.append('invalid:homepage')
        if len(str(copy.get('description_long', ''))) < 40:
            issues.append('too_short:description_long')
    elif tmpl == 'newsletter_tip':
        if not copy.get('text'):
            issues.append('missing:text')
        if len(str(copy.get('text', ''))) > 300:
            issues.append('too_long:text')
        if not str(copy.get('url', '')).startswith('http'):
            issues.append('invalid:url')
    else:
        issues.append(f'unsupported_template:{tmpl}')

    if target_entry.get('action_class') not in ACTION_CLASSES:
        issues.append('invalid:action_class')
    return issues


def _upsert_queue_item(item: dict) -> dict:
    queue = load_queue()
    for existing in queue:
        if existing.get('queue_key') == item.get('queue_key'):
            existing.update(item)
            _save_queue(queue)
            return existing
    queue.append(item)
    _save_queue(queue)
    return item


def _resolve_queue_item(queue_key: str, resolution: str) -> None:
    queue = load_queue()
    changed = False
    for item in queue:
        if item.get('queue_key') == queue_key and item.get('status') in ('repair', 'pending', 'suppressed'):
            item['status'] = 'resolved'
            item['outcome'] = resolution
            item['submitted'] = _now()
            changed = True
    if changed:
        _save_queue(queue)


def _ensure_repair_item(slug: str, target_entry: dict, project_fingerprint: str, reason: str, evidence_path: str = '') -> dict:
    now = _now()
    window_key = target_entry.get('window_key') or target_entry.get('frequency') or 'once_per_project'
    queue_key = _queue_key(slug, target_entry['target_id'], window_key)
    return _upsert_queue_item({
        'id': str(uuid.uuid4())[:8],
        'slug': slug,
        'target_id': target_entry['target_id'],
        'target_name': target_entry['target_name'],
        'status': 'repair',
        'action_class': target_entry.get('action_class'),
        'created': now,
        'last_refreshed': now,
        'submitted': None,
        'outcome': reason,
        'queue_key': queue_key,
        'window_key': window_key,
        'project_fingerprint': project_fingerprint,
        'frequency': target_entry.get('frequency'),
        'risk': target_entry.get('risk'),
        'evidence_path': evidence_path,
    })


def _build_auto_approvable_packet(proj: dict, target_entry: dict) -> dict:
    return {
        'slug': proj['slug'],
        'project_name': proj['name'],
        'target_id': target_entry['target_id'],
        'target_name': target_entry['target_name'],
        'action_class': target_entry.get('action_class'),
        'classification_reason': target_entry.get('classification_reason'),
        'generated_at': _now(),
        'copy': target_entry.get('copy') or {},
        'notes': target_entry.get('notes', ''),
        'submit_url': target_entry.get('url', ''),
        'project_url': _primary_url(proj),
        'github': proj.get('github', ''),
    }


def _execute_auto_approvable_target(proj: dict, target_entry: dict, project_state: dict, project_fingerprint: str) -> dict:
    state = _target_state(project_state, target_entry['target_id'])
    completion_key = f"{project_fingerprint}:{target_entry['target_id']}"
    window_key = target_entry.get('window_key') or _target_window_key(proj, target_entry)
    if state.get('completion_key') == completion_key and state.get('status') == 'auto_completed':
        return {'status': 'skipped', 'target_id': target_entry['target_id']}

    packet = _build_auto_approvable_packet(proj, target_entry)
    evidence_path = _artifact_path(proj['slug'], target_entry['target_id'])
    issues = _validate_auto_approvable_packet(target_entry, packet)
    if issues:
        if evidence_path.exists():
            evidence_path.unlink()
        state.update({
            'action_class': target_entry['action_class'],
            'status': 'failed_verification',
            'completion_key': completion_key,
            'last_attempt_at': _now(),
            'verification_issues': issues,
            'evidence_path': str(evidence_path),
        })
        _ensure_repair_item(proj['slug'], target_entry, project_fingerprint, ';'.join(issues), str(evidence_path))
        _record_execution({
            'id': str(uuid.uuid4())[:8],
            'slug': proj['slug'],
            'target_id': target_entry['target_id'],
            'action_class': target_entry['action_class'],
            'event': 'verification_failed',
            'at': _now(),
            'project_fingerprint': project_fingerprint,
            'issues': issues,
            'evidence_path': str(evidence_path),
        })
        return {'status': 'failed_verification', 'target_id': target_entry['target_id'], 'issues': issues}

    evidence_path.write_text(json.dumps(packet, indent=2) + '\n')
    state.update({
        'action_class': target_entry['action_class'],
        'status': 'auto_completed',
        'completion_key': completion_key,
        'last_attempt_at': _now(),
        'verified_at': _now(),
        'verification_issues': [],
        'evidence_path': str(evidence_path),
    })
    _resolve_queue_item(_queue_key(proj['slug'], target_entry['target_id'], window_key), 'auto_completed')
    _append_jsonl(SUBMISSIONS_LOG, {
        'id': str(uuid.uuid4())[:8],
        'slug': proj['slug'],
        'target_id': target_entry['target_id'],
        'lane': target_entry['action_class'],
        'action': 'auto_packet_prepared',
        'at': _now(),
        'project_fingerprint': project_fingerprint,
        'evidence_path': str(evidence_path),
    })
    _record_execution({
        'id': str(uuid.uuid4())[:8],
        'slug': proj['slug'],
        'target_id': target_entry['target_id'],
        'action_class': target_entry['action_class'],
        'event': 'auto_completed',
        'at': _now(),
        'project_fingerprint': project_fingerprint,
        'evidence_path': str(evidence_path),
    })
    return {'status': 'auto_completed', 'target_id': target_entry['target_id'], 'evidence_path': str(evidence_path)}


def _verify_projects_hub(proj: dict) -> tuple[bool, list[str]]:
    issues = []
    try:
        projects = load_projects()
    except Exception:
        projects = []
    if not any(row.get('slug') == proj['slug'] for row in projects):
        issues.append('missing_slug_in_projects_json')
    if not _primary_url(proj):
        issues.append('missing_primary_url')
    return (not issues), issues


def _verify_feed_xml(proj: dict) -> tuple[bool, list[str]]:
    issues = []
    try:
        with urllib.request.urlopen(urllib.request.Request('https://projects.cepcar.top/feed.xml', headers={'User-Agent': 'tori-promo-engine'}), timeout=10) as r:
            body = r.read().decode('utf-8', errors='replace')
    except Exception as exc:
        return False, [f'feed_fetch_failed:{type(exc).__name__}']
    if proj['slug'] not in body and proj['name'] not in body:
        issues.append('project_not_in_feed')
    return (not issues), issues


# ── Commands ────────────────────────────────────────────────────────────────

def cmd_detect() -> list:
    project_work = _classify_project_work()
    if not project_work:
        print("All projects are current. Nothing new or changed to detect.")
    else:
        print(f"Detected {len(project_work)} project(s) needing work:")
        for item in project_work:
            p = item['project']
            print(f"  • {item['slug']}  ({item['change_type']}, {p['category']}, {p.get('status','?')})")
    return [item['project'] for item in project_work]


def _refresh_queue_items(slug: str, proj: dict, pack: dict, announce: bool = True) -> dict:
    queue_items = load_queue()
    now = _now()
    summary = {
        'new_pending': [],
        'refreshed_pending': [],
        'new_suppressed': [],
        'refreshed_suppressed': [],
        'unchanged': [],
    }

    for t_entry in pack['targets']:
        action_class = t_entry.get('action_class', t_entry.get('lane', 'HUMAN_GATE'))
        window_key = t_entry.get('window_key') or _target_window_key(proj, t_entry)
        suppression = _find_suppression(slug, t_entry['target_id'], window_key)
        qkey = _queue_key(slug, t_entry['target_id'], window_key)
        existing = next((q for q in queue_items if q.get('queue_key') == qkey), None)

        # Backfill legacy queue items that predate queue_key support.
        if existing is None and t_entry.get('frequency') != 'per_release':
            existing = next(
                (
                    q for q in queue_items
                    if q.get('slug') == slug
                    and q.get('target_id') == t_entry['target_id']
                    and q.get('queue_key') in (None, '')
                ),
                None,
            )

        if action_class == 'SUPPRESSED':
            desired_status = 'suppressed'
        elif action_class == 'HUMAN_GATE':
            desired_status = 'suppressed' if suppression else 'pending'
        elif action_class == 'AUTO_APPROVABLE':
            desired_status = 'resolved'
        else:
            desired_status = 'resolved'

        if existing:
            changed = False
            before_status = existing.get('status')
            for key, value in {
                'queue_key': qkey,
                'window_key': window_key,
                'project_fingerprint': pack['project_fingerprint'],
                'frequency': t_entry.get('frequency'),
                'risk': t_entry.get('risk'),
                'target_name': t_entry['target_name'],
                'action_class': action_class,
                'last_refreshed': now,
            }.items():
                if existing.get(key) != value:
                    existing[key] = value
                    changed = True
            if before_status in ('pending', 'suppressed', 'repair', 'resolved') and before_status != desired_status:
                existing['status'] = desired_status
                changed = True
            if suppression:
                if existing.get('suppressed_reason') != suppression.get('reason'):
                    existing['suppressed_reason'] = suppression.get('reason', '')
                    changed = True
                if existing.get('suppressed_until') != suppression.get('until'):
                    existing['suppressed_until'] = suppression.get('until')
                    changed = True
            elif existing.get('status') != 'submitted':
                if existing.pop('suppressed_reason', None) is not None:
                    changed = True
                if existing.pop('suppressed_until', None) is not None:
                    changed = True

            if changed:
                if existing.get('status') == 'suppressed':
                    summary['refreshed_suppressed'].append(existing['target_id'])
                elif existing.get('status') == 'pending':
                    summary['refreshed_pending'].append(existing['target_id'])
                else:
                    summary['unchanged'].append(existing['target_id'])
            else:
                summary['unchanged'].append(existing['target_id'])
            continue

        if action_class not in ('HUMAN_GATE', 'SUPPRESSED'):
            continue

        item = {
            'id': str(uuid.uuid4())[:8],
            'slug': slug,
            'target_id': t_entry['target_id'],
            'target_name': t_entry['target_name'],
            'status': desired_status,
            'action_class': action_class,
            'created': now,
            'last_refreshed': now,
            'submitted': None,
            'outcome': None,
            'queue_key': qkey,
            'window_key': window_key,
            'project_fingerprint': pack['project_fingerprint'],
            'frequency': t_entry.get('frequency'),
            'risk': t_entry.get('risk'),
        }
        if suppression:
            item['suppressed_reason'] = suppression.get('reason', '')
            item['suppressed_until'] = suppression.get('until')
            summary['new_suppressed'].append(item['target_id'])
        else:
            summary['new_pending'].append(item['target_id'])
        queue_items.append(item)

    _save_queue(queue_items)
    if announce:
        print(
            "[generate] Queue refresh:"
            f" {len(summary['new_pending'])} new pending,"
            f" {len(summary['refreshed_pending'])} refreshed pending,"
            f" {len(summary['new_suppressed']) + len(summary['refreshed_suppressed'])} suppressed"
        )
    return summary


def _generate_project(slug: str, announce: bool = True) -> dict:
    _ensure_dirs()
    projects = load_projects()
    proj = next((p for p in projects if p['slug'] == slug), None)
    if not proj:
        print(f"[error] Project '{slug}' not found in {PROJECTS_URL}", file=sys.stderr)
        sys.exit(1)
    project_fingerprint = _project_fingerprint(proj)

    all_targets  = load_targets()
    app_targets  = _applicable_targets(proj, all_targets)

    # 1. UTM links (needed before copy generation)
    utm_links = _build_utm_links(proj, app_targets)

    # 2. Build pitches
    pitches = {
        'short':      _short_pitch(proj),
        'hn_title':   _hn_title(proj),
        'hn_body':    _hn_body(proj),
        'github_cta': (
            f"**[{proj['name']}]({_primary_url(proj)})** — {proj['tagline']}"
        ),
        'changelog':  f"### {proj.get('version','beta')} — {_today()}\n- Initial public beta release.",
    }

    # 3. Social variants
    social = {
        'twitter':  _short_pitch(proj),
        'mastodon': _short_pitch(proj),
        'linkedin': (
            f"Just shipped a free open-source {_category_label(proj['category'])}: "
            f"{proj['name']}.\n\n"
            f"{proj['tagline']}\n\n"
            f"Free beta — {_primary_url(proj)}"
        ),
    }

    # 4. Directory text
    directory = _directory_listing(proj)

    # 5. SEO suggestions
    seo = _seo_suggestions(proj)

    pack = {
        'slug':       slug,
        'generated':  _now(),
        'project_fingerprint': project_fingerprint,
        'pitches':    pitches,
        'social':     social,
        'directory':  directory,
        'seo':        seo,
        'utm_links':  utm_links,
        'targets':    [],
    }

    # 6. Per-target copy
    for t in app_targets:
        action_class, classification_reason = _classify_target_action(proj, t)
        window_key = _target_window_key(proj, t)
        copy = _generate_target_copy(proj, t, pack)
        pack['targets'].append({
            'target_id':   t['id'],
            'target_name': t['name'],
            'lane':        t['lane'],
            'action_class': action_class,
            'classification_reason': classification_reason,
            'risk':        t.get('risk', 'low'),
            'category':    t['category'],
            'frequency':   t.get('frequency'),
            'window_key':  window_key,
            'copy_template': t.get('copy_template'),
            'submission_method': t.get('submission_method'),
            'url':         t.get('url', ''),
            'notes':       t.get('notes', ''),
            'copy':        copy,
        })
        _record_execution({
            'id': str(uuid.uuid4())[:8],
            'slug': slug,
            'target_id': t['id'],
            'event': 'classified',
            'at': _now(),
            'action_class': action_class,
            'classification_reason': classification_reason,
            'project_fingerprint': project_fingerprint,
        })

    # 7. Save launch pack
    out_dir = OUTPUT_DIR / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    pack_path = out_dir / 'launch_pack.json'
    pack_path.write_text(json.dumps(pack, indent=2))
    if announce:
        print(f"[generate] Saved launch pack → {pack_path}")

    queue_summary = _refresh_queue_items(slug, proj, pack, announce=announce)

    _append_jsonl(SUBMISSIONS_LOG, {
        'id':      str(uuid.uuid4())[:8],
        'slug':    slug,
        'action':  'generate',
        'at':      _now(),
        'project_fingerprint': project_fingerprint,
        'targets': len(app_targets),
    })

    tracking = load_tracking()
    state = _project_state(tracking, slug)
    state.update({
        'project_fingerprint': project_fingerprint,
        'last_generated_fingerprint': project_fingerprint,
        'last_policy_version': ENGINE_POLICY_VERSION,
        'last_generated_at': _now(),
        'last_generated_target_count': len(app_targets),
    })
    _save_tracking(tracking)

    return {'pack': pack, 'queue_summary': queue_summary, 'project': proj}


def cmd_generate(slug: str) -> dict:
    return _generate_project(slug, announce=True)['pack']


def _submit_project(slug: str, announce: bool = True) -> dict:
    _ensure_dirs()
    pack_path = OUTPUT_DIR / slug / 'launch_pack.json'
    if not pack_path.exists():
        print(f"[error] No launch pack found for '{slug}'. Run: generate {slug}", file=sys.stderr)
        sys.exit(1)

    pack     = json.loads(pack_path.read_text())
    projects = load_projects()
    proj     = next((p for p in projects if p['slug'] == slug), None)
    if not proj:
        print(f"[error] Project '{slug}' not found.", file=sys.stderr)
        sys.exit(1)
    project_fingerprint = pack.get('project_fingerprint') or _project_fingerprint(proj)
    tracking = load_tracking()
    state = _project_state(tracking, slug)
    target_entries = {t['target_id']: t for t in pack.get('targets', [])}
    done = []
    failed = []

    # --- AUTO_SAFE 1: save UTM links ---
    if state.get('utm_links_fingerprint') != project_fingerprint:
        state['utm_links'] = pack['utm_links']
        state['utm_links_recorded_at'] = _now()
        state['utm_links_fingerprint'] = project_fingerprint
        _append_jsonl(SUBMISSIONS_LOG, {
            'id': str(uuid.uuid4())[:8], 'slug': slug,
            'target_id': 'utm-generation', 'lane': 'AUTO_SAFE',
            'action': 'utm_links_recorded', 'at': _now(), 'project_fingerprint': project_fingerprint,
        })
        _record_execution({
            'id': str(uuid.uuid4())[:8], 'slug': slug, 'target_id': 'utm-generation',
            'action_class': 'AUTO_SAFE', 'event': 'auto_completed', 'at': _now(),
            'project_fingerprint': project_fingerprint,
        })
        if announce:
            print(f"[submit] UTM links recorded ({len(pack['utm_links'])} links)")
        done.append('utm-generation')
    elif announce:
        print(f"[submit] UTM links already current, skipping")

    # --- AUTO_SAFE 2: GitHub stats baseline ---
    if state.get('github_stats_fingerprint') != project_fingerprint and proj.get('github'):
        stats = _fetch_github_stats(proj)
        if stats:
            _append_jsonl(STATS_LOG, stats)
            _append_jsonl(SUBMISSIONS_LOG, {
                'id': str(uuid.uuid4())[:8], 'slug': slug,
                'target_id': 'github-stats-baseline', 'lane': 'AUTO_SAFE',
                'action': 'stats_recorded', 'at': _now(), 'stars': stats.get('stars', 0),
                'project_fingerprint': project_fingerprint,
            })
            _record_execution({
                'id': str(uuid.uuid4())[:8], 'slug': slug, 'target_id': 'github-stats-baseline',
                'action_class': 'AUTO_SAFE', 'event': 'auto_completed', 'at': _now(),
                'project_fingerprint': project_fingerprint,
            })
            state['github_stats_fingerprint'] = project_fingerprint
            state['last_stats_fetched_at'] = stats.get('fetched')
            if announce:
                print(f"[submit] GitHub stats recorded: {stats.get('stars',0)} stars, "
                      f"{stats.get('forks',0)} forks, {stats.get('open_issues',0)} open issues")
            done.append('github-stats-baseline')
        else:
            failed.append({'target_id': 'github-stats-baseline', 'reason': 'stats_fetch_failed'})
    elif announce and proj.get('github'):
        print(f"[submit] GitHub stats already current, skipping")

    # --- AUTO_SAFE 3: enhance GitHub release description ---
    if state.get('release_enhance_fingerprint') != project_fingerprint and proj.get('github'):
        release_entry = next(
            (t for t in pack['targets'] if t['target_id'] == 'github-release-enhance'), None
        )
        if release_entry and release_entry.get('copy', {}).get('body'):
            result = _update_release_description(proj, release_entry['copy']['body'])
            if result:
                _append_jsonl(SUBMISSIONS_LOG, {
                    'id': str(uuid.uuid4())[:8], 'slug': slug,
                    'target_id': 'github-release-enhance', 'lane': 'AUTO_SAFE',
                    'action': 'release_description_updated', 'at': _now(),
                    'project_fingerprint': project_fingerprint,
                })
                _record_execution({
                    'id': str(uuid.uuid4())[:8], 'slug': slug, 'target_id': 'github-release-enhance',
                    'action_class': 'AUTO_SAFE', 'event': 'auto_completed', 'at': _now(),
                    'project_fingerprint': project_fingerprint,
                })
                state['release_enhance_fingerprint'] = project_fingerprint
                state['release_enhanced_at'] = _now()
                if announce:
                    print(f"[submit] GitHub release description updated")
                done.append('github-release-enhance')
            else:
                _record_execution({
                    'id': str(uuid.uuid4())[:8], 'slug': slug, 'target_id': 'github-release-enhance',
                    'action_class': 'AUTO_SAFE', 'event': 'skipped', 'at': _now(),
                    'project_fingerprint': project_fingerprint, 'reason': 'release_update_skipped',
                })
                if announce:
                    print(f"[submit] GitHub release description update skipped (no release or no permission)")
    elif announce and state.get('release_enhance_fingerprint') == project_fingerprint:
        print(f"[submit] Release description already current, skipping")

    # --- AUTO_SAFE 4: verify projects hub presence ---
    if state.get('projects_hub_fingerprint') != project_fingerprint:
        ok, issues = _verify_projects_hub(proj)
        if ok:
            _append_jsonl(SUBMISSIONS_LOG, {
                'id': str(uuid.uuid4())[:8], 'slug': slug,
                'target_id': 'projects-hub', 'lane': 'AUTO_SAFE',
                'action': 'projects_hub_verified', 'at': _now(),
                'project_fingerprint': project_fingerprint,
            })
            _record_execution({
                'id': str(uuid.uuid4())[:8], 'slug': slug, 'target_id': 'projects-hub',
                'action_class': 'AUTO_SAFE', 'event': 'verified', 'at': _now(),
                'project_fingerprint': project_fingerprint,
            })
            state['projects_hub_fingerprint'] = project_fingerprint
            state['projects_hub_verified_at'] = _now()
            done.append('projects-hub')
        else:
            failed.append({'target_id': 'projects-hub', 'reason': ';'.join(issues)})

    # --- AUTO_SAFE 5: verify feed entry ---
    if state.get('feed_xml_fingerprint') != project_fingerprint:
        ok, issues = _verify_feed_xml(proj)
        if ok:
            _append_jsonl(SUBMISSIONS_LOG, {
                'id': str(uuid.uuid4())[:8], 'slug': slug,
                'target_id': 'feed-xml', 'lane': 'AUTO_SAFE',
                'action': 'feed_xml_verified', 'at': _now(),
                'project_fingerprint': project_fingerprint,
            })
            _record_execution({
                'id': str(uuid.uuid4())[:8], 'slug': slug, 'target_id': 'feed-xml',
                'action_class': 'AUTO_SAFE', 'event': 'verified', 'at': _now(),
                'project_fingerprint': project_fingerprint,
            })
            state['feed_xml_fingerprint'] = project_fingerprint
            state['feed_xml_verified_at'] = _now()
            done.append('feed-xml')
        else:
            failed.append({'target_id': 'feed-xml', 'reason': ';'.join(issues)})

    state['last_submit_fingerprint'] = project_fingerprint
    state['last_submit_at'] = _now()
    _save_tracking(tracking)

    if announce:
        print(f"\n[submit] AUTO_SAFE complete: {len(done)} action(s) taken")
        print(f"         Run 'queue {slug}' to see HUMAN_GATE items.")
    return {'done': done, 'failed': failed, 'project': proj, 'pack': pack}


def cmd_submit(slug: str) -> list:
    return _submit_project(slug, announce=True)['done']


def _fetch_github_stats(proj: dict) -> Optional[dict]:
    gh = proj.get('github', '')
    if not gh:
        return None
    m = re.match(r'https://github\.com/([^/]+)/([^/]+)', gh)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    data, status = _github_api('GET', f'/repos/{owner}/{repo}')
    if status != 200:
        return None
    return {
        'slug':        proj['slug'],
        'fetched':     _now(),
        'stars':       data.get('stargazers_count', 0),
        'forks':       data.get('forks_count', 0),
        'open_issues': data.get('open_issues_count', 0),
        'watchers':    data.get('watchers_count', 0),
    }


def _update_release_description(proj: dict, body: str) -> bool:
    gh = proj.get('github', '')
    m  = re.match(r'https://github\.com/([^/]+)/([^/]+)', gh)
    if not m:
        return False
    owner, repo = m.group(1), m.group(2)

    # Find the latest release
    releases, status = _github_api('GET', f'/repos/{owner}/{repo}/releases')
    if status != 200 or not isinstance(releases, list) or not releases:
        return False
    release  = releases[0]
    rel_id   = release['id']
    cur_body = release.get('body', '') or ''

    # Don't overwrite if we already put the marker in
    if '## ' + proj['name'] in cur_body:
        return False

    _, status = _github_api('PATCH', f'/repos/{owner}/{repo}/releases/{rel_id}', {'body': body})
    return status in (200, 201)


def cmd_queue(slug: Optional[str] = None) -> None:
    pack_by_slug: dict[str, dict] = {}

    def _load_pack(s: str) -> dict:
        if s not in pack_by_slug:
            pp = OUTPUT_DIR / s / 'launch_pack.json'
            if pp.exists():
                pack_by_slug[s] = json.loads(pp.read_text())
        return pack_by_slug.get(s, {})

    all_q = load_queue()
    items = [q for q in all_q if q['status'] == 'pending']
    if slug:
        items = [q for q in items if q['slug'] == slug]

    if not items:
        msg = f"No pending HUMAN_GATE items" + (f" for '{slug}'" if slug else "")
        print(msg)
        return

    print(f"\n{'='*70}")
    print(f"HUMAN_GATE queue — {len(items)} pending item(s)")
    print(f"{'='*70}")

    for item in items:
        pack = _load_pack(item['slug'])
        t_entry = next(
            (t for t in pack.get('targets', []) if t['target_id'] == item['target_id']), None
        )
        print(f"\n[{item['id']}] {item['target_name']}  ({item['slug']})")
        print(f"  Risk:    {t_entry['risk'] if t_entry else '?'}")
        age = _age_days(item.get('last_refreshed') or item.get('created'))
        if age is not None:
            stale_note = '  [STALE]' if _queue_item_is_stale(item) else ''
            print(f"  Age:     {age} day(s){stale_note}")
        print(f"  Notes:   {(t_entry or {}).get('notes', '')[:120]}")
        if t_entry:
            url = t_entry.get('url', '')
            if url:
                print(f"  Submit:  {url}")
            copy = t_entry.get('copy') or {}
            _print_copy(copy, item['target_id'])
        print(f"  Mark done: python3 promo_engine.py complete {item['id']}")

    print(f"\n{'='*70}")


def _print_copy(copy: dict, target_id: str) -> None:
    if not copy:
        return
    if 'title' in copy:
        print(f"\n  ┌─ Title ──────────────────────────────────────────────────────")
        print(f"  │  {copy['title']}")
    if 'url' in copy and target_id not in ('directory_listing',):
        print(f"  ├─ Link ───────────────────────────────────────────────────────")
        print(f"  │  {copy['url']}")
    if 'body' in copy or 'description' in copy:
        body = copy.get('body') or copy.get('description', '')
        print(f"  ├─ Body ───────────────────────────────────────────────────────")
        for line in body.split('\n'):
            print(f"  │  {line}")
    if 'line_to_add' in copy:
        print(f"  ├─ Line to add ────────────────────────────────────────────────")
        print(f"  │  {copy['line_to_add']}")
        print(f"  ├─ PR title ───────────────────────────────────────────────────")
        print(f"  │  {copy['pr_title']}")
        print(f"  ├─ PR body ────────────────────────────────────────────────────")
        for line in copy.get('pr_body', '').split('\n'):
            print(f"  │  {line}")
    if 'tagline' in copy and 'description' not in copy:
        print(f"  ├─ Tagline ────────────────────────────────────────────────────")
        print(f"  │  {copy['tagline']}")
    if 'text' in copy:
        print(f"  ├─ Text ───────────────────────────────────────────────────────")
        print(f"  │  {copy['text']}")
    print(f"  └──────────────────────────────────────────────────────────────")


def cmd_complete(item_id: str, outcome: str = '') -> None:
    _ensure_dirs()
    all_q = load_queue()
    updated = []
    found = False
    for item in all_q:
        if item['id'] == item_id:
            item['status']    = 'submitted'
            item['submitted'] = _now()
            item['outcome']   = outcome or 'human_submitted'
            found = True
        updated.append(item)

    if not found:
        print(f"[error] Queue item '{item_id}' not found.", file=sys.stderr)
        sys.exit(1)

    _save_queue(updated)
    item = next(r for r in updated if r['id'] == item_id)
    _append_jsonl(SUBMISSIONS_LOG, {
        'id': str(uuid.uuid4())[:8], 'slug': item['slug'],
        'target_id': item['target_id'], 'lane': 'HUMAN_GATE',
        'action': 'human_submitted', 'at': _now(), 'outcome': outcome,
    })
    print(f"[complete] {item_id} marked submitted → {item['target_name']}")


def cmd_suppress(slug: str, target_id: str, reason: str, until: str = '') -> None:
    _ensure_dirs()
    data = load_suppressions()
    items = data.get('items', [])
    existing = next(
        (x for x in items if x.get('slug') == slug and x.get('target_id') == target_id and x.get('until') == until),
        None,
    )
    if existing:
        existing['reason'] = reason
        existing['updated_at'] = _now()
    else:
        items.append({
            'id': str(uuid.uuid4())[:8],
            'slug': slug,
            'target_id': target_id,
            'reason': reason,
            'until': until or None,
            'created_at': _now(),
        })
    _save_suppressions({'items': items})
    print(f"[suppress] {slug}/{target_id} suppressed")


def cmd_track(slug: Optional[str] = None) -> None:
    projects = load_projects()
    targets  = [p for p in projects if (not slug or p['slug'] == slug) and p.get('github')]

    if not targets:
        print("No projects with GitHub URLs to track.")
        return

    print(f"\nFetching GitHub stats for {len(targets)} project(s)...")
    for proj in targets:
        stats = _fetch_github_stats(proj)
        if stats:
            _append_jsonl(STATS_LOG, stats)
            print(f"  {proj['slug']}: ⭐ {stats['stars']}  🍴 {stats['forks']}  "
                  f"🐛 {stats['open_issues']}  (fetched {stats['fetched'][:10]})")
        else:
            print(f"  {proj['slug']}: could not fetch (no token or API error)")


def _latest_stats_by_slug() -> dict[str, dict]:
    latest = {}
    for row in _read_jsonl(STATS_LOG):
        if row.get('slug'):
            latest[row['slug']] = row
    return latest


def _execute_auto_targets(proj: dict, pack: dict) -> dict:
    tracking = load_tracking()
    project_state = _project_state(tracking, proj['slug'])
    project_fingerprint = pack.get('project_fingerprint') or _project_fingerprint(proj)
    completed = []
    failed = []
    skipped = []

    for target_entry in pack.get('targets', []):
        if target_entry.get('action_class') != 'AUTO_APPROVABLE':
            continue
        result = _execute_auto_approvable_target(proj, target_entry, project_state, project_fingerprint)
        if result['status'] == 'auto_completed':
            completed.append(result)
        elif result['status'] == 'failed_verification':
            failed.append(result)
        else:
            skipped.append(result)

    _save_tracking(tracking)
    return {'completed': completed, 'failed': failed, 'skipped': skipped}

def _queue_status_snapshot(stale_days: int = STALE_QUEUE_DAYS) -> dict:
    queue = load_queue()
    pending = [q for q in queue if q.get('status') == 'pending']
    suppressed = [q for q in queue if q.get('status') == 'suppressed']
    submitted = [q for q in queue if q.get('status') == 'submitted']
    repair = [q for q in queue if q.get('status') == 'repair']
    resolved = [q for q in queue if q.get('status') == 'resolved']
    stale = [q for q in pending if _queue_item_is_stale(q, stale_days=stale_days)]
    return {
        'queue': queue,
        'pending': pending,
        'suppressed': suppressed,
        'submitted': submitted,
        'repair': repair,
        'resolved': resolved,
        'stale': stale,
    }

def _write_report(filename: str, report_text: str) -> pathlib.Path:
    DROP_OFF_DIR.mkdir(parents=True, exist_ok=True)
    report_path = DROP_OFF_DIR / filename
    report_path.write_text(report_text)
    return report_path

def _build_leads_summary_section() -> str:
    """Read lead state and return a concise section for the cycle report."""
    try:
        import lead_intake as li
        return li.build_leads_report_section()
    except Exception as exc:
        return f'## Lead Capture & Profit Pipeline\n\n_Unavailable: {exc}_\n'


def _build_dist_measurement_sections(projects: list) -> str:
    """Return distribution measurement summaries for all projects that have measurements."""
    try:
        import dist_measure as dm
        parts = []
        for proj in projects:
            slug = proj['slug']
            measurements = dm.load_measurements_for_slug(slug)
            if measurements:
                parts.append(dm.build_measurement_summary_section(slug))
        if not parts:
            return ''
        return '\n'.join(parts)
    except Exception as exc:
        return f'## Distribution Measurement\n\n_Unavailable: {exc}_\n'


def _build_cycle_report(cycle: dict) -> str:
    lines = [
        '# Tori Promotion Engine — Run Cycle Report',
        f"Generated: {cycle['generated_at']}",
        '',
        '## Summary',
        f"- Projects checked: {cycle['projects_checked']}",
        f"- Projects processed: {len(cycle['processed'])}",
        f"- AUTO_SAFE actions taken: {len(cycle['auto_safe_done'])}",
        f"- AUTO_APPROVABLE actions completed: {len(cycle['auto_approvable_done'])}",
        f"- Failed verification items: {len(cycle['failed_auto'])}",
        f"- New pending HUMAN_GATE items: {len(cycle['action_required']['human_new'])}",
        f"- Changed pending HUMAN_GATE items: {len(cycle['action_required']['human_changed'])}",
        f"- Stale pending HUMAN_GATE items: {len(cycle['action_required']['human_stale'])}",
        f"- Suppressed targets: {len(cycle['suppressed'])}",
        '',
    ]

    if cycle['processed']:
        lines += ['## What changed']
        for item in cycle['processed']:
            lines.append(f"- `{item['slug']}`: {item['change_type']}")
        lines.append('')
    else:
        lines += ['## What changed', '- No new or changed projects detected.', '']

    lines += ['## Autonomous Completions']
    if cycle['auto_safe_done'] or cycle['auto_approvable_done']:
        for item in cycle['auto_safe_done']:
            lines.append(f"- `{item['slug']}` → `{item['target_id']}`")
        for item in cycle['auto_approvable_done']:
            lines.append(f"- `{item['slug']}` → `{item['target_id']}` (packet verified)")
    else:
        lines.append('- No autonomous work was needed.')
    lines.append('')

    lines += ['## Failed Verification']
    if cycle['failed_auto']:
        for item in cycle['failed_auto']:
            lines.append(f"- `{item['slug']}` → `{item['target_id']}`: {item['reason']}")
    else:
        lines.append('- No auto-action verification failures.')
    lines.append('')

    lines += ['## Needs Sam']
    if cycle['action_required']['human_new'] or cycle['action_required']['human_changed'] or cycle['action_required']['human_stale']:
        for item in cycle['action_required']['human_new']:
            lines.append(f"- NEW: `{item['slug']}` → `{item['target_id']}`")
        for item in cycle['action_required']['human_changed']:
            lines.append(f"- CHANGED: `{item['slug']}` → `{item['target_id']}`")
        for item in cycle['action_required']['human_stale']:
            age = _age_days(item.get('last_refreshed') or item.get('created'))
            lines.append(f"- STALE: `{item['slug']}` → `{item['target_id']}` ({age} day(s) old)")
    else:
        lines.append('- Nothing new, changed, or stale needs human action.')
    lines.append('')

    lines += ['## Suppressed']
    if cycle['suppressed']:
        for item in cycle['suppressed']:
            reason = item.get('suppressed_reason') or item.get('reason') or 'no reason recorded'
            lines.append(f"- `{item['slug']}` → `{item['target_id']}`: {reason}")
    else:
        lines.append('- No suppressed targets.')
    lines.append('')

    lines += ['## GitHub stats']
    if cycle['stats']:
        for slug, stats in sorted(cycle['stats'].items()):
            lines.append(
                f"- `{slug}`: ⭐ {stats.get('stars', 0)}  🍴 {stats.get('forks', 0)}  "
                f"🐛 {stats.get('open_issues', 0)}"
            )
    else:
        lines.append('- No GitHub stats available.')
    lines.append('')

    lines.append(_build_leads_summary_section())

    dist_sections = _build_dist_measurement_sections(cycle.get('projects') or load_projects())
    if dist_sections:
        lines.append(dist_sections)

    return '\n'.join(lines)


def cmd_report(slug: Optional[str] = None) -> None:
    _ensure_dirs()
    projects = load_projects()
    targets  = [p for p in projects if not slug or p['slug'] == slug]

    all_subs = load_submissions()
    queue_snapshot = _queue_status_snapshot()
    all_q    = queue_snapshot['queue']
    all_stats = _read_jsonl(STATS_LOG)
    tracking  = load_tracking()

    lines = [
        "# Tori Promotion Engine — Next-Launch Report",
        f"Generated: {_now()}",
        "",
    ]

    for proj in targets:
        s = proj['slug']
        lines += [f"## {proj['name']} (`{s}`)", ""]

        # Submissions
        proj_subs = [x for x in all_subs if x.get('slug') == s]
        auto_done = [x for x in proj_subs if x.get('action') not in ('generate',) and x.get('lane') in ('AUTO_SAFE', 'AUTO_APPROVABLE')]
        lines.append("### Autonomous completions")
        if auto_done:
            for x in auto_done:
                lines.append(f"- {x['target_id']}  [{x.get('lane')}]  ({x['at'][:10]})")
        else:
            lines.append("- Nothing yet.")
        lines.append("")

        # Queue status
        proj_q = [x for x in all_q if x.get('slug') == s]
        pending  = [x for x in proj_q if x['status'] == 'pending' and x.get('action_class') == 'HUMAN_GATE']
        suppressed = [x for x in proj_q if x['status'] == 'suppressed']
        done_q   = [x for x in proj_q if x['status'] == 'submitted']
        repair_q = [x for x in proj_q if x['status'] == 'repair']

        lines.append("### Queue status")
        lines.append(f"- Pending:   {len(pending)} target(s)")
        lines.append(f"- Repair:    {len(repair_q)} target(s)")
        lines.append(f"- Suppressed: {len(suppressed)} target(s)")
        lines.append(f"- Submitted: {len(done_q)} target(s)")
        if done_q:
            for x in done_q:
                lines.append(f"  - {x['target_name']}  ({x.get('submitted','')[:10]})")
        lines.append("")

        if repair_q:
            lines.append("### Failed verification / repair")
            for item in repair_q:
                lines.append(f"- {item['target_name']}: {item.get('outcome', 'verification failed')}")
            lines.append("")

        # Prioritized next actions
        if pending:
            pack_path = OUTPUT_DIR / s / 'launch_pack.json'
            pack = json.loads(pack_path.read_text()) if pack_path.exists() else {}
            target_entries = {t['target_id']: t for t in pack.get('targets', [])}

            lines.append("### Prioritized next actions")
            PRIORITY_ORDER = [
                'hacker-news-show-hn',
                'awesome-vscode', 'awesome-chrome-extensions', 'awesome-obsidian',
                'obsidian-community-plugins',
                'devhunt',
                'product-hunt',
                'tldr-dev',
                'vscode-marketplace', 'open-vsx', 'chrome-web-store',
                'alternativeto',
                'saashub',
                'lobsters',
                'bytes-dev', 'programming-digest',
            ]
            pending_ids = {x['target_id']: x for x in pending}
            shown = []
            # Show in priority order first
            for pid in PRIORITY_ORDER:
                if pid in pending_ids:
                    te = target_entries.get(pid, {})
                    lines.append(f"1. **{pending_ids[pid]['target_name']}**")
                    lines.append(f"   Risk: {te.get('risk','?')}  |  "
                                 f"Run: `python3 promo_engine.py queue {s}` to see copy")
                    shown.append(pid)
            # Any remaining
            for item in pending:
                if item['target_id'] not in shown:
                    te = target_entries.get(item['target_id'], {})
                    lines.append(f"1. **{item['target_name']}**  (risk: {te.get('risk','?')})")
            lines.append("")

        if suppressed:
            lines.append("### Suppressed targets")
            for item in suppressed:
                lines.append(
                    f"- {item['target_name']}: {item.get('suppressed_reason', 'no reason recorded')}"
                )
            lines.append("")

        # GitHub stats
        proj_stats = [x for x in all_stats if x.get('slug') == s]
        if proj_stats:
            latest = proj_stats[-1]
            baseline = proj_stats[0]
            lines.append("### GitHub stats")
            lines.append(f"- Stars:  {latest['stars']}  (baseline: {baseline['stars']},"
                         f" since {baseline['fetched'][:10]})")
            lines.append(f"- Forks:  {latest['forks']}")
            lines.append(f"- Issues: {latest['open_issues']}")
            lines.append(f"- Last fetched: {latest['fetched'][:10]}")
            lines.append("")

            # Repeat/suppress guidance
            lines.append("### Channel guidance")
            stars = latest['stars']
            if stars == 0:
                lines.append("- Stars at 0: prioritise organic discovery channels first "
                             "(HN Show HN, awesome-list PR)")
                lines.append("- Hold Product Hunt until stars > 10 for credibility")
            elif stars < 10:
                lines.append("- Good early traction. Consider Product Hunt now.")
                lines.append("- Try a newsletter submission (TLDR, Bytes.dev).")
            else:
                lines.append("- Solid traction. All channels are open.")
            lines.append("")

        # UTM links
        proj_tracking = tracking.get('projects', {}).get(s, {})
        if proj_tracking.get('utm_links'):
            lines.append("### UTM tracking links")
            for target_id, url in proj_tracking['utm_links'].items():
                lines.append(f"- `{target_id}`: {url}")
            lines.append("")

        lines.append("---")
        lines.append("")

    report_text = '\n'.join(lines)
    report_path = _write_report(f"promo-engine-report-{slug or 'all'}-{_today()}.md", report_text)
    print(report_text)
    print(f"\n[report] Saved → {report_path}")


def cmd_run_cycle(stale_days: int = STALE_QUEUE_DAYS) -> dict:
    _ensure_dirs()
    projects = load_projects()
    work = _classify_project_work(projects)
    processed = []
    auto_safe_done = []
    auto_approvable_done = []
    failed_auto = []
    suppressed = []
    new_pending = []
    changed_pending = []

    for item in work:
        generated = _generate_project(item['slug'], announce=False)
        queue_summary = generated['queue_summary']
        processed.append({'slug': item['slug'], 'change_type': item['change_type']})
        new_pending.extend({'slug': item['slug'], 'target_id': tid} for tid in queue_summary['new_pending'])
        changed_pending.extend({'slug': item['slug'], 'target_id': tid} for tid in queue_summary['refreshed_pending'])
        suppressed.extend(
            {'slug': item['slug'], 'target_id': tid}
            for tid in (queue_summary['new_suppressed'] + queue_summary['refreshed_suppressed'])
        )
        submitted = _submit_project(item['slug'], announce=False)
        auto_safe_done.extend({'slug': item['slug'], 'target_id': tid} for tid in submitted['done'])
        failed_auto.extend({'slug': item['slug'], 'target_id': row['target_id'], 'reason': row['reason']} for row in submitted.get('failed', []))
        auto_exec = _execute_auto_targets(generated['project'], generated['pack'])
        auto_approvable_done.extend({'slug': item['slug'], 'target_id': row['target_id']} for row in auto_exec['completed'])
        failed_auto.extend({'slug': item['slug'], 'target_id': row['target_id'], 'reason': ';'.join(row.get('issues', []))} for row in auto_exec['failed'])

    queue_snapshot = _queue_status_snapshot(stale_days=stale_days)
    stale_items = [
        {'slug': item['slug'], 'target_id': item['target_id'], 'created': item.get('created'),
         'last_refreshed': item.get('last_refreshed')}
        for item in queue_snapshot['stale']
    ]
    suppressed_rows = [
        {
            'slug': item['slug'],
            'target_id': item['target_id'],
            'suppressed_reason': item.get('suppressed_reason'),
        }
        for item in queue_snapshot['suppressed']
    ]
    repair_rows = [
        {'slug': item['slug'], 'target_id': item['target_id'], 'reason': item.get('outcome', 'verification failed')}
        for item in queue_snapshot['repair']
    ]
    stats = _latest_stats_by_slug()

    cycle = {
        'generated_at': _now(),
        'projects': projects,
        'projects_checked': len(projects),
        'processed': processed,
        'auto_safe_done': auto_safe_done,
        'auto_approvable_done': auto_approvable_done,
        'failed_auto': failed_auto + repair_rows,
        'suppressed': suppressed_rows,
        'stats': stats,
        'action_required': {
            'human_new': new_pending,
            'human_changed': changed_pending,
            'human_stale': stale_items,
            'new': new_pending,
            'changed': changed_pending,
            'stale': stale_items,
        },
        'queue_counts': {
            'AUTO_SAFE': len(auto_safe_done),
            'AUTO_APPROVABLE': len(auto_approvable_done),
            'HUMAN_GATE': len(queue_snapshot['pending']),
            'SUPPRESSED': len(queue_snapshot['suppressed']),
            'REPAIR': len(queue_snapshot['repair']),
        },
    }
    report_text = _build_cycle_report(cycle)
    report_path = _write_report(f'promo-engine-run-cycle-{_today()}.md', report_text)
    cycle['report_path'] = str(report_path)

    if new_pending or changed_pending or stale_items or failed_auto or repair_rows:
        print(
            "ACTION_REQUIRED "
            f"new={len(new_pending)} changed={len(changed_pending)} stale={len(stale_items)} failed={len(failed_auto) + len(repair_rows)} "
            f"report={report_path}"
        )
    else:
        print(f"QUIET_OK report={report_path}")
    return cycle


# ── CLI entry point ────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description='Tori Promotion Engine',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest='cmd')

    sub.add_parser('detect', help='List unprocessed projects')

    gen = sub.add_parser('generate', help='Build launch pack for a project')
    gen.add_argument('slug')

    sub_s = sub.add_parser('submit', help='Run AUTO_SAFE submissions')
    sub_s.add_argument('slug')

    q = sub.add_parser('queue', help='Show HUMAN_GATE queue')
    q.add_argument('slug', nargs='?', default=None)

    comp = sub.add_parser('complete', help='Mark a queue item submitted')
    comp.add_argument('item_id')
    comp.add_argument('--outcome', default='', help='Optional note on outcome')

    sup = sub.add_parser('suppress', help='Suppress a HUMAN_GATE target intentionally skipped')
    sup.add_argument('slug')
    sup.add_argument('target_id')
    sup.add_argument('--reason', required=True)
    sup.add_argument('--until', default='', help='Optional ISO timestamp expiry')

    trk = sub.add_parser('track', help='Fetch GitHub stats')
    trk.add_argument('slug', nargs='?', default=None)

    rep = sub.add_parser('report', help='Generate recommendation report')
    rep.add_argument('slug', nargs='?', default=None)

    cyc = sub.add_parser('run-cycle', help='Run the scheduler-safe promotion loop')
    cyc.add_argument('--stale-days', type=int, default=STALE_QUEUE_DAYS)

    sub.add_parser('lead-cycle', help='Run the lead intake cycle (capture→classify→actions→insights→report)')

    dm_measure = sub.add_parser('dist-measure', help='Measure distribution channels (installs/views/leads/PR)')
    dm_measure.add_argument('--slug', default=None)

    dm_check = sub.add_parser('dist-check', help='Lightweight daily distribution check (quiet unless delta)')
    dm_check.add_argument('--slug', default=None)

    dm_report = sub.add_parser('dist-report', help='Full distribution report')
    dm_report.add_argument('--slug', default=None)

    dm_day7 = sub.add_parser('dist-day7', help='Day 7 gate report for distribution experiment')
    dm_day7.add_argument('--slug', default=None)

    dm_day14 = sub.add_parser('dist-day14', help='Day 14 gate report for distribution experiment')
    dm_day14.add_argument('--slug', default=None)

    args = ap.parse_args()

    if args.cmd == 'detect':
        cmd_detect()
    elif args.cmd == 'generate':
        cmd_generate(args.slug)
    elif args.cmd == 'submit':
        cmd_submit(args.slug)
    elif args.cmd == 'queue':
        cmd_queue(args.slug)
    elif args.cmd == 'complete':
        cmd_complete(args.item_id, args.outcome)
    elif args.cmd == 'suppress':
        cmd_suppress(args.slug, args.target_id, args.reason, args.until)
    elif args.cmd == 'track':
        cmd_track(args.slug)
    elif args.cmd == 'report':
        cmd_report(args.slug)
    elif args.cmd == 'run-cycle':
        cmd_run_cycle(args.stale_days)
    elif args.cmd == 'lead-cycle':
        import lead_intake as li
        li.cmd_run_cycle()
    elif args.cmd == 'dist-measure':
        import dist_measure as dm
        dm.cmd_measure(args.slug)
    elif args.cmd == 'dist-check':
        import dist_measure as dm
        dm.cmd_check(args.slug)
    elif args.cmd == 'dist-report':
        import dist_measure as dm
        dm.cmd_report(args.slug)
    elif args.cmd == 'dist-day7':
        import dist_measure as dm
        dm.cmd_day7(args.slug)
    elif args.cmd == 'dist-day14':
        import dist_measure as dm
        dm.cmd_day14(args.slug)
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
