"""
Tests for lead_intake.py — all offline, no network, no GitHub API calls.
"""
import json, pathlib, sys
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import lead_intake as li

FIXTURE_PROJECTS = pathlib.Path(__file__).parent / 'fixtures' / 'projects_fixture.json'


def _fixture_projects():
    return json.loads(FIXTURE_PROJECTS.read_text())['projects']


def _proj(slug: str):
    return next(p for p in _fixture_projects() if p['slug'] == slug)


# ── Isolation helper ─────────────────────────────────────────────────────────

def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(li, 'STATE_DIR',           tmp_path / 'state')
    monkeypatch.setattr(li, 'DROP_OFF_DIR',         tmp_path / 'dropoff')
    monkeypatch.setattr(li, 'LEADS_LOG',            tmp_path / 'state' / 'leads.jsonl')
    monkeypatch.setattr(li, 'LEAD_ACTIONS_PATH',    tmp_path / 'state' / 'lead_actions.jsonl')
    monkeypatch.setattr(li, 'PROMO_INSIGHTS_LOG',   tmp_path / 'state' / 'promo_insights.jsonl')
    monkeypatch.setattr(li, 'load_projects',        _fixture_projects)
    monkeypatch.setattr(li, '_fetch_github_issues', lambda proj: [])
    monkeypatch.setattr(li, '_github_api',          lambda *a, **k: ({}, 0))


# ══════════════════════════════════════════════════════════════════════════════
# Privacy redaction
# ══════════════════════════════════════════════════════════════════════════════

class TestPrivacyRedaction:
    def test_email_redacted(self):
        result = li._redact('Contact me at alice@example.com for details')
        assert 'alice@example.com' not in result
        assert '[EMAIL REDACTED]' in result

    def test_phone_redacted(self):
        result = li._redact('Call me at 555-867-5309 anytime')
        assert '555-867-5309' not in result
        assert '[PHONE REDACTED]' in result

    def test_multiple_emails_redacted(self):
        result = li._redact('From: a@b.com and c@d.co.uk')
        assert 'a@b.com' not in result
        assert 'c@d.co.uk' not in result
        assert result.count('[EMAIL REDACTED]') == 2

    def test_no_false_positive_on_clean_text(self):
        text = 'I found a bug when clicking the preview button'
        assert li._redact(text) == text

    def test_truncation_at_body_max(self):
        long_text = 'x' * 1000
        result = li._redact(long_text)
        assert len(result) <= li.BODY_SNIPPET_MAX


# ══════════════════════════════════════════════════════════════════════════════
# Lead classification
# ══════════════════════════════════════════════════════════════════════════════

class TestLeadClassification:
    def _make_lead(self, title='', body='', author='user', labels=None):
        return {
            'id': 'test01',
            'slug': 'vscode-exact-file-preview',
            'title': title,
            'body_snippet': body,
            'author': author,
            'labels': labels or [],
        }

    def test_commercial_keyword_in_title(self):
        lead = self._make_lead(title='Commercial license inquiry')
        cls, reason = li.classify_lead(lead)
        assert cls == 'buyer'
        assert 'commercial' in reason

    def test_enterprise_keyword_in_body(self):
        lead = self._make_lead(title='License question', body='We use this in enterprise software')
        cls, reason = li.classify_lead(lead)
        assert cls == 'buyer'

    def test_bug_keyword(self):
        lead = self._make_lead(title='Bug: extension crashes on startup')
        cls, reason = li.classify_lead(lead)
        assert cls == 'user_support'
        assert 'crash' in reason or 'bug' in reason or 'keyword' in reason

    def test_error_keyword(self):
        lead = self._make_lead(title='Error when loading HTML file')
        cls, reason = li.classify_lead(lead)
        assert cls == 'user_support'

    def test_feature_request_keyword(self):
        lead = self._make_lead(title='Feature request: add dark theme support')
        cls, reason = li.classify_lead(lead)
        assert cls == 'contributor'

    def test_contribution_keyword(self):
        lead = self._make_lead(title='Would like to contribute a PR')
        cls, reason = li.classify_lead(lead)
        assert cls == 'contributor'

    def test_bot_author_is_noise(self):
        lead = self._make_lead(author='github-actions[bot]')
        cls, reason = li.classify_lead(lead)
        assert cls == 'noise'
        assert reason == 'bot_author'

    def test_dependabot_is_noise(self):
        lead = self._make_lead(author='dependabot')
        cls, reason = li.classify_lead(lead)
        assert cls == 'noise'

    def test_commercial_label_wins(self):
        lead = self._make_lead(title='Question about pricing', labels=['commercial'])
        cls, reason = li.classify_lead(lead)
        assert cls == 'buyer'
        assert 'label' in reason

    def test_workflow_adaptation_label_is_buyer(self):
        lead = self._make_lead(title='Workflow adaptation request', labels=['workflow-adaptation'])
        cls, reason = li.classify_lead(lead)
        assert cls == 'buyer'
        assert 'label' in reason

    def test_service_offer_label_sets_service_kind(self):
        lead = self._make_lead(
            title='Need a VS Code workflow automated for our team',
            labels=['commercial', 'service-offer', 'vscode-workflow-automation'],
        )
        kind, reason = li.classify_lead_kind(lead)
        assert kind == 'service_offer'
        assert 'label' in reason

    def test_bug_label_wins(self):
        lead = self._make_lead(title='Something about features', labels=['bug'])
        cls, reason = li.classify_lead(lead)
        assert cls == 'user_support'
        assert 'label' in reason

    def test_file_type_support_label_is_contributor_signal(self):
        lead = self._make_lead(title='Support .abc files', labels=['file-type-support'])
        cls, reason = li.classify_lead(lead)
        assert cls == 'contributor'
        assert 'label' in reason

    def test_spam_label_is_noise(self):
        lead = self._make_lead(title='Promo ad', labels=['spam'])
        cls, reason = li.classify_lead(lead)
        assert cls == 'noise'

    def test_unknown_for_ambiguous(self):
        lead = self._make_lead(title='Hello world')
        cls, reason = li.classify_lead(lead)
        assert cls == 'unknown'
        assert reason == 'no_match'

    def test_intent_scores_ordered(self):
        assert li.INTENT_SCORES['buyer'] > li.INTENT_SCORES['contributor']
        assert li.INTENT_SCORES['contributor'] >= li.INTENT_SCORES['user_support']
        assert li.INTENT_SCORES['noise'] == 1


# ══════════════════════════════════════════════════════════════════════════════
# Deduplication
# ══════════════════════════════════════════════════════════════════════════════

class TestDeduplication:
    def _make_existing(self, source_id: str):
        return [{'id': 'abc', 'source_id': source_id, 'slug': 'test'}]

    def test_existing_lead_found(self):
        existing = self._make_existing('toris-tree/vscode-exact-file-preview#42')
        result = li._lead_exists('toris-tree/vscode-exact-file-preview#42', existing)
        assert result is not None
        assert result['id'] == 'abc'

    def test_nonexistent_lead_returns_none(self):
        existing = self._make_existing('toris-tree/vscode-exact-file-preview#42')
        result = li._lead_exists('toris-tree/vscode-exact-file-preview#99', existing)
        assert result is None

    def test_empty_existing_returns_none(self):
        result = li._lead_exists('anything', [])
        assert result is None

    def test_source_id_format(self):
        proj = _proj('vscode-exact-file-preview')
        issue = {'number': 7, 'title': 'test', 'body': '', 'user': {'login': 'u'}, 'labels': []}
        sid = li._source_id_for_issue(proj, issue)
        assert 'toris-tree/vscode-exact-file-preview' in sid
        assert '#7' in sid


# ══════════════════════════════════════════════════════════════════════════════
# Issue→lead conversion
# ══════════════════════════════════════════════════════════════════════════════

class TestIssueToLead:
    def _make_issue(self, number=1, title='Test', body='', author='user', labels=None, state='open'):
        return {
            'number':   number,
            'title':    title,
            'body':     body,
            'user':     {'login': author},
            'labels':   [{'name': l} for l in (labels or [])],
            'state':    state,
            'html_url': f'https://github.com/toris-tree/vscode-exact-file-preview/issues/{number}',
        }

    def test_basic_fields_populated(self):
        proj  = _proj('vscode-exact-file-preview')
        issue = self._make_issue(number=1, title='My question')
        lead  = li._issue_to_lead(proj, issue)
        assert lead['slug'] == 'vscode-exact-file-preview'
        assert lead['source'] == 'github_issue'
        assert lead['title'] == 'My question'
        assert lead['author'] == 'user'
        assert lead['classification'] is None
        assert lead['action_status'] == 'pending'
        assert lead['lead_kind'] == 'product'

    def test_service_issue_gets_service_kind(self):
        proj  = _proj('vscode-exact-file-preview')
        issue = self._make_issue(
            title='Need a VS Code workflow automated for my team',
            labels=['commercial', 'service-offer', 'vscode-workflow-automation'],
        )
        lead = li._issue_to_lead(proj, issue)
        assert lead['lead_kind'] == 'service_offer'

    def test_email_in_body_is_redacted(self):
        proj  = _proj('vscode-exact-file-preview')
        issue = self._make_issue(body='Email me at secret@corp.example for details')
        lead  = li._issue_to_lead(proj, issue)
        assert 'secret@corp.example' not in lead['body_snippet']
        assert '[EMAIL REDACTED]' in lead['body_snippet']

    def test_labels_extracted(self):
        proj  = _proj('vscode-exact-file-preview')
        issue = self._make_issue(labels=['bug', 'help wanted'])
        lead  = li._issue_to_lead(proj, issue)
        assert 'bug' in lead['labels']
        assert 'help wanted' in lead['labels']

    def test_url_populated(self):
        proj  = _proj('vscode-exact-file-preview')
        issue = self._make_issue(number=5)
        lead  = li._issue_to_lead(proj, issue)
        assert 'issues/5' in lead['url']

    def test_suppressed_false_by_default(self):
        proj  = _proj('vscode-exact-file-preview')
        issue = self._make_issue()
        lead  = li._issue_to_lead(proj, issue)
        assert lead['suppressed'] is False


# ══════════════════════════════════════════════════════════════════════════════
# CTA resolution
# ══════════════════════════════════════════════════════════════════════════════

class TestCTAResolution:
    def test_default_ctas_for_github_project(self):
        proj = _proj('vscode-exact-file-preview')
        ctas = li.resolve_ctas(proj)
        assert isinstance(ctas, list)
        assert len(ctas) >= 2
        types = [c['type'] for c in ctas]
        assert 'bug_report' in types
        assert 'commercial_inquiry' in types
        assert 'file_type_support' in types

    def test_explicit_ctas_override_defaults(self):
        proj = dict(_proj('vscode-exact-file-preview'))
        proj['ctas'] = [{'type': 'waitlist', 'label': 'Join waitlist', 'url': 'https://x.com', 'intent': 'user'}]
        ctas = li.resolve_ctas(proj)
        assert len(ctas) == 1
        assert ctas[0]['type'] == 'waitlist'

    def test_empty_ctas_falls_back_to_default(self):
        proj = dict(_proj('vscode-exact-file-preview'))
        proj['ctas'] = []
        ctas = li.resolve_ctas(proj)
        assert len(ctas) >= 1

    def test_no_github_no_default_ctas(self):
        proj = {'slug': 'no-gh', 'name': 'No GitHub', 'category': 'tool'}
        ctas = li.resolve_ctas(proj)
        assert ctas == []

    def test_cta_urls_contain_github_repo(self):
        proj = _proj('vscode-exact-file-preview')
        ctas = li.resolve_ctas(proj)
        for cta in ctas:
            if cta['type'] != 'waitlist':
                assert 'github.com' in cta['url']

    def test_exact_file_preview_ctas_use_trackable_labels(self):
        proj = _proj('vscode-exact-file-preview')
        ctas = li.resolve_ctas(proj)
        urls = {c['type']: c['url'] for c in ctas}
        assert 'file-type-support' in urls['file_type_support']
        assert 'workflow-adaptation' in urls['commercial_inquiry']
        assert 'service-offer' in urls['service_offer']


# ══════════════════════════════════════════════════════════════════════════════
# Next-action generation
# ══════════════════════════════════════════════════════════════════════════════

class TestNextActionGeneration:
    def _lead(self, cls: str, slug='vscode-exact-file-preview'):
        return {
            'id': 'testlead01',
            'slug': slug,
            'title': 'Test issue',
            'body_snippet': 'Some content',
            'author': 'testuser',
            'url': 'https://github.com/toris-tree/vscode-exact-file-preview/issues/1',
            'labels': [],
            'classification': cls,
            'intent_score': li.INTENT_SCORES.get(cls, 2),
        }

    def test_buyer_gets_reply_draft(self):
        lead    = self._lead('buyer')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        types   = [a['action_type'] for a in actions]
        assert 'reply_draft' in types

    def test_buyer_reply_mentions_mit(self):
        lead    = self._lead('buyer')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        draft   = next(a for a in actions if a['action_type'] == 'reply_draft')
        assert 'MIT' in draft['content']
        assert 'testuser' in draft['content']

    def test_service_buyer_reply_mentions_paid_engagement_shapes(self):
        lead = self._lead('buyer')
        lead['lead_kind'] = 'service_offer'
        proj = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        draft = next(a for a in actions if a['action_type'] == 'reply_draft')
        assert 'VS Code workflow automation' in draft['content']
        assert 'custom command/extension' in draft['content']

    def test_buyer_gets_promo_insight_action(self):
        lead    = self._lead('buyer')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        types   = [a['action_type'] for a in actions]
        assert 'promo_insight' in types

    def test_user_support_gets_reply_draft(self):
        lead    = self._lead('user_support')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        types   = [a['action_type'] for a in actions]
        assert 'reply_draft' in types
        assert 'github_issue_suggestion' in types

    def test_contributor_gets_reply_draft(self):
        lead    = self._lead('contributor')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        types   = [a['action_type'] for a in actions]
        assert 'reply_draft' in types

    def test_noise_gets_suppress_action(self):
        lead    = self._lead('noise')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        types   = [a['action_type'] for a in actions]
        assert 'suppress' in types
        assert 'reply_draft' not in types

    def test_unknown_gets_backlog_item(self):
        lead    = self._lead('unknown')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        types   = [a['action_type'] for a in actions]
        assert 'backlog_item' in types

    def test_all_actions_have_required_fields(self):
        for cls in ('buyer', 'user_support', 'contributor', 'noise', 'unknown'):
            lead    = self._lead(cls)
            proj    = _proj('vscode-exact-file-preview')
            actions = li._generate_next_actions(lead, proj)
            for a in actions:
                assert 'id' in a
                assert 'lead_id' in a
                assert 'action_type' in a
                assert 'action_class' in a
                assert 'content' in a

    def test_human_gate_actions_are_flagged(self):
        lead    = self._lead('buyer')
        proj    = _proj('vscode-exact-file-preview')
        actions = li._generate_next_actions(lead, proj)
        drafts  = [a for a in actions if a['action_type'] == 'reply_draft']
        for d in drafts:
            assert d['action_class'] == 'HUMAN_GATE'


# ══════════════════════════════════════════════════════════════════════════════
# Insight aggregation
# ══════════════════════════════════════════════════════════════════════════════

class TestInsightAggregation:
    def _lead(self, slug='test-slug', cls='buyer', age_days=0, action_status='pending', suppressed=False):
        from datetime import datetime, timezone, timedelta
        ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).strftime('%Y-%m-%dT%H:%M:%SZ')
        return {
            'id': str(id(cls) + age_days),
            'slug': slug,
            'captured_at': ts,
            'classification': cls,
            'action_status': action_status,
            'suppressed': suppressed,
        }

    def test_buyer_insight_generated(self):
        leads    = [self._lead(cls='buyer') for _ in range(2)]
        insights = li._aggregate_insights(leads)
        types    = [i['insight_type'] for i in insights]
        assert 'commercial_interest' in types

    def test_buyer_high_impact_threshold(self):
        leads    = [self._lead(cls='buyer') for _ in range(3)]
        insights = li._aggregate_insights(leads)
        buyer_ins = next(i for i in insights if i['insight_type'] == 'commercial_interest')
        assert buyer_ins['impact'] == 'high'

    def test_support_volume_insight_at_two(self):
        leads    = [self._lead(cls='user_support') for _ in range(2)]
        insights = li._aggregate_insights(leads)
        types    = [i['insight_type'] for i in insights]
        assert 'support_volume' in types

    def test_single_support_no_insight(self):
        leads    = [self._lead(cls='user_support')]
        insights = li._aggregate_insights(leads)
        types    = [i['insight_type'] for i in insights]
        assert 'support_volume' not in types

    def test_stale_insight_generated(self):
        leads    = [self._lead(cls='unknown', age_days=10, action_status='pending')]
        insights = li._aggregate_insights(leads)
        types    = [i['insight_type'] for i in insights]
        assert 'stale_leads' in types

    def test_suppressed_not_counted_stale(self):
        leads    = [self._lead(cls='unknown', age_days=10, action_status='pending', suppressed=True)]
        insights = li._aggregate_insights(leads)
        types    = [i['insight_type'] for i in insights]
        assert 'stale_leads' not in types

    def test_slug_filter_works(self):
        leads    = [self._lead(slug='a', cls='buyer'), self._lead(slug='b', cls='buyer')]
        insights = li._aggregate_insights(leads, slug='a')
        for ins in insights:
            assert ins['slug'] == 'a'

    def test_insights_have_required_fields(self):
        leads    = [self._lead(cls='buyer') for _ in range(2)]
        insights = li._aggregate_insights(leads)
        for ins in insights:
            assert 'id' in ins
            assert 'slug' in ins
            assert 'insight_type' in ins
            assert 'summary' in ins
            assert 'lead_ids' in ins
            assert 'impact' in ins


# ══════════════════════════════════════════════════════════════════════════════
# Stale lead detection
# ══════════════════════════════════════════════════════════════════════════════

class TestStaleDetection:
    def _lead(self, age_days: int, action_status='pending', suppressed=False):
        from datetime import datetime, timezone, timedelta
        ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).strftime('%Y-%m-%dT%H:%M:%SZ')
        return {
            'id': f'lead-{age_days}d',
            'slug': 'test-slug',
            'captured_at': ts,
            'action_status': action_status,
            'suppressed': suppressed,
            'classification': 'unknown',
        }

    def test_fresh_lead_not_stale(self):
        lead = self._lead(age_days=2)
        assert (li._age_days(lead['captured_at']) or 0) < li.STALE_LEAD_DAYS

    def test_old_lead_is_stale(self):
        lead = self._lead(age_days=10)
        assert (li._age_days(lead['captured_at']) or 0) >= li.STALE_LEAD_DAYS


# ══════════════════════════════════════════════════════════════════════════════
# Report generation
# ══════════════════════════════════════════════════════════════════════════════

class TestReportGeneration:
    def _make_state(self, tmp_path, monkeypatch, leads=None, actions=None, insights=None):
        _isolated(tmp_path, monkeypatch)
        if leads:
            for l in leads:
                li._append_jsonl(li.LEADS_LOG, l)
        if actions:
            for a in actions:
                li._append_jsonl(li.LEAD_ACTIONS_PATH, a)
        if insights:
            for i in insights:
                li._append_jsonl(li.PROMO_INSIGHTS_LOG, i)

    def test_report_contains_section_headers(self, tmp_path, monkeypatch):
        self._make_state(tmp_path, monkeypatch)
        text = li.build_leads_report_section()
        assert '## Lead Capture & Profit Pipeline' in text
        assert 'New leads today' in text
        assert 'High-intent leads' in text
        assert 'Service-offer leads' in text
        assert 'Recommended follow-up' in text
        assert 'Stale unhandled leads' in text
        assert 'Promo insights' in text

    def test_report_with_buyer_lead(self, tmp_path, monkeypatch):
        lead = {
            'id': 'r001',
            'slug': 'vscode-exact-file-preview',
            'captured_at': li._now(),
            'title': 'Commercial license inquiry',
            'author': 'bigcorp',
            'url': 'https://github.com/x',
            'labels': [],
            'classification': 'buyer',
            'classification_reason': 'keyword:commercial',
            'lead_kind': 'service_offer',
            'classified_at': li._now(),
            'intent_score': 5,
            'action_status': 'pending',
            'suppressed': False,
        }
        self._make_state(tmp_path, monkeypatch, leads=[lead])
        text = li.build_leads_report_section()
        assert 'r001' in text
        assert 'buyer' in text
        assert 'Service-offer leads: 1' in text

    def test_report_empty_state_graceful(self, tmp_path, monkeypatch):
        self._make_state(tmp_path, monkeypatch)
        text = li.build_leads_report_section()
        assert 'None captured today' in text
        assert 'No high-intent' in text

    def test_report_totals_present(self, tmp_path, monkeypatch):
        self._make_state(tmp_path, monkeypatch)
        text = li.build_leads_report_section()
        assert 'Lead totals' in text
        assert 'Total leads:' in text


# ══════════════════════════════════════════════════════════════════════════════
# cmd_capture (with mocked GitHub)
# ══════════════════════════════════════════════════════════════════════════════

class TestCmdCapture:
    def _mock_issues(self, monkeypatch, issues_by_slug: dict):
        def fake_fetch(proj):
            return issues_by_slug.get(proj['slug'], [])
        monkeypatch.setattr(li, '_fetch_github_issues', fake_fetch)

    def _issue(self, number=1, title='Test', body='', author='alice', labels=None, state='open'):
        return {
            'number':   number,
            'title':    title,
            'body':     body,
            'user':     {'login': author},
            'labels':   [{'name': l} for l in (labels or [])],
            'state':    state,
            'html_url': f'https://github.com/toris-tree/vscode-exact-file-preview/issues/{number}',
        }

    def test_capture_new_issue(self, tmp_path, monkeypatch):
        _isolated(tmp_path, monkeypatch)
        self._mock_issues(monkeypatch, {'vscode-exact-file-preview': [self._issue(1, 'Bug report')]})
        result = li.cmd_capture()
        assert result['captured'] == 1
        assert result['skipped'] == 0
        leads = li.load_leads()
        assert len(leads) == 1
        assert leads[0]['title'] == 'Bug report'

    def test_capture_deduplicates_on_second_run(self, tmp_path, monkeypatch):
        _isolated(tmp_path, monkeypatch)
        self._mock_issues(monkeypatch, {'vscode-exact-file-preview': [self._issue(1, 'Bug report')]})
        li.cmd_capture()
        result2 = li.cmd_capture()
        assert result2['captured'] == 0
        assert result2['skipped'] == 1

    def test_capture_slug_filter(self, tmp_path, monkeypatch):
        _isolated(tmp_path, monkeypatch)
        self._mock_issues(monkeypatch, {
            'vscode-exact-file-preview': [self._issue(1, 'VSCode issue')],
            'github-timeline-focus':     [self._issue(2, 'Browser issue')],
        })
        result = li.cmd_capture(slug='vscode-exact-file-preview')
        assert result['captured'] == 1
        leads = li.load_leads()
        assert all(l['slug'] == 'vscode-exact-file-preview' for l in leads)


# ══════════════════════════════════════════════════════════════════════════════
# cmd_classify end-to-end
# ══════════════════════════════════════════════════════════════════════════════

class TestCmdClassify:
    def _seed_leads(self, leads: list):
        for l in leads:
            li._append_jsonl(li.LEADS_LOG, l)

    def _unclassified(self, lead_id: str, title: str, slug='vscode-exact-file-preview'):
        return {
            'id': lead_id,
            'slug': slug,
            'captured_at': li._now(),
            'title': title,
            'body_snippet': '',
            'author': 'user',
            'url': '',
            'labels': [],
            'classification': None,
            'classification_reason': None,
            'classified_at': None,
            'intent_score': None,
            'action_status': 'pending',
            'suppressed': False,
        }

    def test_classify_unclassified_leads(self, tmp_path, monkeypatch):
        _isolated(tmp_path, monkeypatch)
        self._seed_leads([
            self._unclassified('a001', 'Commercial license inquiry'),
            self._unclassified('a002', 'Bug: crashes on save'),
        ])
        count = li.cmd_classify()
        assert count == 2
        leads = li.load_leads()
        buyer = next(l for l in leads if l['id'] == 'a001')
        bug   = next(l for l in leads if l['id'] == 'a002')
        assert buyer['classification'] == 'buyer'
        assert bug['classification'] == 'user_support'
        assert buyer['intent_score'] == li.INTENT_SCORES['buyer']

    def test_classify_specific_lead(self, tmp_path, monkeypatch):
        _isolated(tmp_path, monkeypatch)
        self._seed_leads([
            self._unclassified('b001', 'Feature request'),
            self._unclassified('b002', 'Commercial use'),
        ])
        count = li.cmd_classify(lead_id='b001')
        assert count == 1
        leads = {l['id']: l for l in li.load_leads()}
        assert leads['b001']['classification'] == 'contributor'
        assert leads['b002']['classification'] is None

    def test_classify_is_idempotent(self, tmp_path, monkeypatch):
        _isolated(tmp_path, monkeypatch)
        self._seed_leads([self._unclassified('c001', 'Commercial inquiry')])
        li.cmd_classify()
        count2 = li.cmd_classify()
        assert count2 == 0  # already classified, nothing new


# ══════════════════════════════════════════════════════════════════════════════
# cmd_suppress
# ══════════════════════════════════════════════════════════════════════════════

class TestCmdSuppress:
    def _seed_lead(self, tmp_path, monkeypatch, lead_id='s001'):
        _isolated(tmp_path, monkeypatch)
        lead = {
            'id': lead_id,
            'slug': 'vscode-exact-file-preview',
            'captured_at': li._now(),
            'title': 'Spam message',
            'body_snippet': '',
            'author': 'spammer',
            'url': '',
            'labels': [],
            'classification': 'noise',
            'action_status': 'pending',
            'suppressed': False,
        }
        li._append_jsonl(li.LEADS_LOG, lead)

    def test_suppress_marks_lead(self, tmp_path, monkeypatch):
        self._seed_lead(tmp_path, monkeypatch)
        li.cmd_suppress('s001', 'obvious spam')
        leads = li.load_leads()
        lead  = leads[0]
        assert lead['suppressed'] is True
        assert lead['suppressed_reason'] == 'obvious spam'
        assert lead['action_status'] == 'suppressed'

    def test_suppress_nonexistent_raises(self, tmp_path, monkeypatch):
        self._seed_lead(tmp_path, monkeypatch)
        with pytest.raises(SystemExit):
            li.cmd_suppress('NOTEXIST')
