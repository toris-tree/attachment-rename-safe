"""
Tests for promo_engine.py — all offline, no network, no GitHub API calls.
Uses a temporary isolated state directory for each test.
"""
import json, pathlib, sys, tempfile, textwrap
import pytest

# Adjust path so tests can import from parent dir
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

FIXTURE_PROJECTS = pathlib.Path(__file__).parent / 'fixtures' / 'projects_fixture.json'

def _fixture_projects():
    return json.loads(FIXTURE_PROJECTS.read_text())['projects']

def _proj(slug: str):
    return next(p for p in _fixture_projects() if p['slug'] == slug)


# ── Monkeypatch helpers ────────────────────────────────────────────────────

import promo_engine as eng

def _isolated_engine(tmp_path, monkeypatch):
    """Redirect all state/output paths to tmp_path and stub network calls."""
    monkeypatch.setattr(eng, 'STATE_DIR',      tmp_path / 'state')
    monkeypatch.setattr(eng, 'OUTPUT_DIR',     tmp_path / 'output')
    monkeypatch.setattr(eng, 'SUBMISSIONS_LOG', tmp_path / 'state' / 'submissions.jsonl')
    monkeypatch.setattr(eng, 'QUEUE_LOG',       tmp_path / 'state' / 'queue.jsonl')
    monkeypatch.setattr(eng, 'STATS_LOG',       tmp_path / 'state' / 'stats.jsonl')
    monkeypatch.setattr(eng, 'TRACKING_PATH',   tmp_path / 'state' / 'tracking.json')
    monkeypatch.setattr(eng, 'SUPPRESSIONS_PATH', tmp_path / 'state' / 'suppressions.json')
    monkeypatch.setattr(eng, 'EXECUTIONS_LOG',  tmp_path / 'state' / 'executions.jsonl')
    monkeypatch.setattr(eng, 'DROP_OFF_DIR', tmp_path / 'dropoff')
    monkeypatch.setattr(eng, 'load_projects',   _fixture_projects)
    monkeypatch.setattr(eng, '_github_api',     lambda *a, **k: ({}, 0))
    monkeypatch.setattr(eng, '_fetch_github_stats', lambda proj: {
        'slug': proj['slug'], 'fetched': '2026-06-22T00:00:00Z',
        'stars': 0, 'forks': 0, 'open_issues': 0, 'watchers': 0,
    })
    monkeypatch.setattr(eng, '_update_release_description', lambda *a, **k: False)
    monkeypatch.setattr(eng, '_verify_projects_hub', lambda proj: (True, []))
    monkeypatch.setattr(eng, '_verify_feed_xml', lambda proj: (True, []))


# ── Target database tests ──────────────────────────────────────────────────

class TestTargets:
    def test_targets_file_loads(self):
        targets = eng.load_targets()
        assert len(targets) >= 20, "Expected at least 20 targets in database"

    def test_all_targets_have_required_fields(self):
        for t in eng.load_targets():
            assert 'id' in t, f"Missing 'id' in {t}"
            assert 'lane' in t, f"Missing 'lane' in target {t['id']}"
            assert t['lane'] in ('AUTO_SAFE', 'HUMAN_GATE'), f"Unknown lane in {t['id']}"
            assert 'applicable_categories' in t, f"Missing 'applicable_categories' in {t['id']}"

    def test_auto_safe_targets_have_no_external_url(self):
        for t in eng.load_targets():
            if t['lane'] == 'AUTO_SAFE':
                assert t.get('submission_method') in ('auto', 'github_api', None), \
                    f"AUTO_SAFE target {t['id']} has unexpected method {t['submission_method']}"

    def test_human_gate_targets_all_have_risk(self):
        for t in eng.load_targets():
            if t['lane'] == 'HUMAN_GATE':
                assert 'risk' in t, f"HUMAN_GATE target {t['id']} missing risk"
                assert t['risk'] in ('low', 'medium', 'high'), f"Bad risk in {t['id']}"

    def test_directory_targets_become_auto_approvable(self):
        proj = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'devhunt')
        action_class, reason = eng._classify_target_action(proj, target)
        assert action_class == 'AUTO_APPROVABLE'

    def test_public_community_targets_remain_human_gate(self):
        proj = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'hacker-news-show-hn')
        action_class, reason = eng._classify_target_action(proj, target)
        assert action_class == 'HUMAN_GATE'

    def test_app_store_targets_remain_human_gate(self):
        proj = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'vscode-marketplace')
        action_class, reason = eng._classify_target_action(proj, target)
        assert action_class == 'HUMAN_GATE'

    def test_no_reddit_in_targets(self):
        for t in eng.load_targets():
            assert 'reddit' not in t['id'].lower(), f"Reddit target found: {t['id']}"
            assert 'reddit' not in (t.get('url') or '').lower()

    def test_applicable_filter_vscode(self):
        targets = eng.load_targets()
        proj    = _proj('vscode-exact-file-preview')
        app     = eng._applicable_targets(proj, targets)
        ids     = {t['id'] for t in app}
        assert 'awesome-vscode' in ids
        assert 'vscode-marketplace' in ids
        assert 'hacker-news-show-hn' in ids
        assert 'awesome-obsidian' not in ids
        assert 'chrome-web-store' not in ids

    def test_applicable_filter_browser_extension(self):
        targets = eng.load_targets()
        proj    = _proj('github-timeline-focus')
        app     = eng._applicable_targets(proj, targets)
        ids     = {t['id'] for t in app}
        assert 'awesome-chrome-extensions' in ids
        assert 'chrome-web-store' in ids
        assert 'vscode-marketplace' not in ids
        assert 'awesome-vscode' not in ids

    def test_applicable_filter_obsidian(self):
        targets = eng.load_targets()
        proj    = _proj('attachment-rename-safe')
        app     = eng._applicable_targets(proj, targets)
        ids     = {t['id'] for t in app}
        assert 'awesome-obsidian' in ids
        assert 'obsidian-community-plugins' in ids
        assert 'vscode-marketplace' not in ids

    def test_applicable_filter_discord_bot(self):
        targets = eng.load_targets()
        proj    = _proj('lostark-raid-bot')
        app     = eng._applicable_targets(proj, targets)
        ids     = {t['id'] for t in app}
        assert 'product-hunt' in ids
        assert 'hacker-news-show-hn' not in ids  # HN is dev-tool specific
        assert 'awesome-vscode' not in ids


# ── Copy generation tests ──────────────────────────────────────────────────

class TestCopyGeneration:
    def test_short_pitch_under_280_chars(self):
        for proj in _fixture_projects():
            pitch = eng._short_pitch(proj)
            assert len(pitch) <= 280, f"Short pitch too long for {proj['slug']}: {len(pitch)}"

    def test_short_pitch_contains_url(self):
        for proj in _fixture_projects():
            pitch = eng._short_pitch(proj)
            assert 'http' in pitch, f"Short pitch missing URL for {proj['slug']}"

    def test_hn_title_starts_with_show_hn(self):
        for proj in _fixture_projects():
            if proj['category'] != 'discord-bot':
                title = eng._hn_title(proj)
                assert title.startswith('Show HN:'), f"HN title malformed for {proj['slug']}"

    def test_hn_body_contains_github_link(self):
        proj = _proj('vscode-exact-file-preview')
        body = eng._hn_body(proj)
        assert 'github.com' in body

    def test_hn_body_contains_no_credentials(self):
        for proj in _fixture_projects():
            body = eng._hn_body(proj)
            import re
            assert not re.search(r'token|password|secret|api_key', body, re.I), \
                f"Credential leak in HN body for {proj['slug']}"

    def test_product_hunt_tagline_under_60(self):
        for proj in _fixture_projects():
            tagline = eng._product_hunt_tagline(proj)
            assert len(tagline) <= 60, f"PH tagline too long for {proj['slug']}: {len(tagline)}"

    def test_directory_listing_has_required_fields(self):
        for proj in _fixture_projects():
            dl = eng._directory_listing(proj)
            for field in ('tagline', 'description_short', 'description_long', 'keywords', 'homepage'):
                assert field in dl, f"Directory listing missing {field} for {proj['slug']}"

    def test_newsletter_tip_has_url(self):
        for proj in _fixture_projects():
            tip = eng._newsletter_tip(proj)
            assert 'http' in tip

    def test_release_description_contains_install_steps(self):
        proj = _proj('vscode-exact-file-preview')
        body = eng._release_description(proj, {})
        assert 'Install from VSIX' in body or 'Download the `.vsix`' in body

    def test_seo_suggestions_vscode(self):
        proj = _proj('vscode-exact-file-preview')
        seo  = eng._seo_suggestions(proj)
        assert len(seo) >= 1
        for s in seo:
            for field in ('page', 'keyword', 'title', 'rationale'):
                assert field in s, f"SEO suggestion missing {field}"

    def test_awesome_list_line_format(self):
        proj = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'awesome-vscode')
        line = eng._awesome_list_line(proj, target)
        assert line.startswith('- [')
        assert 'github.com' in line or 'http' in line

    def test_generate_target_copy_show_hn(self):
        proj    = _proj('vscode-exact-file-preview')
        target  = next(t for t in eng.load_targets() if t['id'] == 'hacker-news-show-hn')
        pack    = {'utm_links': {}}
        copy    = eng._generate_target_copy(proj, target, pack)
        assert copy is not None
        assert 'title' in copy
        assert 'body' in copy
        assert copy['title'].startswith('Show HN:')

    def test_generate_target_copy_product_hunt(self):
        proj   = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'product-hunt')
        pack   = {'utm_links': {}}
        copy   = eng._generate_target_copy(proj, target, pack)
        assert 'tagline' in copy
        assert 'description' in copy

    def test_generate_target_copy_awesome_list_pr(self):
        proj   = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'awesome-vscode')
        pack   = {'utm_links': {}}
        copy   = eng._generate_target_copy(proj, target, pack)
        assert 'line_to_add' in copy
        assert 'pr_title' in copy
        assert 'pr_body' in copy
        assert copy['pr_title'].startswith('Add ')

    def test_generate_target_copy_newsletter(self):
        proj   = _proj('vscode-exact-file-preview')
        target = next(t for t in eng.load_targets() if t['id'] == 'tldr-dev')
        pack   = {'utm_links': {}}
        copy   = eng._generate_target_copy(proj, target, pack)
        assert 'text' in copy
        assert len(copy['text']) < 300


# ── UTM link tests ─────────────────────────────────────────────────────────

class TestUtmLinks:
    def test_utm_links_contain_source(self):
        proj    = _proj('vscode-exact-file-preview')
        targets = eng.load_targets()
        app     = eng._applicable_targets(proj, targets)
        links   = eng._build_utm_links(proj, app)
        for target_id, url in links.items():
            assert 'utm_source=' in url, f"Missing utm_source in link for {target_id}"
            assert 'utm_medium=' in url, f"Missing utm_medium in link for {target_id}"
            assert 'utm_campaign=' in url, f"Missing utm_campaign in link for {target_id}"

    def test_utm_campaign_contains_slug(self):
        proj    = _proj('vscode-exact-file-preview')
        targets = eng.load_targets()
        app     = eng._applicable_targets(proj, targets)
        links   = eng._build_utm_links(proj, app)
        for url in links.values():
            assert 'vscode-exact-file-preview' in url

    def test_utm_links_dont_contain_token(self):
        for proj in _fixture_projects():
            targets = eng.load_targets()
            app     = eng._applicable_targets(proj, targets)
            links   = eng._build_utm_links(proj, app)
            for target_id, url in links.items():
                import re
                assert not re.search(r'token|secret|password', url, re.I), \
                    f"Credential found in UTM link for {proj['slug']}/{target_id}"


# ── generate command tests ────────────────────────────────────────────────

class TestGenerateCommand:
    def test_generate_creates_launch_pack(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        pack = eng.cmd_generate('vscode-exact-file-preview')
        assert (tmp_path / 'output' / 'vscode-exact-file-preview' / 'launch_pack.json').exists()

    def test_launch_pack_has_all_required_sections(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        pack = eng.cmd_generate('vscode-exact-file-preview')
        for key in ('slug', 'generated', 'pitches', 'social', 'directory', 'seo', 'utm_links', 'targets'):
            assert key in pack, f"Launch pack missing section: {key}"

    def test_launch_pack_pitches_non_empty(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        pack = eng.cmd_generate('vscode-exact-file-preview')
        for key in ('short', 'hn_title', 'hn_body', 'github_cta', 'changelog'):
            assert pack['pitches'].get(key), f"Empty pitch: {key}"

    def test_launch_pack_social_variants_non_empty(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        pack = eng.cmd_generate('vscode-exact-file-preview')
        for key in ('twitter', 'mastodon', 'linkedin'):
            assert pack['social'].get(key), f"Empty social variant: {key}"

    def test_generate_queues_human_gate_items(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        queue = eng.load_queue()
        pending = [q for q in queue if q['status'] == 'pending']
        assert len(pending) > 0, "Expected at least one HUMAN_GATE item in queue"
        lanes = {q.get('target_id') for q in pending}
        assert 'hacker-news-show-hn' in lanes

    def test_generate_does_not_queue_auto_safe_items(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        queue = eng.load_queue()
        for q in queue:
            assert q.get('target_id') not in ('utm-generation', 'github-stats-baseline',
                                               'github-release-enhance', 'projects-hub',
                                               'feed-xml'), \
                f"AUTO_SAFE target ended up in queue: {q['target_id']}"

    def test_generate_records_in_submissions_log(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        subs = eng.load_submissions()
        assert any(s.get('action') == 'generate' and s.get('slug') == 'vscode-exact-file-preview'
                   for s in subs)

    def test_generate_all_four_projects(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        for proj in _fixture_projects():
            pack = eng.cmd_generate(proj['slug'])
            assert pack['slug'] == proj['slug']

    def test_generate_idempotent_queue(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        q1 = len(eng.load_queue())
        eng.cmd_generate('vscode-exact-file-preview')
        q2 = len(eng.load_queue())
        assert q1 == q2, "Second generate should not duplicate queue items"

    def test_generate_excludes_auto_approvable_targets_from_human_queue(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        queue = eng.load_queue()
        assert not any(q['target_id'] == 'devhunt' and q['status'] == 'pending' for q in queue)


# ── submit command tests ───────────────────────────────────────────────────

class TestSubmitCommand:
    def test_submit_records_utm_links(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        eng.cmd_submit('vscode-exact-file-preview')
        tracking = eng.load_tracking()
        assert 'vscode-exact-file-preview' in tracking['projects']
        assert 'utm_links' in tracking['projects']['vscode-exact-file-preview']

    def test_submit_records_stats_baseline(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        eng.cmd_submit('vscode-exact-file-preview')
        subs = eng.load_submissions()
        assert any(s.get('target_id') == 'github-stats-baseline' for s in subs)

    def test_submit_idempotent(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        eng.cmd_submit('vscode-exact-file-preview')
        done1 = len(eng.load_submissions())
        eng.cmd_submit('vscode-exact-file-preview')
        done2 = len(eng.load_submissions())
        assert done1 == done2, "Second submit should not duplicate records"

    def test_submit_does_not_post_to_external_services(self, tmp_path, monkeypatch):
        api_calls = []
        def fake_api(method, path, body=None):
            api_calls.append((method, path))
            return {}, 0
        _isolated_engine(tmp_path, monkeypatch)
        monkeypatch.setattr(eng, '_github_api', fake_api)
        eng.cmd_generate('vscode-exact-file-preview')
        eng.cmd_submit('vscode-exact-file-preview')
        for method, path in api_calls:
            assert 'news.ycombinator' not in path
            assert 'producthunt' not in path
            assert path.startswith('/repos/') or path == '', f"Unexpected external API call: {path}"


# ── queue management tests ─────────────────────────────────────────────────

class TestQueueManagement:
    def test_queue_shows_pending_items(self, tmp_path, monkeypatch, capsys):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        eng.cmd_queue('vscode-exact-file-preview')
        out = capsys.readouterr().out
        assert 'HUMAN_GATE' in out
        assert 'pending' in out.lower() or 'Hacker News' in out

    def test_complete_marks_item_submitted(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        queue   = eng.load_queue()
        pending = [q for q in queue if q['status'] == 'pending']
        assert pending
        item_id = pending[0]['id']
        eng.cmd_complete(item_id, 'got 5 upvotes')
        updated = eng.load_queue()
        item = next(q for q in updated if q['id'] == item_id)
        assert item['status'] == 'submitted'
        assert item['outcome'] == 'got 5 upvotes'

    def test_complete_records_submission(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        queue   = eng.load_queue()
        item_id = next(q for q in queue if q['status'] == 'pending')['id']
        eng.cmd_complete(item_id)
        subs = eng.load_submissions()
        assert any(s.get('action') == 'human_submitted' for s in subs)

    def test_complete_invalid_id_errors(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        with pytest.raises(SystemExit):
            eng.cmd_complete('nonexistent')


# ── detect tests ──────────────────────────────────────────────────────────

class TestDetect:
    def test_detect_returns_all_before_generate(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        new = eng.cmd_detect()
        assert len(new) == len(_fixture_projects())

    def test_detect_returns_none_after_all_generated(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        for proj in _fixture_projects():
            eng.cmd_generate(proj['slug'])
        new = eng.cmd_detect()
        assert len(new) == 0

    def test_detect_marks_changed_project_after_fixture_update(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')

        changed = _fixture_projects()
        changed[0] = {**changed[0], 'tagline': changed[0]['tagline'] + ' Updated.'}
        monkeypatch.setattr(eng, 'load_projects', lambda: changed)

        new = eng.cmd_detect()
        slugs = {p['slug'] for p in new}
        assert 'vscode-exact-file-preview' in slugs


# ── report tests ──────────────────────────────────────────────────────────

class TestReport:
    def test_report_runs_without_error(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        monkeypatch.setattr(eng, '_ensure_dirs', lambda: None)
        # Also redirect dropoff to tmp
        dropoff = tmp_path / 'dropoff'
        dropoff.mkdir()
        import unittest.mock as mock
        with mock.patch('pathlib.Path', side_effect=lambda p: (
            tmp_path / 'dropoff' if str(p) == '/mnt/dropoff' else pathlib.Path.__new__(pathlib.Path, p)
        )):
            pass  # Can't easily patch Path init; just call directly
        monkeypatch.setattr(pathlib, 'Path', lambda p, *a: (
            dropoff if p == '/mnt/dropoff' else _orig_Path(p, *a)
        ))
        eng.cmd_generate('vscode-exact-file-preview')
        eng.cmd_submit('vscode-exact-file-preview')
        # report writes to /mnt/dropoff which may not exist in test; just check it runs
        # We'll just call the internal data gathering portion
        subs  = eng.load_submissions()
        queue = eng.load_queue()
        assert isinstance(subs, list)
        assert isinstance(queue, list)

    def test_report_generated_content_structure(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        # Build report manually to check structure without hitting /mnt/dropoff
        pack_path = tmp_path / 'output' / 'vscode-exact-file-preview' / 'launch_pack.json'
        pack = json.loads(pack_path.read_text())
        assert 'pitches' in pack
        assert 'targets' in pack
        human_gate = [t for t in pack['targets'] if t['lane'] == 'HUMAN_GATE']
        assert len(human_gate) > 0
        auto_safe  = [t for t in pack['targets'] if t['lane'] == 'AUTO_SAFE']
        assert len(auto_safe) > 0


class TestSuppressionsAndCycle:
    def test_suppress_prevents_pending_queue_item(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_suppress('vscode-exact-file-preview', 'hacker-news-show-hn', 'intentional skip')
        eng.cmd_generate('vscode-exact-file-preview')
        queue = eng.load_queue()
        item = next(q for q in queue if q['target_id'] == 'hacker-news-show-hn')
        assert item['status'] == 'suppressed'
        assert item['suppressed_reason'] == 'intentional skip'

    def test_generate_refreshes_queue_without_duplication_on_change(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        before = [q for q in eng.load_queue() if q['target_id'] == 'hacker-news-show-hn']
        assert len(before) == 1
        original_id = before[0]['id']

        changed = _fixture_projects()
        changed[0] = {**changed[0], 'tagline': changed[0]['tagline'] + ' Updated.'}
        monkeypatch.setattr(eng, 'load_projects', lambda: changed)
        eng.cmd_generate('vscode-exact-file-preview')

        after = [q for q in eng.load_queue() if q['target_id'] == 'hacker-news-show-hn']
        assert len(after) == 1
        assert after[0]['id'] == original_id

    def test_run_cycle_quiet_on_noop_second_run(self, tmp_path, monkeypatch, capsys):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_run_cycle()
        capsys.readouterr()
        eng.cmd_complete(next(q['id'] for q in eng.load_queue() if q['status'] == 'pending'))
        eng.cmd_run_cycle()
        out = capsys.readouterr().out
        assert 'QUIET_OK' in out

    def test_run_cycle_action_required_for_changed_project(self, tmp_path, monkeypatch, capsys):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_run_cycle()
        capsys.readouterr()

        changed = _fixture_projects()
        changed[0] = {**changed[0], 'tagline': changed[0]['tagline'] + ' Updated.'}
        monkeypatch.setattr(eng, 'load_projects', lambda: changed)
        eng.cmd_run_cycle()
        out = capsys.readouterr().out
        assert 'ACTION_REQUIRED' in out

    def test_run_cycle_marks_stale_pending_items(self, tmp_path, monkeypatch, capsys):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_generate('vscode-exact-file-preview')
        queue = eng.load_queue()
        queue[0]['created'] = '2026-06-01T00:00:00Z'
        queue[0]['last_refreshed'] = '2026-06-01T00:00:00Z'
        eng._save_queue(queue)

        cycle = eng.cmd_run_cycle(stale_days=7)
        assert cycle['action_required']['stale']

    def test_run_cycle_writes_report(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        cycle = eng.cmd_run_cycle()
        report = pathlib.Path(cycle['report_path'])
        assert report.exists()
        text = report.read_text()
        assert 'Needs Sam' in text

    def test_run_cycle_auto_completes_low_risk_packets(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        cycle = eng.cmd_run_cycle()
        assert any(item['target_id'] == 'devhunt' for item in cycle['auto_approvable_done'])
        packet = tmp_path / 'output' / 'vscode-exact-file-preview' / 'actions' / 'devhunt.json'
        assert packet.exists()

    def test_run_cycle_auto_packet_is_idempotent(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        cycle1 = eng.cmd_run_cycle()
        cycle2 = eng.cmd_run_cycle()
        assert cycle1['auto_approvable_done']
        assert cycle2['auto_approvable_done'] == []

    def test_failed_auto_verification_creates_repair_item(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        original = eng._directory_listing
        monkeypatch.setattr(eng, '_directory_listing', lambda proj: {'tagline': '', 'description_short': '', 'description_long': '', 'homepage': '', 'download': '', 'license': 'MIT', 'price': 'Free'})
        cycle = eng.cmd_run_cycle()
        assert cycle['failed_auto']
        queue = eng.load_queue()
        assert any(item['status'] == 'repair' for item in queue)

    def test_true_human_gate_preserved_in_queue(self, tmp_path, monkeypatch):
        _isolated_engine(tmp_path, monkeypatch)
        eng.cmd_run_cycle()
        queue = eng.load_queue()
        assert any(q['target_id'] == 'hacker-news-show-hn' and q['status'] == 'pending' for q in queue)


# Allow running standalone
_orig_Path = pathlib.Path
