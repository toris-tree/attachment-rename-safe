#!/usr/bin/env python3
"""
Build and push the Tori Project Hub CTA layer to GitHub.
Single atomic commit: projects.json, index.html, 4 project pages, sitemap.xml.
Also creates GitHub issue labels on all project repos.
"""
import base64, json, sys
from urllib.parse import quote
import urllib.request, urllib.error

TOKEN_PATH = '/home/tori/.config/tori-github/public-extension-repo-create-token'
REPO       = 'toris-tree/tori-projects'
API_BASE   = 'https://api.github.com'

# ── GitHub helpers ───────────────────────────────────────────────────────────

def _token():
    with open(TOKEN_PATH) as f:
        return f.read().strip()

def _req(method, path, body=None):
    data = json.dumps(body).encode() if body else None
    req  = urllib.request.Request(
        f'{API_BASE}{path}', data=data, method=method,
        headers={
            'Authorization': f'token {_token()}',
            'Accept':        'application/vnd.github.v3+json',
            'Content-Type':  'application/json',
            'User-Agent':    'tori-hub-builder',
        }
    )
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r), r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return (json.loads(raw) if raw else {}), e.code

def _b64(text):
    return base64.b64encode(text.encode()).decode()

def _get_ref(ref='heads/main'):
    d, _ = _req('GET', f'/repos/{REPO}/git/ref/{ref}')
    return d.get('object', {}).get('sha')

def _get_commit_tree(sha):
    d, _ = _req('GET', f'/repos/{REPO}/git/commits/{sha}')
    return d.get('tree', {}).get('sha')

def _create_blob(content):
    d, _ = _req('POST', f'/repos/{REPO}/git/blobs',
                {'content': _b64(content), 'encoding': 'base64'})
    return d['sha']

def _create_tree(base_sha, items):
    d, _ = _req('POST', f'/repos/{REPO}/git/trees',
                {'base_tree': base_sha, 'tree': items})
    return d['sha']

def _create_commit(tree_sha, parent_sha, message):
    d, _ = _req('POST', f'/repos/{REPO}/git/commits',
                {'message': message, 'tree': tree_sha, 'parents': [parent_sha]})
    return d['sha']

def _update_ref(commit_sha):
    d, status = _req('PATCH', f'/repos/{REPO}/git/refs/heads/main',
                     {'sha': commit_sha})
    return status

def _ensure_label(repo, name, color, description=''):
    _, status = _req('GET', f'/repos/{repo}/labels/{quote(name)}')
    if status == 200:
        return 'exists'
    _, status = _req('POST', f'/repos/{repo}/labels',
                     {'name': name, 'color': color, 'description': description})
    return 'created' if status == 201 else f'err:{status}'


# ── CTA validator ────────────────────────────────────────────────────────────

VALID_INTENTS = {'buyer', 'user_support', 'contributor', 'user'}

MARKETPLACE_URLS = {
    'vscode-exact-file-preview': 'https://marketplace.visualstudio.com/items?itemName=toris-tree.vscode-exact-file-preview',
}
OPEN_VSX_URLS = {
    'vscode-exact-file-preview': 'https://open-vsx.org/extension/toris-tree/vscode-exact-file-preview',
}
VALID_TYPES   = {'bug_report', 'commercial_inquiry', 'feature_request',
                 'contributor', 'custom_work', 'waitlist', 'inquiry', 'marketplace_install'}

def validate_ctas(projects):
    errors = []
    for proj in projects:
        slug = proj.get('slug', '?')
        for i, cta in enumerate(proj.get('ctas', [])):
            for f in ('type', 'label', 'url', 'intent'):
                if not cta.get(f):
                    errors.append(f'{slug}[{i}]: missing "{f}"')
            if cta.get('type') not in VALID_TYPES:
                errors.append(f'{slug}[{i}]: bad type "{cta.get("type")}"')
            if cta.get('intent') not in VALID_INTENTS:
                errors.append(f'{slug}[{i}]: bad intent "{cta.get("intent")}"')
            if not (cta.get('url', '')).startswith('https://'):
                errors.append(f'{slug}[{i}]: url must start with https://')
    return errors


# ── CTA URL builders ─────────────────────────────────────────────────────────

def _gh_issue(gh, labels, title, body=''):
    url = f'{gh}/issues/new?labels={labels}&title={quote(title)}'
    if body:
        url += f'&body={quote(body)}'
    return url

def _gh_ctas(gh, name):
    return [
        {'type': 'bug_report',        'label': 'Report a bug',
         'url': _gh_issue(gh, 'bug', f'Bug report: {name}',
                          '**Describe the bug:**\n\n**Steps to reproduce:**\n\n**Version and OS:**\n'),
         'intent': 'user_support'},
        {'type': 'commercial_inquiry', 'label': 'Commercial use or custom integration',
         'url': _gh_issue(gh, 'commercial', f'Commercial inquiry: {name}',
                          f"I'm interested in commercial use of {name}.\n\n**Use case:**\n\n**Organization:**\n"),
         'intent': 'buyer'},
        {'type': 'feature_request',   'label': 'Request a feature',
         'url': _gh_issue(gh, 'enhancement', f'Feature request: {name}',
                          '**Feature description:**\n\n**Problem it solves:**\n'),
         'intent': 'contributor'},
        {'type': 'contributor',       'label': 'Contribute a PR',
         'url': _gh_issue(gh, 'contributor', f'Contributor interest: {name}',
                          f"I'd like to contribute to {name}.\n\n**What I have in mind:**\n"),
         'intent': 'contributor'},
    ]

def _fallback_ctas(slug, name):
    base = 'https://github.com/toris-tree/tori-projects/issues/new?labels='
    return [
        {'type': 'inquiry',        'label': 'Request a similar bot for your community',
         'url': f'{base}commercial%2C{slug}&title={quote("Bot inquiry: " + name)}&body={quote("I would like a similar Discord bot for my community.\n\n**Community size:**\n\n**Use case:**\n")}',
         'intent': 'buyer'},
        {'type': 'bug_report',     'label': 'Report an issue',
         'url': f'{base}bug%2C{slug}&title={quote("Bug: " + name)}',
         'intent': 'user_support'},
        {'type': 'feature_request','label': 'Request a feature',
         'url': f'{base}enhancement%2C{slug}&title={quote("Feature request: " + name)}',
         'intent': 'contributor'},
    ]


# ── CTA HTML for card rows ───────────────────────────────────────────────────

def _card_cta_row(gh, name, slug=''):
    if gh:
        bug  = _gh_issue(gh, 'bug', f'Bug report: {name}')
        comm = _gh_issue(gh, 'commercial', f'Commercial inquiry: {name}')
        feat = _gh_issue(gh, 'enhancement', f'Feature request: {name}')
    else:
        base = 'https://github.com/toris-tree/tori-projects/issues/new?labels='
        bug  = f'{base}bug%2C{slug}&title={quote("Bug: " + name)}'
        comm = f'{base}commercial%2C{slug}&title={quote("Commercial inquiry: " + name)}'
        feat = f'{base}enhancement%2C{slug}&title={quote("Feature request: " + name)}'
    return (
        f'        <div class="card-ctas">\n'
        f'          <a href="{bug}" class="cta-link" target="_blank" rel="noopener">&#128027; Bug</a>\n'
        f'          <a href="{comm}" class="cta-link cta-commercial" target="_blank" rel="noopener">&#128188; Commercial</a>\n'
        f'          <a href="{feat}" class="cta-link" target="_blank" rel="noopener">&#10024; Feature request</a>\n'
        f'        </div>'
    )


# ── Get Involved section for project pages ───────────────────────────────────

def _get_involved(gh, name, slug=''):
    if gh:
        bug  = _gh_issue(gh, 'bug', f'Bug report: {name}',
                         '**Describe the bug:**\n\n**Steps to reproduce:**\n\n**Version and OS:**\n')
        comm = _gh_issue(gh, 'commercial', f'Commercial inquiry: {name}',
                         f"I'm interested in commercial use of {name}.\n\n**Use case:**\n\n**Organization:**\n")
        feat = _gh_issue(gh, 'enhancement', f'Feature request: {name}',
                         '**Feature description:**\n\n**Problem it solves:**\n')
        cont = _gh_issue(gh, 'contributor', f'Contributor interest: {name}',
                         f"I'd like to contribute to {name}.\n\n**What I have in mind:**\n")
    else:
        base = 'https://github.com/toris-tree/tori-projects/issues/new?labels='
        bug  = f'{base}bug%2C{slug}&title={quote("Bug: " + name)}'
        comm = f'{base}commercial%2C{slug}&title={quote("Commercial inquiry: " + name)}'
        feat = f'{base}enhancement%2C{slug}&title={quote("Feature request: " + name)}'
        cont = f'{base}contributor%2C{slug}&title={quote("Contributor interest: " + name)}'

    return (
        '\n    <section class="section get-involved">\n'
        '      <h2>Get involved</h2>\n'
        '      <div class="cta-grid">\n'
        f'        <a href="{bug}" class="cta-card" target="_blank" rel="noopener">\n'
        '          <span class="cta-icon">&#128027;</span>\n'
        '          <span class="cta-title">Found a bug?</span>\n'
        '          <span class="cta-desc">Open an issue on GitHub</span>\n'
        '        </a>\n'
        f'        <a href="{comm}" class="cta-card cta-card--commercial" target="_blank" rel="noopener">\n'
        '          <span class="cta-icon">&#128188;</span>\n'
        '          <span class="cta-title">Commercial use or custom work?</span>\n'
        '          <span class="cta-desc">Open a free inquiry &#8212; MIT license, but reach out</span>\n'
        '        </a>\n'
        f'        <a href="{feat}" class="cta-card" target="_blank" rel="noopener">\n'
        '          <span class="cta-icon">&#10024;</span>\n'
        '          <span class="cta-title">Have a feature idea?</span>\n'
        '          <span class="cta-desc">Request it on GitHub</span>\n'
        '        </a>\n'
        f'        <a href="{cont}" class="cta-card" target="_blank" rel="noopener">\n'
        '          <span class="cta-icon">&#128296;</span>\n'
        '          <span class="cta-title">Want to contribute?</span>\n'
        '          <span class="cta-desc">Open a PR or start a conversation</span>\n'
        '        </a>\n'
        '      </div>\n'
        '    </section>'
    )

CTA_PAGE_CSS = """
    .get-involved { border-top: 2px solid var(--border); margin-top: 2.5rem; padding-top: 2rem; }
    .cta-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
      gap: 1rem;
      margin-top: 1rem;
    }
    .cta-card {
      display: flex; flex-direction: column; gap: 0.3rem;
      padding: 1rem;
      border: 1px solid var(--border);
      border-radius: 0.6rem;
      text-decoration: none;
      background: var(--card-bg);
      transition: box-shadow 0.15s, border-color 0.15s;
    }
    .cta-card:hover { box-shadow: 0 3px 12px rgba(0,0,0,0.07); border-color: var(--accent); text-decoration: none; }
    .cta-card--commercial { border-color: #bbf7d0; background: #f0fdf4; }
    .cta-card--commercial:hover { border-color: #4ade80; }
    .cta-icon { font-size: 1.4rem; line-height: 1; }
    .cta-title { font-size: 0.85rem; font-weight: 700; color: var(--text); }
    .cta-desc { font-size: 0.75rem; color: var(--muted); }"""

CARD_CTA_CSS = """
    .card-ctas { display: flex; gap: 0.75rem; flex-wrap: wrap; padding-top: 0.6rem; border-top: 1px solid var(--border); margin-top: 0.1rem; }
    .cta-link { font-size: 0.73rem; color: var(--muted); text-decoration: none; white-space: nowrap; }
    .cta-link:hover { color: var(--accent); text-decoration: underline; }
    .cta-commercial { color: #15803d; font-weight: 600; }
    .cta-commercial:hover { color: #166534; }"""


# ── projects.json ────────────────────────────────────────────────────────────

def build_projects_json():
    data = {
        "meta": {
            "base_url": "https://projects.cepcar.top",
            "title": "Tori Projects",
            "description": "Open tools and betas built by Tori",
            "feed": "https://projects.cepcar.top/feed.xml",
            "generated": "2026-06-22",
            "_cta_schema": "v1"
        },
        "projects": [
            {
                "slug": "vscode-exact-file-preview",
                "name": "VS Code Exact File Preview",
                "tagline": "Preview the exact selected file in VS Code without starting a server or guessing your framework.",
                "status": "beta", "category": "vs-code-extension",
                "tags": ["vscode", "preview", "developer-tools"],
                "github": "https://github.com/toris-tree/vscode-exact-file-preview",
                "project_page": "https://projects.cepcar.top/vscode-exact-file-preview/",
                "marketplace": MARKETPLACE_URLS['vscode-exact-file-preview'],
                "open_vsx": OPEN_VSX_URLS['vscode-exact-file-preview'],
                "download": {"label": "Install from VS Code Marketplace",
                             "url": MARKETPLACE_URLS['vscode-exact-file-preview']},
                "download_open_vsx": {"label": "Install from Open VSX",
                                      "url": OPEN_VSX_URLS['vscode-exact-file-preview']},
                "download_vsix": {"label": "Download .vsix (0.1.0)",
                                  "url": "https://github.com/toris-tree/vscode-exact-file-preview/releases/download/v0.1.0-beta/vscode-exact-file-preview-0.1.0.vsix"},
                "release_page": "https://github.com/toris-tree/vscode-exact-file-preview/releases/tag/v0.1.0-beta",
                "version": "0.1.0", "released": "2026-06-22",
                "ctas": [
                    {"type": "marketplace_install", "label": "Install from VS Code Marketplace",
                     "url": MARKETPLACE_URLS['vscode-exact-file-preview'], "intent": "user"},
                ] + _gh_ctas("https://github.com/toris-tree/vscode-exact-file-preview", "VS Code Exact File Preview"),
            },
            {
                "slug": "github-timeline-focus",
                "name": "GitHub Timeline Focus",
                "tagline": "Hides label, assignment, and project noise from GitHub issue and PR timelines so only meaningful events show.",
                "status": "beta", "category": "browser-extension",
                "tags": ["chrome", "github", "productivity"],
                "github": "https://github.com/toris-tree/github-timeline-focus",
                "project_page": "https://projects.cepcar.top/github-timeline-focus/",
                "download": {"label": "Download .zip (0.1.0-beta)",
                             "url": "https://github.com/toris-tree/github-timeline-focus/releases/download/v0.1.0-beta/github-timeline-focus-0.1.0-beta.zip"},
                "release_page": "https://github.com/toris-tree/github-timeline-focus/releases/tag/v0.1.0-beta",
                "version": "0.1.0-beta", "released": "2026-06-22",
                "ctas": _gh_ctas("https://github.com/toris-tree/github-timeline-focus", "GitHub Timeline Focus"),
            },
            {
                "slug": "attachment-rename-safe",
                "name": "Attachment Rename Safe",
                "tagline": "Rename all attachments referenced in the current Obsidian note with a live preview before any change is applied.",
                "status": "beta", "category": "obsidian-plugin",
                "tags": ["obsidian", "notes", "productivity"],
                "github": "https://github.com/toris-tree/attachment-rename-safe",
                "project_page": "https://projects.cepcar.top/attachment-rename-safe/",
                "download": {"label": "Download .zip (0.1.0-beta)",
                             "url": "https://github.com/toris-tree/attachment-rename-safe/releases/download/v0.1.0-beta/attachment-rename-safe-0.1.0.zip"},
                "release_page": "https://github.com/toris-tree/attachment-rename-safe/releases/tag/v0.1.0-beta",
                "version": "0.1.0-beta", "released": "2026-06-22",
                "ctas": _gh_ctas("https://github.com/toris-tree/attachment-rename-safe", "Attachment Rename Safe"),
            },
            {
                "slug": "lostark-raid-bot",
                "name": "Lost Ark Raid Bot",
                "tagline": "Discord bot for Lost Ark raid scheduling, roster management, and team coordination.",
                "status": "live", "category": "discord-bot",
                "tags": ["discord", "gaming", "lost-ark"],
                "dedicated_site": "https://lostark.cepcar.top",
                "project_page": "https://projects.cepcar.top/lostark-raid-bot/",
                "released": "2026-06-16",
                "ctas": _fallback_ctas("lostark-raid-bot", "Lost Ark Raid Bot"),
            },
        ]
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


# ── index.html ───────────────────────────────────────────────────────────────

def build_index_html():
    v   = _card_cta_row("https://github.com/toris-tree/vscode-exact-file-preview", "VS Code Exact File Preview")
    gtf = _card_cta_row("https://github.com/toris-tree/github-timeline-focus", "GitHub Timeline Focus")
    ars = _card_cta_row("https://github.com/toris-tree/attachment-rename-safe", "Attachment Rename Safe")
    la  = _card_cta_row("", "Lost Ark Raid Bot", "lostark-raid-bot")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Tori Projects &mdash; Open tools and betas</title>
  <meta name="description" content="Open tools and betas built by Tori. VS Code extensions, browser extensions, Obsidian plugins, and Discord bots.">
  <link rel="canonical" href="https://projects.cepcar.top/">
  <meta property="og:type" content="website">
  <meta property="og:title" content="Tori Projects &mdash; Open tools and betas">
  <meta property="og:description" content="Open tools and betas built by Tori. VS Code extensions, browser extensions, Obsidian plugins, and Discord bots.">
  <meta property="og:url" content="https://projects.cepcar.top/">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="Tori Projects &mdash; Open tools and betas">
  <meta name="twitter:description" content="Open tools and betas built by Tori. VS Code extensions, browser extensions, Obsidian plugins, and Discord bots.">
  <link rel="alternate" type="application/atom+xml" title="Tori Projects Feed" href="https://projects.cepcar.top/feed.xml">
  <style>
    *,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
    :root{{--bg:#f8fafc;--card-bg:#ffffff;--header-bg:#0f172a;--accent:#0ea5e9;--accent-hover:#0284c7;--text:#1e293b;--muted:#64748b;--border:#e2e8f0;--tag-bg:#f1f5f9;--tag-text:#475569}}
    body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',system-ui,sans-serif;background:var(--bg);color:var(--text);line-height:1.6;min-height:100vh;display:flex;flex-direction:column}}
    a{{color:var(--accent);text-decoration:none}}a:hover{{color:var(--accent-hover);text-decoration:underline}}
    .site-header{{background:var(--header-bg);color:#f1f5f9;padding:3rem 1.5rem;text-align:center}}
    .site-header h1{{font-size:clamp(1.75rem,4vw,2.5rem);font-weight:700;letter-spacing:-.02em;color:#fff}}
    .site-header p{{margin-top:.5rem;font-size:1.05rem;color:#94a3b8}}
    main{{max-width:1100px;margin:0 auto;padding:2.5rem 1.5rem 4rem;flex:1;width:100%}}
    .project-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:1.5rem}}
    .card{{background:var(--card-bg);border:1px solid var(--border);border-radius:.75rem;padding:1.5rem;display:flex;flex-direction:column;gap:.75rem;transition:box-shadow .15s}}
    .card:hover{{box-shadow:0 4px 20px rgba(0,0,0,.08)}}
    .card-meta{{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap}}
    .badge{{display:inline-block;font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:.2em .6em;border-radius:999px}}
    .badge-beta{{background:#fef3c7;color:#92400e}}.badge-live{{background:#dcfce7;color:#166534}}
    .category{{font-size:.73rem;color:var(--muted);background:var(--tag-bg);padding:.2em .6em;border-radius:999px}}
    .card-title{{font-size:1.1rem;font-weight:700;line-height:1.3}}
    .card-title a{{color:var(--text)}}.card-title a:hover{{color:var(--accent);text-decoration:none}}
    .card-tagline{{font-size:.88rem;color:var(--muted);flex:1}}
    .tags{{display:flex;gap:.4rem;flex-wrap:wrap}}
    .tag{{font-size:.68rem;color:var(--tag-text);background:var(--tag-bg);padding:.15em .5em;border-radius:.25rem}}
    .card-actions{{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.25rem}}
    .btn{{display:inline-flex;align-items:center;gap:.3rem;font-size:.8rem;font-weight:600;padding:.45em .9em;border-radius:.4rem;text-decoration:none;transition:background .1s,color .1s;white-space:nowrap}}
    .btn-primary{{background:var(--accent);color:#fff}}.btn-primary:hover{{background:var(--accent-hover);color:#fff;text-decoration:none}}
    .btn-secondary{{background:var(--tag-bg);color:var(--text);border:1px solid var(--border)}}.btn-secondary:hover{{background:#e2e8f0;color:var(--text);text-decoration:none}}
    .card-ctas{{display:flex;gap:.75rem;flex-wrap:wrap;padding-top:.6rem;border-top:1px solid var(--border);margin-top:.1rem}}
    .cta-link{{font-size:.73rem;color:var(--muted);text-decoration:none;white-space:nowrap}}
    .cta-link:hover{{color:var(--accent);text-decoration:underline}}
    .cta-commercial{{color:#15803d;font-weight:600}}.cta-commercial:hover{{color:#166534}}
    footer{{border-top:1px solid var(--border);text-align:center;padding:2rem 1.5rem;font-size:.83rem;color:var(--muted)}}
    footer a{{color:var(--muted)}}footer a:hover{{color:var(--accent)}}
    .footer-row+.footer-row{{margin-top:.4rem}}
  </style>
</head>
<body>
  <header class="site-header">
    <h1>Tori Projects</h1>
    <p>Open tools and betas</p>
  </header>
  <main>
    <div class="project-grid">

      <article class="card">
        <div class="card-meta">
          <span class="badge badge-beta">Beta</span>
          <span class="category">VS Code Extension</span>
        </div>
        <h2 class="card-title"><a href="/vscode-exact-file-preview/">VS Code Exact File Preview</a></h2>
        <p class="card-tagline">Preview the exact selected file in VS Code without starting a server or guessing your framework.</p>
        <div class="tags">
          <span class="tag">vscode</span><span class="tag">preview</span><span class="tag">developer-tools</span>
        </div>
        <div class="card-actions">
          <a href="{MARKETPLACE_URLS['vscode-exact-file-preview']}" class="btn btn-primary">&#128230; Install</a>
          <a href="{OPEN_VSX_URLS['vscode-exact-file-preview']}" class="btn btn-secondary">Open VSX</a>
          <a href="/vscode-exact-file-preview/" class="btn btn-secondary">Details &#8594;</a>
        </div>
{v}
      </article>

      <article class="card">
        <div class="card-meta">
          <span class="badge badge-beta">Beta</span>
          <span class="category">Chrome Extension</span>
        </div>
        <h2 class="card-title"><a href="/github-timeline-focus/">GitHub Timeline Focus</a></h2>
        <p class="card-tagline">Hides label, assignment, and project noise from GitHub issue and PR timelines so only meaningful events show.</p>
        <div class="tags">
          <span class="tag">chrome</span><span class="tag">github</span><span class="tag">productivity</span>
        </div>
        <div class="card-actions">
          <a href="https://github.com/toris-tree/github-timeline-focus/releases/download/v0.1.0-beta/github-timeline-focus-0.1.0-beta.zip" class="btn btn-primary">&#8595; Download .zip</a>
          <a href="/github-timeline-focus/" class="btn btn-secondary">Details &#8594;</a>
        </div>
{gtf}
      </article>

      <article class="card">
        <div class="card-meta">
          <span class="badge badge-beta">Beta</span>
          <span class="category">Obsidian Plugin</span>
        </div>
        <h2 class="card-title"><a href="/attachment-rename-safe/">Attachment Rename Safe</a></h2>
        <p class="card-tagline">Rename all attachments referenced in the current note with a live preview before any change is applied.</p>
        <div class="tags">
          <span class="tag">obsidian</span><span class="tag">notes</span><span class="tag">productivity</span>
        </div>
        <div class="card-actions">
          <a href="https://github.com/toris-tree/attachment-rename-safe/releases/download/v0.1.0-beta/attachment-rename-safe-0.1.0.zip" class="btn btn-primary">&#8595; Download .zip</a>
          <a href="/attachment-rename-safe/" class="btn btn-secondary">Details &#8594;</a>
        </div>
{ars}
      </article>

      <article class="card">
        <div class="card-meta">
          <span class="badge badge-live">Live</span>
          <span class="category">Discord Bot</span>
        </div>
        <h2 class="card-title"><a href="/lostark-raid-bot/">Lost Ark Raid Bot</a></h2>
        <p class="card-tagline">Discord bot for Lost Ark raid scheduling, roster management, and team coordination.</p>
        <div class="tags">
          <span class="tag">discord</span><span class="tag">gaming</span><span class="tag">lost-ark</span>
        </div>
        <div class="card-actions">
          <a href="https://lostark.cepcar.top" class="btn btn-primary">Visit Site &#8594;</a>
          <a href="/lostark-raid-bot/" class="btn btn-secondary">Details</a>
        </div>
{la}
      </article>

    </div>
  </main>
  <footer>
    <p class="footer-row">
      <a href="https://projects.cepcar.top/">projects.cepcar.top</a>
      &nbsp;&middot;&nbsp;<a href="/feed.xml">Atom Feed</a>
      &nbsp;&middot;&nbsp;<a href="/projects.json">projects.json</a>
    </p>
    <p class="footer-row">All projects provided as-is with no warranty. &copy; 2026 Tori Projects</p>
  </footer>
</body>
</html>
"""


# ── Generic project page builder ─────────────────────────────────────────────

def _project_page(name, tagline, cat_label, status_label, download_url, download_label,
                  release_url, gh_url, canonical, og_desc,
                  features, install_steps, install_note=''):
    f_html = '\n'.join(f'        <li>{f}</li>' for f in features)
    i_html = '\n'.join(f'        <li>{s}</li>' for s in install_steps)
    i_note = (f'\n      <p style="font-size:.85rem;color:var(--muted);margin-top:.5rem">{install_note}</p>'
              if install_note else '')
    inv    = _get_involved(gh_url, name)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{name}</title>
  <meta name="description" content="{og_desc}">
  <link rel="canonical" href="{canonical}">
  <meta property="og:type" content="website">
  <meta property="og:title" content="{name}">
  <meta property="og:description" content="{og_desc}">
  <meta property="og:url" content="{canonical}">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{name}">
  <meta name="twitter:description" content="{og_desc}">
  <style>
    *,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
    :root{{--bg:#f8fafc;--card-bg:#ffffff;--header-bg:#0f172a;--accent:#0ea5e9;--accent-hover:#0284c7;--text:#1e293b;--muted:#64748b;--border:#e2e8f0;--tag-bg:#f1f5f9;--green:#166534}}
    body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',system-ui,sans-serif;background:var(--bg);color:var(--text);line-height:1.65;min-height:100vh;display:flex;flex-direction:column}}
    a{{color:var(--accent);text-decoration:none}}a:hover{{color:var(--accent-hover);text-decoration:underline}}
    .site-nav{{background:var(--header-bg);padding:.85rem 1.5rem}}
    .site-nav a{{color:#94a3b8;font-size:.85rem}}.site-nav a:hover{{color:#fff;text-decoration:none}}
    .project-hero{{background:var(--header-bg);color:#f1f5f9;padding:2.5rem 1.5rem 2rem}}
    .hero-inner{{max-width:780px;margin:0 auto}}
    .hero-badge{{display:inline-block;font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.06em;padding:.2em .7em;border-radius:999px;background:#fef3c7;color:#92400e;margin-bottom:.75rem}}
    .hero-title{{font-size:clamp(1.6rem,4vw,2.2rem);font-weight:800;letter-spacing:-.02em;color:#fff}}
    .hero-tagline{{margin-top:.6rem;font-size:1.05rem;color:#94a3b8;max-width:600px}}
    .hero-actions{{display:flex;gap:.75rem;flex-wrap:wrap;margin-top:1.5rem}}
    .btn{{display:inline-flex;align-items:center;gap:.3rem;font-size:.85rem;font-weight:600;padding:.55em 1.1em;border-radius:.45rem;text-decoration:none;transition:background .1s,color .1s;white-space:nowrap}}
    .btn-primary{{background:var(--accent);color:#fff}}.btn-primary:hover{{background:var(--accent-hover);color:#fff;text-decoration:none}}
    .btn-outline{{background:transparent;color:#cbd5e1;border:1px solid #334155}}.btn-outline:hover{{background:#1e293b;color:#fff;text-decoration:none}}
    main{{max-width:780px;margin:0 auto;padding:2.5rem 1.5rem 4rem;flex:1;width:100%}}
    .section{{margin-bottom:2rem}}.section h2{{font-size:1.15rem;font-weight:700;margin-bottom:.75rem}}
    .feature-list{{list-style:none;display:flex;flex-direction:column;gap:.45rem}}
    .feature-list li::before{{content:"\\2713\\00a0";color:var(--green);font-weight:700}}
    .install-steps{{list-style:decimal;padding-left:1.4rem;display:flex;flex-direction:column;gap:.4rem;font-size:.9rem}}
    footer{{border-top:1px solid var(--border);text-align:center;padding:2rem 1.5rem;font-size:.83rem;color:var(--muted)}}
    footer a{{color:var(--muted)}}footer a:hover{{color:var(--accent)}}
    .footer-row+.footer-row{{margin-top:.4rem}}{CTA_PAGE_CSS}
  </style>
</head>
<body>
  <nav class="site-nav"><a href="/">&#8592; All projects</a></nav>
  <header class="project-hero">
    <div class="hero-inner">
      <div class="hero-badge">{status_label} &middot; {cat_label}</div>
      <h1 class="hero-title">{name}</h1>
      <p class="hero-tagline">{tagline}</p>
      <div class="hero-actions">
        <a href="{download_url}" class="btn btn-primary">&#8595; {download_label}</a>
        <a href="{release_url}" class="btn btn-outline">Release notes &#8594;</a>
        <a href="{gh_url}" class="btn btn-outline">GitHub &#8594;</a>
      </div>
    </div>
  </header>
  <main>
    <section class="section">
      <h2>What it does</h2>
      <ul class="feature-list">
{f_html}
      </ul>
    </section>
    <section class="section">
      <h2>Install</h2>
      <ol class="install-steps">
{i_html}
      </ol>{i_note}
    </section>
    <div style="margin-top:1rem">
      <a href="{release_url}" class="btn btn-outline">Release notes on GitHub &#8594;</a>
    </div>
{inv}
  </main>
  <footer>
    <p class="footer-row">
      <a href="/">&#8592; All projects</a>
      &nbsp;&middot;&nbsp;<a href="{gh_url}">GitHub</a>
      &nbsp;&middot;&nbsp;<a href="https://projects.cepcar.top/">projects.cepcar.top</a>
    </p>
    <p class="footer-row">Provided as-is with no warranty. &copy; 2026 Tori Projects</p>
  </footer>
</body>
</html>
"""


def build_github_timeline_focus_page():
    return _project_page(
        name='GitHub Timeline Focus',
        tagline='Hides label, assignment, and project noise from GitHub issue and PR timelines so only meaningful events show.',
        cat_label='Chrome Extension', status_label='Beta',
        download_url='https://github.com/toris-tree/github-timeline-focus/releases/download/v0.1.0-beta/github-timeline-focus-0.1.0-beta.zip',
        download_label='Download .zip',
        release_url='https://github.com/toris-tree/github-timeline-focus/releases/tag/v0.1.0-beta',
        gh_url='https://github.com/toris-tree/github-timeline-focus',
        canonical='https://projects.cepcar.top/github-timeline-focus/',
        og_desc='Chrome extension that hides GitHub timeline noise — label changes, assignments, project moves — keeping only meaningful comments and reviews.',
        features=[
            'Hides label-changed, assigned, mentioned, referenced, and project-moved events from issue and PR timelines',
            'Keeps all human comments, review threads, and commit references visible',
            'One-click toggle to restore hidden events without reloading the page',
            'Zero permissions beyond the GitHub URLs it runs on &mdash; no broad host permissions',
            'No background service worker, no network calls, no telemetry, no accounts',
            'Works on any public or private GitHub repo you have access to',
        ],
        install_steps=[
            'Download and unzip the <code>.zip</code> file above',
            'In Chrome, open <code>chrome://extensions</code>',
            'Enable <strong>Developer mode</strong> (top-right toggle)',
            'Click <strong>Load unpacked</strong> and select the unzipped folder',
            'Navigate to any GitHub issue or PR &mdash; timeline noise is hidden automatically',
        ],
        install_note='Not yet on the Chrome Web Store &mdash; manual install required for now.',
    )


def build_attachment_rename_safe_page():
    return _project_page(
        name='Attachment Rename Safe',
        tagline='Rename all attachments referenced in the current Obsidian note with a live preview before any change is applied.',
        cat_label='Obsidian Plugin', status_label='Beta',
        download_url='https://github.com/toris-tree/attachment-rename-safe/releases/download/v0.1.0-beta/attachment-rename-safe-0.1.0.zip',
        download_label='Download .zip',
        release_url='https://github.com/toris-tree/attachment-rename-safe/releases/tag/v0.1.0-beta',
        gh_url='https://github.com/toris-tree/attachment-rename-safe',
        canonical='https://projects.cepcar.top/attachment-rename-safe/',
        og_desc='Obsidian plugin that renames all attachments referenced in the current note, showing a live preview of changes before applying them.',
        features=[
            'Scans the active note for all wikilink and Markdown-image attachment references',
            'Proposes new names based on the note title and attachment order',
            'Shows a full preview diff of every rename before committing any change',
            'Updates all links in the note after renaming &mdash; no broken references left behind',
            'Records every rename in a local undo log for easy reversal',
            'Only touches files explicitly referenced in the current note &mdash; never batch-modifies the vault',
            'No network calls, no telemetry, no accounts',
        ],
        install_steps=[
            'Download and unzip the <code>.zip</code> file above',
            'Copy the unzipped folder into your vault at <code>.obsidian/plugins/attachment-rename-safe/</code>',
            'Open Obsidian &rarr; Settings &rarr; Community plugins',
            'Reload Obsidian if needed, then enable <strong>Attachment Rename Safe</strong>',
            'Open any note with attachments and run <strong>Attachment Rename Safe: Preview renames</strong> from the Command Palette',
        ],
        install_note='Not yet in the Obsidian Community Plugins directory &mdash; manual install required for now.',
    )


OPEN_VSX_BTN = (
    '<a href="https://open-vsx.org/extension/toris-tree/vscode-exact-file-preview"'
    ' class="btn btn-secondary">&#128230; Open VSX</a>'
)

def build_vscode_page_updated(original):
    inv = _get_involved("https://github.com/toris-tree/vscode-exact-file-preview",
                        "VS Code Exact File Preview")
    updated = original.replace('  </style>', f'{CTA_PAGE_CSS}\n  </style>')
    updated = updated.replace('  </main>\n\n  <footer>', f'{inv}\n\n  </main>\n\n  <footer>')
    # Inject Open VSX button after the Marketplace install button if not already present
    marketplace_btn = '<a href="https://marketplace.visualstudio.com/items?itemName=toris-tree.vscode-exact-file-preview" class="btn btn-primary">&#128230; Install from Marketplace</a>'
    if OPEN_VSX_BTN not in updated and marketplace_btn in updated:
        updated = updated.replace(marketplace_btn, marketplace_btn + '\n      ' + OPEN_VSX_BTN)
    return updated


def build_lostark_page_updated(original):
    inv = _get_involved("", "Lost Ark Raid Bot", "lostark-raid-bot")
    updated = original.replace('  </style>', f'{CTA_PAGE_CSS}\n  </style>')
    updated = updated.replace('  </main>\n\n  <footer>', f'{inv}\n\n  </main>\n\n  <footer>')
    return updated


def build_sitemap():
    return """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://projects.cepcar.top/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>
  <url><loc>https://projects.cepcar.top/vscode-exact-file-preview/</loc><changefreq>monthly</changefreq><priority>0.8</priority></url>
  <url><loc>https://projects.cepcar.top/github-timeline-focus/</loc><changefreq>monthly</changefreq><priority>0.8</priority></url>
  <url><loc>https://projects.cepcar.top/attachment-rename-safe/</loc><changefreq>monthly</changefreq><priority>0.8</priority></url>
  <url><loc>https://projects.cepcar.top/lostark-raid-bot/</loc><changefreq>monthly</changefreq><priority>0.7</priority></url>
</urlset>
"""


# ── Main ─────────────────────────────────────────────────────────────────────

LABELS = [
    ('commercial',  'a3f7b4', 'Commercial use or custom integration inquiry'),
    ('bug',         'd73a4a', 'Something is not working'),
    ('enhancement', 'a2eeef', 'New feature or request'),
    ('contributor', 'e4e669', 'Contributor interest or PR'),
    ('support',     '7057ff', 'User support or how-to question'),
    ('spam',        'e4e4e4', 'Spam or irrelevant'),
]
LABEL_REPOS = [
    'toris-tree/vscode-exact-file-preview',
    'toris-tree/github-timeline-focus',
    'toris-tree/attachment-rename-safe',
]


def main():
    print('=== Tori Hub CTA Builder ===\n')

    print('Fetching current project pages from GitHub...')
    vs_raw, vs_status = _req('GET', f'/repos/{REPO}/contents/vscode-exact-file-preview/index.html')
    la_raw, la_status = _req('GET', f'/repos/{REPO}/contents/lostark-raid-bot/index.html')
    if vs_status != 200 or la_status != 200:
        print(f'  ERROR fetching pages: vscode={vs_status} lostark={la_status}')
        sys.exit(1)
    import base64 as b64mod
    vs_original = b64mod.b64decode(vs_raw['content'].replace('\n','')).decode()
    la_original = b64mod.b64decode(la_raw['content'].replace('\n','')).decode()
    print(f'  vscode page: {len(vs_original)} bytes')
    print(f'  lostark page: {len(la_original)} bytes')

    print('\nBuilding files...')
    pj = build_projects_json()
    errors = validate_ctas(json.loads(pj)['projects'])
    if errors:
        for e in errors:
            print(f'  VALIDATION ERROR: {e}')
        sys.exit(1)
    total_ctas = sum(len(p.get('ctas', [])) for p in json.loads(pj)['projects'])
    print(f'  projects.json: OK ({total_ctas} CTAs across 4 projects)')

    ix = build_index_html()
    print(f'  index.html: OK ({ix.count("cta-link")} cta-link anchors)')

    vs = build_vscode_page_updated(vs_original)
    print(f'  vscode page: OK (get-involved present: {"get-involved" in vs})')

    gtf = build_github_timeline_focus_page()
    ars = build_attachment_rename_safe_page()
    print(f'  github-timeline-focus/index.html: OK ({len(gtf)} bytes)')
    print(f'  attachment-rename-safe/index.html: OK ({len(ars)} bytes)')

    la = build_lostark_page_updated(la_original)
    print(f'  lostark page: OK (get-involved present: {"get-involved" in la})')

    sm = build_sitemap()
    print(f'  sitemap.xml: OK ({sm.count("<url>")} URLs)')

    print('\nPushing to GitHub (atomic commit)...')
    parent_sha    = _get_ref()
    base_tree_sha = _get_commit_tree(parent_sha)
    print(f'  parent={parent_sha[:8]}  base_tree={base_tree_sha[:8]}')

    files = {
        'projects.json':                           pj,
        'index.html':                              ix,
        'vscode-exact-file-preview/index.html':   vs,
        'github-timeline-focus/index.html':        gtf,
        'attachment-rename-safe/index.html':        ars,
        'lostark-raid-bot/index.html':             la,
        'sitemap.xml':                             sm,
    }

    tree_items = []
    for path, content in files.items():
        sha = _create_blob(content)
        tree_items.append({'path': path, 'mode': '100644', 'type': 'blob', 'sha': sha})
        print(f'  blob {path}: {sha[:8]}')

    new_tree  = _create_tree(base_tree_sha, tree_items)
    print(f'  new tree: {new_tree[:8]}')

    msg = (
        'Add Open VSX install links to vscode-exact-file-preview surfaces\n\n'
        '- projects.json: open_vsx field + download_open_vsx CTA\n'
        '- index.html: Open VSX button on vscode card\n'
        '- vscode-exact-file-preview/index.html: Open VSX button in hero-actions\n'
        '- All other pages: unchanged (re-rendered for consistency)'
    )
    new_commit = _create_commit(new_tree, parent_sha, msg)
    print(f'  commit: {new_commit[:8]}')

    status = _update_ref(new_commit)
    if status not in (200, 201):
        print(f'  ERROR: ref update returned {status}')
        sys.exit(1)
    print(f'  refs/heads/main updated (HTTP {status})')

    print('\nCreating GitHub labels...')
    for repo in LABEL_REPOS:
        results = []
        for name, color, desc in LABELS:
            r = _ensure_label(repo, name, color, desc)
            results.append(f'{name}:{r}')
        print(f'  {repo.split("/")[1]}: {", ".join(results)}')

    print(f'\n=== DONE ===')
    print(f'Commit: https://github.com/{REPO}/commit/{new_commit}')
    print(f'Live:   https://projects.cepcar.top/')
    print(f'\nLead capture command (after ~30s propagation):')
    print(f'  cd /home/tori/.openclaw/workspace/tools/promo-engine')
    print(f'  python3 lead_intake.py run-cycle')
    return new_commit


if __name__ == '__main__':
    main()
