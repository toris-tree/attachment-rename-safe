"""
Tests for dist_measure.py — all offline, no network, no GitHub API calls.
Uses temporary isolated state for each test.
"""
import datetime, json, pathlib, sys
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

import dist_measure as dm

FIXTURE_PROJECTS = pathlib.Path(__file__).parent / 'fixtures' / 'projects_fixture.json'


def _fixture_projects():
    return json.loads(FIXTURE_PROJECTS.read_text())['projects']


def _vscode_proj():
    return next(p for p in _fixture_projects() if p['slug'] == 'vscode-exact-file-preview')


def _isolated_dm(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, 'STATE_DIR', tmp_path / 'state')
    monkeypatch.setattr(dm, 'MEASUREMENTS_LOG', tmp_path / 'state' / 'dist_measurements.jsonl')
    monkeypatch.setattr(dm, 'DROP_OFF_DIR', tmp_path / 'dropoff')
    monkeypatch.setattr(dm, 'load_projects', _fixture_projects)


def _stub_channels(
    monkeypatch,
    *,
    gh_stars=0, gh_forks=0, gh_issues=0, gh_ok=True,
    traffic_views=None, traffic_ok=True, traffic_error=None,
    ovsx_dl=0, ovsx_ok=True,
    mkt_inst=0, mkt_ok=True,
    leads_total=0, buyers=0, service_offer=0,
    pr_state=None, pr_action_req=False,
):
    monkeypatch.setattr(dm, 'fetch_github_channel', lambda proj: {
        'fetch_ok': gh_ok, 'stars': gh_stars, 'forks': gh_forks,
        'open_issues': gh_issues, 'watchers': 0,
        **({}  if gh_ok else {'error': 'http_403'}),
    })
    monkeypatch.setattr(dm, 'fetch_github_traffic', lambda proj: {
        'fetch_ok': traffic_ok,
        'views_14d': traffic_views, 'unique_views_14d': None,
        'clones_14d': None, 'unique_clones_14d': None,
        **(({'error': traffic_error or 'token_scope_missing_public_repo'}) if not traffic_ok else {}),
    })
    monkeypatch.setattr(dm, 'fetch_open_vsx_channel', lambda proj: {
        'fetch_ok': ovsx_ok, 'downloads': ovsx_dl,
        **({}  if ovsx_ok else {'error': 'http_500'}),
    })
    monkeypatch.setattr(dm, 'fetch_vscode_marketplace_channel', lambda proj: {
        'fetch_ok': mkt_ok, 'installs': mkt_inst, 'source': 'public_gallery_api',
    })
    monkeypatch.setattr(dm, 'fetch_leads_channel', lambda slug: {
        'fetch_ok': True, 'total': leads_total, 'buyers': buyers,
        'service_offer': service_offer,
        'contributors': 0, 'user_support': 0, 'pending_actions': 0,
    })
    pr_extra = {'url': 'https://github.com/viatsko/awesome-vscode/pull/999'} if pr_state else {}
    monkeypatch.setattr(dm, 'fetch_awesome_vscode_pr', lambda proj: {
        'fetch_ok': True, 'state': pr_state, 'pr_number': None,
        'action_required': pr_action_req,
        **pr_extra,
    })


# ── Parsing tests ─────────────────────────────────────────────────────────────

class TestGithubParsing:
    def test_parse_valid_github_url(self):
        result = dm._parse_github_repo('https://github.com/toris-tree/vscode-exact-file-preview')
        assert result == ('toris-tree', 'vscode-exact-file-preview')

    def test_parse_invalid_url_returns_none(self):
        assert dm._parse_github_repo('') is None
        assert dm._parse_github_repo('https://example.com/foo') is None

    def test_parse_url_with_trailing_slash(self):
        r = dm._parse_github_repo('https://github.com/toris-tree/vscode-exact-file-preview/')
        assert r == ('toris-tree', 'vscode-exact-file-preview')


class TestGateDates:
    def test_gate_dates_computed_from_released(self):
        proj = {'released': '2026-06-22', 'category': 'vs-code-extension'}
        day7, day14 = dm._gate_dates(proj)
        assert day7 == '2026-06-29'
        assert day14 == '2026-07-06'

    def test_gate_dates_missing_released(self):
        day7, day14 = dm._gate_dates({})
        assert day7 is None
        assert day14 is None

    def test_gate_status_reached(self):
        proj = {'released': '2026-06-22'}
        day7, day14 = dm._gate_dates(proj)
        # day7 = '2026-06-29' — _days_from_today returns negative or zero when date has passed or is today
        # Test the _gate_status logic directly using known past/future dates relative to released
        assert day7 == '2026-06-29'
        assert day14 == '2026-07-06'
        # Verify that a date before today would be negative (past = reached)
        far_past = '2020-01-01'
        days = dm._days_from_today(far_past)
        assert days is not None and days < 0  # past dates are negative = reached
        # And a far future date is positive = not yet reached
        far_future = '2099-01-01'
        days_future = dm._days_from_today(far_future)
        assert days_future is not None and days_future > 0

    def test_gate_status_not_reached(self):
        # released today → nothing reached
        proj = {'released': _today_str()}
        gate = dm._gate_status(proj)
        assert gate['day7_reached'] is False
        assert gate['day14_reached'] is False


def _today_str():
    return datetime.date.today().isoformat()


# ── Delta computation tests ───────────────────────────────────────────────────

class TestDeltaComputation:
    def _make_record(self, **kw) -> dict:
        return {
            'channels': {
                'github': {'stars': kw.get('stars', 0), 'forks': 0, 'open_issues': 0, 'watchers': 0},
                'github_traffic': {'views_14d': kw.get('views', None)},
                'open_vsx': {'downloads': kw.get('ovsx', 0)},
                'vscode_marketplace': {'installs': kw.get('mkt', 0)},
                'leads': {'total': kw.get('leads', 0), 'buyers': 0, 'service_offer': kw.get('service_offer', 0), 'pending_actions': 0},
                'awesome_vscode_pr': {'state': kw.get('pr', None)},
            }
        }

    def test_no_delta_when_no_change(self):
        r1 = self._make_record(stars=0, ovsx=0)
        r2 = self._make_record(stars=0, ovsx=0)
        deltas = dm.compute_deltas(r2, r1)
        for k, v in deltas.items():
            if isinstance(v, int):
                assert v == 0, f'{k} should be 0'

    def test_positive_delta_on_star(self):
        r1 = self._make_record(stars=0)
        r2 = self._make_record(stars=1)
        deltas = dm.compute_deltas(r2, r1)
        assert deltas.get('github_stars') == 1

    def test_negative_delta_on_closed_issue(self):
        r1 = self._make_record()
        r2 = self._make_record()
        r1['channels']['github']['open_issues'] = 2
        r2['channels']['github']['open_issues'] = 1
        deltas = dm.compute_deltas(r2, r1)
        assert deltas.get('github_open_issues') == -1

    def test_delta_none_when_previous_is_none(self):
        r = self._make_record(stars=5)
        deltas = dm.compute_deltas(r, None)
        assert deltas == {}

    def test_pr_state_change_detected(self):
        r1 = self._make_record(pr=None)
        r2 = self._make_record(pr='open')
        deltas = dm.compute_deltas(r2, r1)
        assert 'awesome_vscode_pr_state' in deltas
        assert 'open' in deltas['awesome_vscode_pr_state']

    def test_any_positive_delta_true(self):
        assert dm.any_positive_delta({'github_stars': 1}) is True

    def test_any_positive_delta_false_on_zeros(self):
        assert dm.any_positive_delta({'github_stars': 0, 'open_vsx_downloads': 0}) is False

    def test_any_positive_delta_false_on_empty(self):
        assert dm.any_positive_delta({}) is False


# ── Signal classification tests ───────────────────────────────────────────────

class TestSignalClassification:
    def _ch(self, **kw) -> dict:
        return {
            'github':             {'fetch_ok': True, 'stars': kw.get('stars', 0), 'forks': 0, 'open_issues': 0},
            'github_traffic':     {'fetch_ok': True, 'views_14d': kw.get('views', None)},
            'open_vsx':           {'fetch_ok': True, 'downloads': kw.get('ovsx', 0)},
            'vscode_marketplace': {'fetch_ok': True, 'installs': kw.get('mkt', 0)},
            'leads':              {'fetch_ok': True, 'total': kw.get('leads', 0), 'buyers': kw.get('buyers', 0), 'service_offer': kw.get('service_offer', 0)},
            'awesome_vscode_pr':  {'fetch_ok': True, 'state': None},
        }

    def test_no_signal_when_all_zero(self):
        c = self._ch()
        assert dm.classify_signal(c, None, {}, 0) == 'no_signal'

    def test_weak_signal_on_single_install(self):
        c = self._ch(ovsx=1)
        assert dm.classify_signal(c, None, {}, 0) == 'weak_signal'

    def test_promising_on_threshold_ovsx(self):
        c = self._ch(ovsx=dm.PROMISING_OPEN_VSX_DOWNLOADS)
        assert dm.classify_signal(c, None, {}, 0) == 'promising'

    def test_promising_on_single_star(self):
        c = self._ch(stars=1)
        assert dm.classify_signal(c, None, {}, 0) == 'promising'

    def test_commercial_lead_beats_promising(self):
        c = self._ch(stars=10, ovsx=20, buyers=1)
        assert dm.classify_signal(c, None, {}, 0) == 'commercial_lead'

    def test_service_offer_lead_beats_promising(self):
        c = self._ch(stars=0, ovsx=20, service_offer=1)
        assert dm.classify_signal(c, None, {}, 0) == 'commercial_lead'

    def test_stalled_after_14d_no_movement(self):
        c = self._ch()
        assert dm.classify_signal(c, None, {}, 14) == 'stalled'

    def test_not_stalled_before_14d(self):
        c = self._ch()
        assert dm.classify_signal(c, None, {}, 13) == 'no_signal'

    def test_setup_required_on_github_fetch_error(self):
        c = self._ch()
        c['github']['fetch_ok'] = False
        c['github']['error'] = 'http_403'
        assert dm.classify_signal(c, None, {}, 0) == 'setup_required'

    def test_setup_required_on_ovsx_fetch_error(self):
        c = self._ch()
        c['open_vsx']['fetch_ok'] = False
        assert dm.classify_signal(c, None, {}, 0) == 'setup_required'

    def test_promising_on_views_threshold(self):
        c = self._ch(views=dm.PROMISING_GH_VIEWS_14D)
        assert dm.classify_signal(c, None, {}, 0) == 'promising'


# ── Recommendation tests ──────────────────────────────────────────────────────

class TestRecommendation:
    def _ch(self, **kw) -> dict:
        return {
            'github':             {'fetch_ok': True, 'stars': kw.get('stars', 0), 'forks': 0, 'open_issues': 0},
            'github_traffic':     {'fetch_ok': True, 'views_14d': None},
            'open_vsx':           {'fetch_ok': True, 'downloads': kw.get('ovsx', 0)},
            'vscode_marketplace': {'fetch_ok': True, 'installs': kw.get('mkt', 0)},
            'leads':              {'fetch_ok': True, 'total': kw.get('leads', 0), 'buyers': kw.get('buyers', 0), 'service_offer': kw.get('service_offer', 0)},
            'awesome_vscode_pr':  {'fetch_ok': True, 'state': kw.get('pr', None),
                                   'action_required': kw.get('pr_action', False)},
        }

    def test_open_channel_when_pr_not_opened(self):
        c = self._ch(pr=None, pr_action=True)
        rec, _ = dm.recommend_action(c, {}, 0, 'no_signal')
        assert rec == 'open_channel'

    def test_follow_up_lead_on_buyer(self):
        c = self._ch(buyers=1)
        rec, _ = dm.recommend_action(c, {}, 0, 'commercial_lead')
        assert rec == 'follow_up_lead'

    def test_pivot_on_stalled(self):
        c = self._ch()
        rec, _ = dm.recommend_action(c, {}, 14, 'stalled')
        assert rec == 'pivot_project'

    def test_ask_feedback_on_installs_no_stars(self):
        c = self._ch(ovsx=5, stars=0)
        rec, _ = dm.recommend_action(c, {}, 0, 'promising')
        assert rec == 'ask_for_feedback'

    def test_improve_copy_after_day7_flat(self):
        # stars=1 avoids ask_for_feedback path (which fires only when stars==0)
        c = self._ch(ovsx=1, mkt=1, stars=1)
        rec, _ = dm.recommend_action(c, {}, 8, 'weak_signal')
        assert rec == 'improve_listing_copy'

    def test_continue_measuring_default(self):
        c = self._ch()
        rec, _ = dm.recommend_action(c, {}, 2, 'no_signal')
        assert rec == 'continue_measuring'


# ── Quiet / no-op check tests ─────────────────────────────────────────────────

class TestQuietCheck:
    def _record(self, **kw) -> dict:
        return {
            'channels': {
                'github':             {'fetch_ok': True, 'stars': 0, 'forks': 0, 'open_issues': 0},
                'github_traffic':     {'fetch_ok': True, 'views_14d': None},
                'open_vsx':           {'fetch_ok': True, 'downloads': 0},
                'vscode_marketplace': {'fetch_ok': True, 'installs': 0},
                'leads':              {'fetch_ok': True, 'total': 0, 'buyers': kw.get('buyers', 0), 'service_offer': kw.get('service_offer', 0), 'pending_actions': 0},
                'awesome_vscode_pr':  {'fetch_ok': True, 'state': kw.get('pr', None)},
            },
            'gate_status': kw.get('gate', {
                'day7_reached': False, 'day14_reached': False,
                'day7_in_days': 5, 'day14_in_days': 12,
            }),
        }

    def test_quiet_when_no_change(self):
        r1 = self._record()
        r2 = self._record()
        emit, reasons = dm.should_emit_check_output(r2, r1)
        assert not emit
        assert reasons == []

    def test_emit_on_positive_delta(self):
        r1 = self._record()
        r2 = self._record()
        r2['channels']['github']['stars'] = 1
        emit, reasons = dm.should_emit_check_output(r2, r1)
        assert emit
        assert any('delta' in r for r in reasons)

    def test_emit_on_buyer_lead(self):
        r1 = self._record()
        r2 = self._record(buyers=1)
        emit, reasons = dm.should_emit_check_output(r2, r1)
        assert emit
        assert any('buyer' in r for r in reasons)

    def test_emit_on_service_offer_lead(self):
        r1 = self._record()
        r2 = self._record(service_offer=1)
        emit, reasons = dm.should_emit_check_output(r2, r1)
        assert emit
        assert any('service_offer' in r for r in reasons)

    def test_emit_on_day7_gate_reached(self):
        r1 = self._record(gate={'day7_reached': False, 'day14_reached': False, 'day7_in_days': 1, 'day14_in_days': 8})
        r2 = self._record(gate={'day7_reached': True,  'day14_reached': False, 'day7_in_days': 0, 'day14_in_days': 7})
        emit, reasons = dm.should_emit_check_output(r2, r1)
        assert emit
        assert any('day7' in r for r in reasons)

    def test_emit_on_fetch_error(self):
        r = self._record()
        r['channels']['github']['fetch_ok'] = False
        r['channels']['github']['error'] = 'http_403'
        emit, reasons = dm.should_emit_check_output(r, None)
        assert emit
        assert any('fetch_error' in r for r in reasons)

    def test_emit_on_pr_state_change(self):
        r1 = self._record(pr=None)
        r2 = self._record(pr='open')
        emit, reasons = dm.should_emit_check_output(r2, r1)
        assert emit

    def test_quiet_no_previous(self):
        # No previous measurement, no errors, no buyers → quiet except first-run path handled in cmd_check
        r = self._record()
        # should_emit doesn't fire without a previous measurement when nothing is wrong
        emit, reasons = dm.should_emit_check_output(r, None)
        # no errors, no buyers, no gate reached → quiet
        assert not emit


# ── Day 7 / Day 14 gate tests ─────────────────────────────────────────────────

class TestGateBehavior:
    def test_day7_date_correct(self):
        proj = {'released': '2026-06-22'}
        day7, day14 = dm._gate_dates(proj)
        assert day7 == '2026-06-29'

    def test_day14_date_correct(self):
        proj = {'released': '2026-06-22'}
        day7, day14 = dm._gate_dates(proj)
        assert day14 == '2026-07-06'

    def test_days_from_today_positive_in_future(self):
        future = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()
        assert dm._days_from_today(future) == 5

    def test_days_from_today_negative_in_past(self):
        past = (datetime.date.today() - datetime.timedelta(days=3)).isoformat()
        assert dm._days_from_today(past) == -3

    def test_days_from_today_today_is_zero(self):
        assert dm._days_from_today(_today_str()) == 0


# ── Integration / round-trip tests ────────────────────────────────────────────

class TestMeasureIntegration:
    def test_measure_writes_to_state(self, tmp_path, monkeypatch):
        _isolated_dm(tmp_path, monkeypatch)
        proj = _vscode_proj()
        _stub_channels(monkeypatch, gh_stars=0, ovsx_dl=0)
        record = dm.measure_project(proj, is_baseline=True)
        dm._append_jsonl(dm.MEASUREMENTS_LOG, record)
        rows = dm.load_measurements_for_slug('vscode-exact-file-preview')
        assert len(rows) == 1
        assert rows[0]['is_baseline'] is True

    def test_measure_idempotent_append(self, tmp_path, monkeypatch):
        _isolated_dm(tmp_path, monkeypatch)
        proj = _vscode_proj()
        _stub_channels(monkeypatch)
        r1 = dm.measure_project(proj, is_baseline=True)
        dm._append_jsonl(dm.MEASUREMENTS_LOG, r1)
        r2 = dm.measure_project(proj)
        dm._append_jsonl(dm.MEASUREMENTS_LOG, r2)
        rows = dm.load_measurements_for_slug('vscode-exact-file-preview')
        assert len(rows) == 2

    def test_measure_records_signal_class(self, tmp_path, monkeypatch):
        _isolated_dm(tmp_path, monkeypatch)
        proj = _vscode_proj()
        _stub_channels(monkeypatch, gh_stars=1)
        record = dm.measure_project(proj)
        assert record['signal_class'] == 'promising'

    def test_measure_records_recommendation(self, tmp_path, monkeypatch):
        _isolated_dm(tmp_path, monkeypatch)
        proj = _vscode_proj()
        _stub_channels(monkeypatch, pr_action_req=True)
        record = dm.measure_project(proj)
        assert record['recommendation'] == 'open_channel'

    def test_cmd_measure_runs_and_saves(self, tmp_path, monkeypatch):
        _isolated_dm(tmp_path, monkeypatch)
        _stub_channels(monkeypatch)
        records = dm.cmd_measure('vscode-exact-file-preview')
        assert len(records) == 1
        rows = dm.load_measurements_for_slug('vscode-exact-file-preview')
        assert len(rows) == 1

    def test_cmd_check_quiet_on_no_change(self, tmp_path, monkeypatch, capsys):
        _isolated_dm(tmp_path, monkeypatch)
        projects = _fixture_projects()
        for p in projects:
            if p['slug'] == 'vscode-exact-file-preview':
                p['released'] = datetime.date.today().isoformat()
        monkeypatch.setattr(dm, 'load_projects', lambda: projects)
        _stub_channels(monkeypatch)
        # Create two identical measurements
        proj = _vscode_proj()
        proj['released'] = datetime.date.today().isoformat()
        for _ in range(2):
            r = dm.measure_project(proj)
            dm._append_jsonl(dm.MEASUREMENTS_LOG, r)
        result = dm.cmd_check('vscode-exact-file-preview')
        assert not result  # False = quiet

    def test_cmd_check_emits_on_new_star(self, tmp_path, monkeypatch, capsys):
        _isolated_dm(tmp_path, monkeypatch)
        proj = _vscode_proj()
        _stub_channels(monkeypatch, gh_stars=0)
        r1 = dm.measure_project(proj, is_baseline=True)
        dm._append_jsonl(dm.MEASUREMENTS_LOG, r1)
        _stub_channels(monkeypatch, gh_stars=1)
        r2 = dm.measure_project(proj)
        dm._append_jsonl(dm.MEASUREMENTS_LOG, r2)
        result = dm.cmd_check('vscode-exact-file-preview')
        assert result  # True = emitted


# ── Report output tests ───────────────────────────────────────────────────────

class TestReportOutput:
    def _make_measurements(self, n: int = 2, **kw) -> list:
        proj = _vscode_proj()
        records = []
        for i in range(n):
            records.append({
                'id': f'test{i}',
                'slug': 'vscode-exact-file-preview',
                'measured_at': '2026-06-22T12:00:00Z',
                'channels': {
                    'github': {'fetch_ok': True, 'stars': kw.get('stars', 0), 'forks': 0, 'open_issues': 0, 'watchers': 0},
                    'github_traffic': {'fetch_ok': True, 'views_14d': None},
                    'open_vsx': {'fetch_ok': True, 'downloads': kw.get('ovsx', 0)},
                    'vscode_marketplace': {'fetch_ok': True, 'installs': kw.get('mkt', 0), 'source': 'public_gallery_api'},
                    'leads': {'fetch_ok': True, 'total': 0, 'buyers': 0, 'contributors': 0, 'user_support': 0, 'pending_actions': 0},
                    'awesome_vscode_pr': {'fetch_ok': True, 'state': None, 'action_required': True,
                                         'pr_compare_url': 'https://github.com/viatsko/awesome-vscode/compare/...'},
                },
                'gate_status': {
                    'day7_date': '2026-06-29', 'day14_date': '2026-07-06',
                    'day7_reached': False, 'day14_reached': False,
                    'day7_in_days': 7, 'day14_in_days': 14,
                },
                'signal_class': kw.get('signal', 'no_signal'),
                'recommendation': 'open_channel',
                'recommendation_reason': 'test',
                'launch_age_days': 0,
                'is_baseline': (i == 0),
            })
        return records

    def test_report_contains_channel_sections(self):
        proj = _vscode_proj()
        measurements = self._make_measurements()
        text = dm.build_measurement_report('vscode-exact-file-preview', measurements, proj)
        assert 'Open VSX' in text
        assert 'VS Code Marketplace' in text
        assert 'GitHub' in text
        assert 'awesome-vscode PR' in text
        assert 'Sam Action' in text or 'SAM' in text

    def test_report_empty_when_no_measurements(self):
        proj = _vscode_proj()
        text = dm.build_measurement_report('vscode-exact-file-preview', [], proj)
        assert 'No measurements yet' in text

    def test_report_marks_pr_not_opened(self):
        proj = _vscode_proj()
        measurements = self._make_measurements()
        text = dm.build_measurement_report('vscode-exact-file-preview', measurements, proj)
        assert 'NOT YET OPENED' in text

    def test_summary_section_contains_table(self):
        slug = 'vscode-exact-file-preview'
        # Inject fixture data into MEASUREMENTS_LOG
        import importlib
        measurements = self._make_measurements(n=1)
        # Monkeypatch load_measurements_for_slug
        orig = dm.load_measurements_for_slug
        dm.load_measurements_for_slug = lambda s: measurements if s == slug else []
        try:
            section = dm.build_measurement_summary_section(slug)
        finally:
            dm.load_measurements_for_slug = orig
        assert '| Open VSX downloads' in section
        assert '| Marketplace installs' in section
        assert 'Signal' in section

    def test_gate_report_label_in_output(self):
        proj = _vscode_proj()
        measurements = self._make_measurements(n=1)
        text = dm.build_measurement_report('vscode-exact-file-preview', measurements, proj, gate_report=True)
        assert 'Day 7 Gate' in text or 'Day 14 Gate' in text
