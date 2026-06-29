#!/usr/bin/env python3
"""
Distribution Measurement — per-channel evidence loop for Tori micro-extensions.

Commands:
  measure [--slug <slug>]    Fetch all channels, compute deltas, classify signal, recommend action
  check [--slug <slug>]      Lightweight daily check — quiet unless delta, lead, gate, or error
  report [--slug <slug>]     Full distribution report for a project
  day7 [--slug <slug>]       Day 7 gate report
  day14 [--slug <slug>]      Day 14 gate report

Safety contract:
  - No credentials written to output or state
  - VS Code Marketplace: public gallery API, no auth required
  - GitHub traffic: owner token, read-only — graceful 403 if scope missing
  - No auto-post, no auto-comment, no auto-DM, no paid spend
  - All state append-only to state/dist_measurements.jsonl
  - Quiet unless: metric delta, lead, PR state change, gate date, or fetch error
"""
import argparse, datetime, json, pathlib, re, sys, uuid
import urllib.request, urllib.error
from typing import Optional

# ── Paths ────────────────────────────────────────────────────────────────────
ENGINE_DIR   = pathlib.Path(__file__).parent.resolve()
STATE_DIR    = ENGINE_DIR / 'state'
DROP_OFF_DIR = pathlib.Path('/mnt/dropoff')
TOKEN_PATH   = pathlib.Path('/home/tori/.config/tori-github/public-extension-repo-create-token')

MEASUREMENTS_LOG = STATE_DIR / 'dist_measurements.jsonl'

PROJECTS_URL = 'https://projects.cepcar.top/projects.json'

# ── Experiment schedule ───────────────────────────────────────────────────────
# Day 7 / Day 14 are relative to project `released` date.
DAY7_DAYS  = 7
DAY14_DAYS = 14

# ── Signal thresholds ────────────────────────────────────────────────────────
# A channel is "promising" once it crosses any of these:
PROMISING_OPEN_VSX_DOWNLOADS  = 5
PROMISING_MARKETPLACE_INSTALLS = 5
PROMISING_GH_STARS             = 1
PROMISING_GH_VIEWS_14D         = 10
PROMISING_LEADS                = 1


# ── I/O helpers ───────────────────────────────────────────────────────────────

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


def _days_since(ts: Optional[str]) -> Optional[int]:
    parsed = _parse_iso(ts)
    if not parsed:
        return None
    return max(0, (_utc_now() - parsed).days)


def _days_from_today(date_str: Optional[str]) -> Optional[int]:
    """Positive = date is in the future. Negative = date has passed."""
    if not date_str:
        return None
    try:
        target = datetime.date.fromisoformat(date_str)
        today  = datetime.date.today()
        return (target - today).days
    except ValueError:
        return None


# ── Project loader ────────────────────────────────────────────────────────────

def load_projects() -> list:
    req = urllib.request.Request(PROJECTS_URL, headers={'User-Agent': 'tori-dist-measure'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get('projects', [])
    except Exception as e:
        print(f'[warn] Could not fetch {PROJECTS_URL}: {e}', file=sys.stderr)
        return []


# ── GitHub API ────────────────────────────────────────────────────────────────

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
        'User-Agent':    'tori-dist-measure',
    })
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r), r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return (json.loads(raw) if raw else {}), e.code
    except Exception:
        return {}, 0


def _parse_github_repo(gh_url: str) -> Optional[tuple[str, str]]:
    m = re.match(r'https://github\.com/([^/]+)/([^/?#]+)', gh_url)
    if not m:
        return None
    return m.group(1), m.group(2).rstrip('.git')


# ── Channel fetch functions ───────────────────────────────────────────────────

def fetch_github_channel(proj: dict) -> dict:
    """Fetch GitHub stars/forks/issues/watchers."""
    gh = proj.get('github', '')
    parsed = _parse_github_repo(gh)
    if not parsed:
        return {'fetch_ok': False, 'error': 'no_github_url',
                'stars': 0, 'forks': 0, 'open_issues': 0, 'watchers': 0}
    owner, repo = parsed
    data, status = _github_api('GET', f'/repos/{owner}/{repo}')
    if status != 200:
        return {'fetch_ok': False, 'error': f'http_{status}',
                'stars': 0, 'forks': 0, 'open_issues': 0, 'watchers': 0}
    return {
        'fetch_ok':   True,
        'stars':      data.get('stargazers_count', 0),
        'forks':      data.get('forks_count', 0),
        'open_issues': data.get('open_issues_count', 0),
        'watchers':   data.get('watchers_count', 0),
    }


def fetch_github_traffic(proj: dict) -> dict:
    """Fetch GitHub traffic views/clones (requires public_repo scope)."""
    gh = proj.get('github', '')
    parsed = _parse_github_repo(gh)
    if not parsed:
        return {'fetch_ok': False, 'error': 'no_github_url',
                'views_14d': None, 'unique_views_14d': None,
                'clones_14d': None, 'unique_clones_14d': None}
    owner, repo = parsed

    views_data, views_status = _github_api('GET', f'/repos/{owner}/{repo}/traffic/views')
    clones_data, clones_status = _github_api('GET', f'/repos/{owner}/{repo}/traffic/clones')

    if views_status == 403 or clones_status == 403:
        return {'fetch_ok': False, 'error': 'token_scope_missing_public_repo',
                'views_14d': None, 'unique_views_14d': None,
                'clones_14d': None, 'unique_clones_14d': None,
                'note': 'Token needs public_repo scope for traffic. Add to manual metrics.'}
    if views_status != 200:
        return {'fetch_ok': False, 'error': f'views_http_{views_status}',
                'views_14d': None, 'unique_views_14d': None,
                'clones_14d': None, 'unique_clones_14d': None}

    return {
        'fetch_ok': True,
        'views_14d':         views_data.get('count') if isinstance(views_data, dict) else None,
        'unique_views_14d':  views_data.get('uniques') if isinstance(views_data, dict) else None,
        'clones_14d':        clones_data.get('count') if isinstance(clones_data, dict) else None,
        'unique_clones_14d': clones_data.get('uniques') if isinstance(clones_data, dict) else None,
    }


def fetch_open_vsx_channel(proj: dict) -> dict:
    """Fetch Open VSX download count via public API."""
    # Expect download node in project metadata or derive publisher/name from marketplace info
    # Derive from slug: slug is used as extension name; publisher from github owner
    gh = proj.get('github', '')
    parsed = _parse_github_repo(gh)
    publisher = parsed[0] if parsed else None
    # Extension name: slug (strip leading publisher prefix if present)
    ext_name = proj.get('slug', '')
    if not publisher or not ext_name:
        return {'fetch_ok': False, 'error': 'no_publisher_or_name', 'downloads': 0}

    url = f'https://open-vsx.org/api/{publisher}/{ext_name}'
    req = urllib.request.Request(url, headers={'User-Agent': 'tori-dist-measure', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {'fetch_ok': True, 'downloads': 0, 'note': 'not_found_in_open_vsx'}
        return {'fetch_ok': False, 'error': f'http_{e.code}', 'downloads': 0}
    except Exception as exc:
        return {'fetch_ok': False, 'error': str(exc)[:80], 'downloads': 0}

    if 'error' in data:
        return {'fetch_ok': True, 'downloads': 0, 'note': data.get('error', 'not_published')}
    return {
        'fetch_ok':  True,
        'downloads': data.get('downloadCount', 0),
        'version':   data.get('version'),
        'timestamp': data.get('timestamp'),
    }


def fetch_vscode_marketplace_channel(proj: dict) -> dict:
    """Fetch VS Code Marketplace install count via public gallery API (no auth needed)."""
    gh = proj.get('github', '')
    parsed = _parse_github_repo(gh)
    publisher = parsed[0] if parsed else None
    ext_name  = proj.get('slug', '')
    if not publisher or not ext_name:
        return {'fetch_ok': False, 'error': 'no_publisher_or_name', 'installs': 0}

    ext_id = f'{publisher}.{ext_name}'
    api_url = 'https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery'
    body = json.dumps({
        'filters': [{
            'criteria': [{'filterType': 7, 'value': ext_id}],
            'pageNumber': 1, 'pageSize': 1, 'sortBy': 0, 'sortOrder': 0,
        }],
        'assetTypes': [],
        'flags': 914,  # IncludeStatistics + IncludeLatestVersionOnly + more
    }).encode()
    req = urllib.request.Request(api_url, data=body, method='POST', headers={
        'Content-Type': 'application/json',
        'Accept': 'application/json;api-version=3.0-preview.1',
        'User-Agent': 'tori-dist-measure',
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        return {'fetch_ok': False, 'error': f'http_{e.code}', 'installs': 0,
                'manual_metric': 'check publisher dashboard'}
    except Exception as exc:
        return {'fetch_ok': False, 'error': str(exc)[:80], 'installs': 0,
                'manual_metric': 'check publisher dashboard'}

    results = data.get('results', [{}])
    extensions = results[0].get('extensions', []) if results else []
    if not extensions:
        return {'fetch_ok': True, 'installs': 0, 'note': 'extension_not_found_in_gallery'}

    stats = extensions[0].get('statistics', [])
    installs = next((s['value'] for s in stats if s.get('statisticName') == 'install'), 0)
    return {
        'fetch_ok': True,
        'installs': int(installs),
        'source':   'public_gallery_api',
    }


def fetch_awesome_vscode_pr(proj: dict) -> dict:
    """Check if the awesome-vscode PR from toris-tree has been opened."""
    # Search PRs in viatsko/awesome-vscode from toris-tree
    data, status = _github_api('GET', '/repos/viatsko/awesome-vscode/pulls?head=toris-tree:add-vscode-exact-file-preview&state=all&per_page=10')
    if status == 0:
        return {'fetch_ok': False, 'error': 'no_token', 'state': None, 'pr_number': None}
    if status == 404:
        return {'fetch_ok': True, 'state': None, 'pr_number': None,
                'note': 'not_yet_opened', 'action_required': True,
                'pr_compare_url': 'https://github.com/viatsko/awesome-vscode/compare/master...toris-tree:awesome-vscode:add-vscode-exact-file-preview?expand=1'}
    if status != 200:
        return {'fetch_ok': False, 'error': f'http_{status}', 'state': None, 'pr_number': None}

    # Also try open state
    if not isinstance(data, list) or len(data) == 0:
        # Try a broader search
        search_data, search_status = _github_api('GET', '/repos/viatsko/awesome-vscode/pulls?state=all&per_page=100')
        if search_status == 200 and isinstance(search_data, list):
            # Look for our PR by looking for toris-tree in the head login
            pr = next(
                (p for p in search_data
                 if (p.get('head') or {}).get('repo', {}) is not None
                 and (p.get('head') or {}).get('label', '').startswith('toris-tree:')),
                None
            )
            if pr:
                return {
                    'fetch_ok': True,
                    'state':     pr.get('state'),
                    'pr_number': pr.get('number'),
                    'url':       pr.get('html_url'),
                    'title':     pr.get('title'),
                    'merged':    pr.get('merged_at') is not None,
                }
        return {'fetch_ok': True, 'state': None, 'pr_number': None,
                'note': 'not_yet_opened', 'action_required': True,
                'pr_compare_url': 'https://github.com/viatsko/awesome-vscode/compare/master...toris-tree:awesome-vscode:add-vscode-exact-file-preview?expand=1'}

    pr = data[0]
    return {
        'fetch_ok': True,
        'state':     pr.get('state'),
        'pr_number': pr.get('number'),
        'url':       pr.get('html_url'),
        'title':     pr.get('title'),
        'merged':    pr.get('merged_at') is not None,
    }


def fetch_leads_channel(slug: str) -> dict:
    """Read lead state from lead_intake state directory."""
    leads_log = STATE_DIR / 'leads.jsonl'
    if not leads_log.exists():
        return {'total': 0, 'buyers': 0, 'contributors': 0, 'user_support': 0,
                'service_offer': 0, 'pending_actions': 0, 'fetch_ok': True}
    rows = []
    for line in leads_log.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
            if r.get('slug') == slug and not r.get('suppressed'):
                rows.append(r)
        except json.JSONDecodeError:
            pass
    return {
        'fetch_ok':       True,
        'total':          len(rows),
        'buyers':         sum(1 for l in rows if l.get('classification') == 'buyer'),
        'service_offer':  sum(1 for l in rows if l.get('lead_kind') == 'service_offer'),
        'contributors':   sum(1 for l in rows if l.get('classification') == 'contributor'),
        'user_support':   sum(1 for l in rows if l.get('classification') == 'user_support'),
        'pending_actions': sum(1 for l in rows if l.get('action_status') == 'pending'),
    }


# ── Delta computation ─────────────────────────────────────────────────────────

def _safe_int(v) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def compute_deltas(current: dict, previous: Optional[dict]) -> dict:
    """Compute per-channel deltas between current and previous measurement."""
    if not previous:
        return {}
    deltas = {}
    cc = current.get('channels', {})
    pc = previous.get('channels', {})

    def _int_delta(channel: str, key: str) -> Optional[int]:
        cur = _safe_int((cc.get(channel) or {}).get(key))
        prv = _safe_int((pc.get(channel) or {}).get(key))
        if cur is None or prv is None:
            return None
        return cur - prv

    # GitHub
    for k in ('stars', 'forks', 'open_issues', 'watchers'):
        d = _int_delta('github', k)
        if d is not None:
            deltas[f'github_{k}'] = d

    # GitHub traffic
    for k in ('views_14d', 'unique_views_14d', 'clones_14d', 'unique_clones_14d'):
        d = _int_delta('github_traffic', k)
        if d is not None:
            deltas[f'traffic_{k}'] = d

    # Open VSX
    d = _int_delta('open_vsx', 'downloads')
    if d is not None:
        deltas['open_vsx_downloads'] = d

    # Marketplace
    d = _int_delta('vscode_marketplace', 'installs')
    if d is not None:
        deltas['marketplace_installs'] = d

    # Leads
    for k in ('total', 'buyers', 'service_offer', 'pending_actions'):
        d = _int_delta('leads', k)
        if d is not None:
            deltas[f'leads_{k}'] = d

    # Awesome-vscode PR state change
    cur_pr = (cc.get('awesome_vscode_pr') or {}).get('state')
    prv_pr = (pc.get('awesome_vscode_pr') or {}).get('state')
    if cur_pr != prv_pr:
        deltas['awesome_vscode_pr_state'] = f'{prv_pr} → {cur_pr}'

    return deltas


def any_positive_delta(deltas: dict) -> bool:
    for k, v in deltas.items():
        if k == 'awesome_vscode_pr_state':
            if v and v != 'None → None':
                return True
        elif isinstance(v, (int, float)) and v > 0:
            return True
    return False


# ── Gate computation ──────────────────────────────────────────────────────────

def _gate_dates(proj: dict) -> tuple[Optional[str], Optional[str]]:
    released = proj.get('released')
    if not released:
        return None, None
    try:
        launch = datetime.date.fromisoformat(released)
    except ValueError:
        return None, None
    day7  = (launch + datetime.timedelta(days=DAY7_DAYS)).isoformat()
    day14 = (launch + datetime.timedelta(days=DAY14_DAYS)).isoformat()
    return day7, day14


def _gate_status(proj: dict) -> dict:
    day7_date, day14_date = _gate_dates(proj)
    today = datetime.date.today().isoformat()
    return {
        'day7_date':    day7_date,
        'day14_date':   day14_date,
        'day7_reached': bool(day7_date and today >= day7_date),
        'day14_reached': bool(day14_date and today >= day14_date),
        'day7_in_days':  _days_from_today(day7_date),
        'day14_in_days': _days_from_today(day14_date),
    }


# ── Signal classification ─────────────────────────────────────────────────────

SIGNAL_CLASSES = (
    'no_signal',        # nothing yet
    'weak_signal',      # some activity but below thresholds
    'promising',        # crossed a real threshold
    'commercial_lead',  # buyer intent detected
    'stalled',          # no movement after launch + 14d
    'setup_required',   # fetch error on critical channel
)

RECOMMENDATIONS = (
    'continue_measuring',    # default
    'open_channel',          # open a pending channel (e.g. submit awesome-vscode PR)
    'improve_listing_copy',  # flat installs — try better copy
    'ask_for_feedback',      # installs but no engagement (stars, issues)
    'suppress_weak_channel', # channel consistently zero after 14d
    'follow_up_lead',        # buyer lead is pending reply
    'pivot_project',         # nothing moves after 14+ days
)


def classify_signal(channels: dict, baseline_channels: Optional[dict],
                    gate_status: dict, launch_age_days: Optional[int]) -> str:
    c = channels

    # Fetch error on at least one critical channel
    gh_ok  = (c.get('github') or {}).get('fetch_ok', False)
    ovsx_ok = (c.get('open_vsx') or {}).get('fetch_ok', False)
    if not gh_ok or not ovsx_ok:
        return 'setup_required'

    stars     = _safe_int((c.get('github') or {}).get('stars')) or 0
    views_14d = _safe_int((c.get('github_traffic') or {}).get('views_14d'))
    ovsx_dl   = _safe_int((c.get('open_vsx') or {}).get('downloads')) or 0
    mkt_inst  = _safe_int((c.get('vscode_marketplace') or {}).get('installs')) or 0
    leads_tot = _safe_int((c.get('leads') or {}).get('total')) or 0
    buyers    = _safe_int((c.get('leads') or {}).get('buyers')) or 0
    service_offer = _safe_int((c.get('leads') or {}).get('service_offer')) or 0

    # Commercial lead
    if buyers > 0 or service_offer > 0:
        return 'commercial_lead'

    # Promising thresholds
    if (stars >= PROMISING_GH_STARS
            or ovsx_dl >= PROMISING_OPEN_VSX_DOWNLOADS
            or mkt_inst >= PROMISING_MARKETPLACE_INSTALLS
            or (views_14d is not None and views_14d >= PROMISING_GH_VIEWS_14D)
            or leads_tot >= PROMISING_LEADS):
        return 'promising'

    # Stalled: no movement after 14 days
    if launch_age_days is not None and launch_age_days >= DAY14_DAYS:
        if stars == 0 and ovsx_dl == 0 and mkt_inst == 0 and leads_tot == 0:
            return 'stalled'

    # Weak signal: any non-zero metric below promising
    if stars > 0 or ovsx_dl > 0 or mkt_inst > 0 or leads_tot > 0:
        return 'weak_signal'
    if views_14d is not None and views_14d > 0:
        return 'weak_signal'

    return 'no_signal'


def recommend_action(channels: dict, gate_status: dict,
                     launch_age_days: Optional[int], signal_class: str) -> tuple[str, str]:
    c = channels
    stars    = _safe_int((c.get('github') or {}).get('stars')) or 0
    ovsx_dl  = _safe_int((c.get('open_vsx') or {}).get('downloads')) or 0
    mkt_inst = _safe_int((c.get('vscode_marketplace') or {}).get('installs')) or 0
    buyers   = _safe_int((c.get('leads') or {}).get('buyers')) or 0
    service_offer = _safe_int((c.get('leads') or {}).get('service_offer')) or 0
    pr_state = (c.get('awesome_vscode_pr') or {}).get('state')
    pr_action_req = (c.get('awesome_vscode_pr') or {}).get('action_required', False)

    if signal_class == 'commercial_lead':
        return 'follow_up_lead', (
            f'{buyers} buyer lead(s), {service_offer} service-offer lead(s) pending review — '
            'open lead_intake report'
        )

    if signal_class == 'stalled':
        return 'pivot_project', (
            'No installs/views/leads after 14d. '
            'Review listing copy first; if copy is strong, consider a new channel or deprioritise.'
        )

    if signal_class == 'setup_required':
        return 'continue_measuring', 'Fix fetch errors before interpreting signal'

    # awesome-vscode PR not yet opened
    if pr_action_req and pr_state is None:
        return 'open_channel', (
            'awesome-vscode PR not yet opened. '
            'Sam: one-click open at https://github.com/viatsko/awesome-vscode/compare/'
            'master...toris-tree:awesome-vscode:add-vscode-exact-file-preview?expand=1'
        )

    # Installs but no stars/issues
    if (ovsx_dl > 0 or mkt_inst > 0) and stars == 0:
        return 'ask_for_feedback', (
            f'{ovsx_dl + mkt_inst} install(s) but 0 stars and no leads. '
            'Keep feedback running, but measure service-offer leads as the stronger conversion signal.'
        )

    # Flat installs after 7+ days
    if launch_age_days is not None and launch_age_days >= DAY7_DAYS:
        if ovsx_dl < PROMISING_OPEN_VSX_DOWNLOADS and mkt_inst < PROMISING_MARKETPLACE_INSTALLS:
            return 'improve_listing_copy', (
                f'{launch_age_days}d since launch, installs still low (OVSX={ovsx_dl}, Marketplace={mkt_inst}). '
                'Improve extension tagline/description or add screenshots.'
            )

    return 'continue_measuring', 'No action needed — keep measuring until Day 7 gate'


# ── Full measurement ───────────────────────────────────────────────────────────

def measure_project(proj: dict, is_baseline: bool = False) -> dict:
    slug = proj['slug']
    gate_status = _gate_status(proj)

    channels = {
        'github':              fetch_github_channel(proj),
        'github_traffic':      fetch_github_traffic(proj),
        'open_vsx':            fetch_open_vsx_channel(proj),
        'vscode_marketplace':  fetch_vscode_marketplace_channel(proj),
        'leads':               fetch_leads_channel(slug),
        'awesome_vscode_pr':   fetch_awesome_vscode_pr(proj) if proj.get('category') == 'vs-code-extension' else {'fetch_ok': True, 'state': None, 'note': 'not_applicable'},
    }

    released = proj.get('released')
    launch_age_days = _days_since(released + 'T00:00:00Z') if released else None

    signal_class = classify_signal(channels, None, gate_status, launch_age_days)
    recommendation, recommendation_reason = recommend_action(channels, gate_status, launch_age_days, signal_class)

    record = {
        'id':            str(uuid.uuid4())[:8],
        'slug':          slug,
        'measured_at':   _now(),
        'channels':      channels,
        'gate_status':   gate_status,
        'signal_class':  signal_class,
        'recommendation': recommendation,
        'recommendation_reason': recommendation_reason,
        'launch_age_days': launch_age_days,
        'is_baseline':   is_baseline,
    }
    return record


def load_measurements_for_slug(slug: str) -> list:
    return [r for r in _read_jsonl(MEASUREMENTS_LOG) if r.get('slug') == slug]


# ── Check noise filter ────────────────────────────────────────────────────────

def _fetch_errors(channels: dict) -> list[str]:
    errors = []
    for name, ch in channels.items():
        if isinstance(ch, dict) and not ch.get('fetch_ok', True):
            errors.append(f'{name}: {ch.get("error", "unknown")}')
    return errors


def should_emit_check_output(current: dict, previous: Optional[dict]) -> tuple[bool, list[str]]:
    """Return (should_emit, reasons)."""
    reasons = []
    channels = current.get('channels', {})
    gate     = current.get('gate_status', {})

    # Fetch errors
    errors = _fetch_errors(channels)
    if errors:
        reasons.extend(f'fetch_error: {e}' for e in errors)

    # Day 7 / Day 14 gate reached
    if gate.get('day7_reached') and not (previous and
            (previous.get('gate_status') or {}).get('day7_reached')):
        reasons.append('day7_gate_reached')
    if gate.get('day14_reached') and not (previous and
            (previous.get('gate_status') or {}).get('day14_reached')):
        reasons.append('day14_gate_reached')
    # Gate approaching (within 1 day)
    d7 = gate.get('day7_in_days')
    d14 = gate.get('day14_in_days')
    if d7 is not None and 0 <= d7 <= 1:
        reasons.append(f'day7_gate_in_{d7}d')
    if d14 is not None and 0 <= d14 <= 1:
        reasons.append(f'day14_gate_in_{d14}d')

    # Buyer lead
    buyers = _safe_int((channels.get('leads') or {}).get('buyers')) or 0
    service_offer = _safe_int((channels.get('leads') or {}).get('service_offer')) or 0
    if buyers > 0:
        reasons.append(f'buyer_lead: {buyers}')
    if service_offer > 0:
        reasons.append(f'service_offer_lead: {service_offer}')

    # Positive delta
    if previous:
        deltas = compute_deltas(current, previous)
        pos = {k: v for k, v in deltas.items()
               if k == 'awesome_vscode_pr_state' and v and v != 'None → None'
               or (k != 'awesome_vscode_pr_state' and isinstance(v, (int, float)) and v > 0)}
        if pos:
            reasons.append(f'delta: {pos}')

    return bool(reasons), reasons


# ── Report building ───────────────────────────────────────────────────────────

def _fmt_channel_row(label: str, value, prev_value=None, manual: str = '') -> str:
    delta = ''
    if prev_value is not None and value is not None:
        d = (value if isinstance(value, int) else 0) - (prev_value if isinstance(prev_value, int) else 0)
        delta = f'  (+{d})' if d > 0 else (f'  ({d})' if d < 0 else '  (=)')
    manual_note = f'  [{manual}]' if manual else ''
    v = '—' if value is None else value
    return f'  {label:<35} {v}{delta}{manual_note}'


def build_measurement_report(slug: str, measurements: list, proj: dict,
                              gate_report: bool = False) -> str:
    if not measurements:
        return f'# Distribution Report — {slug}\n\nNo measurements yet. Run: dist_measure.py measure --slug {slug}\n'

    current  = measurements[-1]
    baseline = measurements[0]
    previous = measurements[-2] if len(measurements) >= 2 else None

    cc = current.get('channels', {})
    bc = baseline.get('channels', {})

    def _cv(channel: str, key: str) -> Optional[int]:
        return _safe_int((cc.get(channel) or {}).get(key))

    def _bv(channel: str, key: str) -> Optional[int]:
        return _safe_int((bc.get(channel) or {}).get(key))

    gate = current.get('gate_status', {})
    age  = current.get('launch_age_days', '?')
    measured_at = current.get('measured_at', '')[:10]
    total_measurements = len(measurements)

    lines = [
        f'# Distribution Measurement Report — {slug}',
        f'Generated: {_now()}',
        f'Last measured: {measured_at}  |  Measurements: {total_measurements}  |  Launch age: {age}d',
        '',
    ]

    if gate_report:
        day = 7 if not gate.get('day14_reached') else 14
        lines += [
            f'## Day {day} Gate Report',
            f'Day 7 date: {gate.get("day7_date")}  |  Day 14 date: {gate.get("day14_date")}',
            '',
        ]

    # Gate status
    lines += ['## Gate Status', '']
    for label, date_key, reached_key, days_key in (
        ('Day 7  (measurement check)', 'day7_date', 'day7_reached', 'day7_in_days'),
        ('Day 14 (primary decision)',  'day14_date', 'day14_reached', 'day14_in_days'),
    ):
        d = gate.get(days_key)
        reached = gate.get(reached_key)
        badge = '✓ REACHED' if reached else (f'in {d}d' if d is not None and d >= 0 else 'passed')
        lines.append(f'  {label:<40} {gate.get(date_key, "?")}  [{badge}]')
    lines.append('')

    # Signal & recommendation
    lines += [
        '## Signal & Recommendation',
        '',
        f'  Signal class:   {current.get("signal_class", "?")}',
        f'  Recommendation: {current.get("recommendation", "?")}',
        f'  Reason:         {current.get("recommendation_reason", "")}',
        '',
    ]

    # Channel metrics
    lines += ['## Channel Metrics (current / delta-from-baseline)', '']
    lines.append('### GitHub')
    for key in ('stars', 'forks', 'open_issues', 'watchers'):
        lines.append(_fmt_channel_row(key, _cv('github', key), _bv('github', key)))
    gh_ok = (cc.get('github') or {}).get('fetch_ok')
    if not gh_ok:
        lines.append(f'  !! fetch error: {(cc.get("github") or {}).get("error")}')
    lines.append('')

    lines.append('### GitHub Traffic (14-day rolling window)')
    for key, label in (('views_14d', 'page views (14d)'),
                        ('unique_views_14d', 'unique viewers (14d)'),
                        ('clones_14d', 'clones (14d)'),
                        ('unique_clones_14d', 'unique cloners (14d)')):
        v = _cv('github_traffic', key)
        b = _bv('github_traffic', key)
        lines.append(_fmt_channel_row(label, v, b))
    if not (cc.get('github_traffic') or {}).get('fetch_ok'):
        note = (cc.get('github_traffic') or {}).get('note') or (cc.get('github_traffic') or {}).get('error')
        lines.append(f'  Note: {note}')
    lines.append('')

    lines.append('### Open VSX Registry')
    lines.append(_fmt_channel_row('downloads', _cv('open_vsx', 'downloads'), _bv('open_vsx', 'downloads')))
    if not (cc.get('open_vsx') or {}).get('fetch_ok'):
        lines.append(f'  !! fetch error: {(cc.get("open_vsx") or {}).get("error")}')
    lines.append('')

    lines.append('### VS Code Marketplace')
    inst = _cv('vscode_marketplace', 'installs')
    b_inst = _bv('vscode_marketplace', 'installs')
    lines.append(_fmt_channel_row('installs (public gallery API)', inst, b_inst))
    if not (cc.get('vscode_marketplace') or {}).get('fetch_ok'):
        lines.append('  [SAM/MANUAL] Install count not available via API')
        lines.append('  Check: https://marketplace.visualstudio.com/manage/publishers/toris-tree')
    lines.append('')

    lines.append('### Lead Intake')
    for key, label in (('total', 'total leads'),
                        ('buyers', 'buyer/commercial leads'),
                        ('service_offer', 'service-offer leads'),
                        ('contributors', 'contributor leads'),
                        ('user_support', 'support requests'),
                        ('pending_actions', 'pending reply actions')):
        lines.append(_fmt_channel_row(label, _cv('leads', key), _bv('leads', key)))
    lines.append('')

    lines.append('### awesome-vscode PR')
    pr = cc.get('awesome_vscode_pr') or {}
    pr_state  = pr.get('state')
    pr_number = pr.get('pr_number')
    pr_url    = pr.get('url')
    pr_merged = pr.get('merged', False)
    if not pr.get('fetch_ok'):
        lines.append(f'  !! fetch error: {pr.get("error")}')
    elif pr_state is None:
        lines.append('  Status: NOT YET OPENED')
        lines.append(f'  [SAM ACTION] Open at: {pr.get("pr_compare_url", "see memory")}')
    else:
        status = 'merged' if pr_merged else pr_state
        lines.append(f'  Status: {status}  |  PR #{pr_number}  |  {pr_url}')
    lines.append('')

    # Deltas since last measurement
    if previous:
        deltas = compute_deltas(current, previous)
        if any_positive_delta(deltas) or deltas:
            lines += ['## Deltas Since Last Measurement', '']
            for k, v in deltas.items():
                lines.append(f'  {k}: {v}')
            lines.append('')

    # Sam actions required
    sam_actions = []
    if pr_state is None:
        sam_actions.append('Open awesome-vscode PR (one-click URL in Channel Metrics above)')
    if not (cc.get('vscode_marketplace') or {}).get('fetch_ok'):
        sam_actions.append('Check Marketplace installs manually: https://marketplace.visualstudio.com/manage/publishers/toris-tree')
    buyers = _cv('leads', 'buyers') or 0
    service_offer = _cv('leads', 'service_offer') or 0
    if buyers > 0:
        sam_actions.append(f'Reply to {buyers} buyer lead(s) — run: python3 lead_intake.py report --slug {slug}')
    if service_offer > 0:
        sam_actions.append(f'Review {service_offer} service-offer lead(s) — run: python3 lead_intake.py report --slug {slug}')

    if sam_actions:
        lines += ['## Sam Actions Required', '']
        for a in sam_actions:
            lines.append(f'  • {a}')
        lines.append('')

    # Day 7 / Day 14 gate verdict
    if gate.get('day7_reached') or gate.get('day14_reached'):
        day = 14 if gate.get('day14_reached') else 7
        lines += [f'## Day {day} Gate Verdict', '']
        total_installs = (inst or 0) + (_cv('open_vsx', 'downloads') or 0)
        signal = current.get('signal_class', 'no_signal')

        if signal in ('commercial_lead', 'promising'):
            verdict = 'CONTINUE — real signal detected'
            action  = 'Keep distributing. Open remaining channels. Consider Product Hunt next.'
        elif signal == 'weak_signal':
            verdict = 'HOLD — weak signal, improve copy first'
            action  = 'Update listing copy/description, add screenshots. Reassess at Day 14.'
        elif signal == 'stalled':
            verdict = 'STALLED — no movement'
            action  = 'Try a new channel (HN Show HN). If Day 14 still stalled, consider pivoting or archiving.'
        else:
            verdict = 'NO SIGNAL — distribution not yet effective'
            action  = 'Open awesome-vscode PR if not done. Improve listing. Check if extension is discoverable.'

        lines.append(f'  Day {day} verdict: {verdict}')
        lines.append(f'  Installs total: {total_installs}')
        lines.append(f'  Recommended action: {action}')
        lines.append('')

    return '\n'.join(lines)


def build_measurement_summary_section(slug: str) -> str:
    """Short section for the promo-engine run-cycle report."""
    measurements = load_measurements_for_slug(slug)
    if not measurements:
        return f'## Distribution Measurement — {slug}\n\n_No measurements yet._\n'

    current = measurements[-1]
    previous = measurements[-2] if len(measurements) >= 2 else None
    cc = current.get('channels', {})
    gate = current.get('gate_status', {})

    ovsx = _safe_int((cc.get('open_vsx') or {}).get('downloads')) or 0
    mkt  = _safe_int((cc.get('vscode_marketplace') or {}).get('installs')) or 0
    stars = _safe_int((cc.get('github') or {}).get('stars')) or 0
    leads = _safe_int((cc.get('leads') or {}).get('total')) or 0
    buyers = _safe_int((cc.get('leads') or {}).get('buyers')) or 0
    service_offer = _safe_int((cc.get('leads') or {}).get('service_offer')) or 0
    pr_state = (cc.get('awesome_vscode_pr') or {}).get('state')

    deltas = compute_deltas(current, previous) if previous else {}

    lines = [
        f'## Distribution Measurement — {slug}',
        '',
        f'Signal: **{current.get("signal_class", "?")}**  |  '
        f'Recommendation: {current.get("recommendation", "?")}',
        '',
        f'| Channel | Value | Delta |',
        f'|---------|-------|-------|',
        f'| Open VSX downloads | {ovsx} | {deltas.get("open_vsx_downloads", "—")} |',
        f'| Marketplace installs | {mkt} | {deltas.get("marketplace_installs", "—")} |',
        f'| GitHub stars | {stars} | {deltas.get("github_stars", "—")} |',
        f'| Leads (buyers/service) | {leads} ({buyers}/{service_offer}) | {deltas.get("leads_total", "—")} |',
        f'| awesome-vscode PR | {pr_state or "not opened"} | — |',
        '',
        (
            'Day 7: ' + str(gate.get('day7_date')) + ' [' +
            ('✓ reached' if gate.get('day7_reached') else str(gate.get('day7_in_days', '?')) + 'd away') +
            ']  |  Day 14: ' + str(gate.get('day14_date')) + ' [' +
            ('✓ reached' if gate.get('day14_reached') else str(gate.get('day14_in_days', '?')) + 'd away') + ']'
        ),
        '',
    ]
    return '\n'.join(lines)


# ── Commands ──────────────────────────────────────────────────────────────────

def _target_projects(slug: Optional[str]) -> list:
    projects = load_projects()
    if slug:
        projects = [p for p in projects if p['slug'] == slug]
        if not projects:
            print(f'[dist_measure] Project "{slug}" not found.', file=sys.stderr)
            sys.exit(1)
    return projects


def cmd_measure(slug: Optional[str] = None) -> list:
    """Measure all channels for project(s), store result, print summary."""
    projects = _target_projects(slug)
    records = []
    for proj in projects:
        s = proj['slug']
        prior = load_measurements_for_slug(s)
        is_baseline = (len(prior) == 0)
        record = measure_project(proj, is_baseline=is_baseline)
        _append_jsonl(MEASUREMENTS_LOG, record)
        records.append(record)

        cc = record['channels']
        ovsx  = _safe_int((cc.get('open_vsx') or {}).get('downloads')) or 0
        mkt   = _safe_int((cc.get('vscode_marketplace') or {}).get('installs')) or 0
        stars = _safe_int((cc.get('github') or {}).get('stars')) or 0
        leads = _safe_int((cc.get('leads') or {}).get('total')) or 0
        sig   = record['signal_class']
        rec   = record['recommendation']
        print(f'[{s}] signal={sig}  OVSX={ovsx} Marketplace={mkt} stars={stars} leads={leads}')
        print(f'[{s}] recommendation: {rec}')
        if prior:
            deltas = compute_deltas(record, prior[-1])
            pos_d = {k: v for k, v in deltas.items() if v and (isinstance(v, (int, float)) and v > 0 or k == 'awesome_vscode_pr_state')}
            if pos_d:
                print(f'[{s}] deltas: {pos_d}')
        errors = _fetch_errors(cc)
        for e in errors:
            print(f'[{s}] WARN fetch_error: {e}', file=sys.stderr)
    return records


def cmd_check(slug: Optional[str] = None) -> bool:
    """Lightweight daily check — silent unless delta, lead, gate, or error."""
    projects = _target_projects(slug)
    any_output = False
    for proj in projects:
        s = proj['slug']
        measurements = load_measurements_for_slug(s)
        if not measurements:
            # First run — take a measurement
            record = measure_project(proj, is_baseline=True)
            _append_jsonl(MEASUREMENTS_LOG, record)
            # Not quiet on first run
            print(f'[check:{s}] First measurement taken. Run "measure" for full details.')
            any_output = True
            continue

        current = measurements[-1]
        previous = measurements[-2] if len(measurements) >= 2 else None
        emit, reasons = should_emit_check_output(current, previous)
        if emit:
            print(f'[check:{s}] {"; ".join(reasons)}')
            any_output = True
    return any_output


def cmd_report(slug: Optional[str] = None, gate_day: Optional[int] = None) -> None:
    """Full distribution report."""
    projects = _target_projects(slug)
    for proj in projects:
        s = proj['slug']
        measurements = load_measurements_for_slug(s)
        is_gate = gate_day is not None
        text = build_measurement_report(s, measurements, proj, gate_report=is_gate)
        print(text)
        DROP_OFF_DIR.mkdir(parents=True, exist_ok=True)
        suffix = f'-day{gate_day}' if gate_day else ''
        fname  = f'dist-measure-{s}{suffix}-{_today()}.md'
        path   = DROP_OFF_DIR / fname
        path.write_text(text)
        print(f'[report] Saved → {path}')


def cmd_day7(slug: Optional[str] = None) -> None:
    """Day 7 gate report — measure then report."""
    projects = _target_projects(slug)
    for proj in projects:
        s = proj['slug']
        record = measure_project(proj)
        _append_jsonl(MEASUREMENTS_LOG, record)
        measurements = load_measurements_for_slug(s)
        text = build_measurement_report(s, measurements, proj, gate_report=True)
        print(text)
        DROP_OFF_DIR.mkdir(parents=True, exist_ok=True)
        path = DROP_OFF_DIR / f'dist-measure-{s}-day7-{_today()}.md'
        path.write_text(text)
        print(f'[day7] Report saved → {path}')


def cmd_day14(slug: Optional[str] = None) -> None:
    """Day 14 gate report — measure then report."""
    projects = _target_projects(slug)
    for proj in projects:
        s = proj['slug']
        record = measure_project(proj)
        _append_jsonl(MEASUREMENTS_LOG, record)
        measurements = load_measurements_for_slug(s)
        text = build_measurement_report(s, measurements, proj, gate_report=True)
        print(text)
        DROP_OFF_DIR.mkdir(parents=True, exist_ok=True)
        path = DROP_OFF_DIR / f'dist-measure-{s}-day14-{_today()}.md'
        path.write_text(text)
        print(f'[day14] Report saved → {path}')


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description='Distribution Measurement — evidence loop for Tori micro-extensions',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest='cmd')

    m = sub.add_parser('measure', help='Fetch all channels and record measurement')
    m.add_argument('--slug', default=None)

    ch = sub.add_parser('check', help='Lightweight daily check (quiet unless delta/gate/error)')
    ch.add_argument('--slug', default=None)

    r = sub.add_parser('report', help='Full distribution report')
    r.add_argument('--slug', default=None)

    d7 = sub.add_parser('day7', help='Day 7 gate report (measure + report)')
    d7.add_argument('--slug', default=None)

    d14 = sub.add_parser('day14', help='Day 14 gate report (measure + report)')
    d14.add_argument('--slug', default=None)

    args = ap.parse_args()

    if args.cmd == 'measure':
        cmd_measure(args.slug)
    elif args.cmd == 'check':
        cmd_check(args.slug)
    elif args.cmd == 'report':
        cmd_report(args.slug)
    elif args.cmd == 'day7':
        cmd_day7(args.slug)
    elif args.cmd == 'day14':
        cmd_day14(args.slug)
    else:
        ap.print_help()


if __name__ == '__main__':
    main()
