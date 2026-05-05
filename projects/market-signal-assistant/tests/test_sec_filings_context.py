import types
from datetime import datetime, timedelta, timezone

import live.sec_filings_context as secctx


class DummyProvider:
    def __init__(self, cfg):
        pass

    def company_tickers(self):
        return types.SimpleNamespace(available=True, status='ok', data={'0': {'ticker': 'TSLA', 'cik_str': 1318605}}, provider='sec_submissions')

    def submissions(self, cik):
        return types.SimpleNamespace(available=True, status='ok', data={}, provider='sec_submissions')

    def filing_text(self, cik, accession_number, primary_document):
        text = 'public offering dilution merger earnings guidance'
        return types.SimpleNamespace(available=True, status='ok', data=text, source='sec://filing', provider='sec_submissions')


def test_10q_flags_are_context_only_not_hard_event(monkeypatch):
    monkeypatch.setattr(secctx, 'SecSubmissionsProvider', DummyProvider)
    monkeypatch.setattr(secctx, 'ticker_to_cik', lambda result, sym: '0001318605')
    monkeypatch.setattr(secctx, 'record_provider_result', lambda result: None)
    monkeypatch.setattr(secctx, 'parse_recent_filings', lambda result, forms, limit: [
        {'form': '10-Q', 'filing_date': '2026-04-23', 'accession_number': '1', 'primary_document': 'tsla-10q.htm'},
    ])

    ctx = secctx.compute_sec_filings_context('TSLA')

    assert ctx['event_flags'] == []
    assert set(ctx['context_only_flags']) >= {'dilution', 'merger'}
    assert ctx['binary_event_risk'] is False
    assert ctx['filings'][0]['hard_event_flags'] == []
    assert set(ctx['filings'][0]['context_only_flags']) >= {'dilution', 'merger'}


def test_8k_flags_remain_hard_event(monkeypatch):
    monkeypatch.setattr(secctx, 'SecSubmissionsProvider', DummyProvider)
    monkeypatch.setattr(secctx, 'ticker_to_cik', lambda result, sym: '0001318605')
    monkeypatch.setattr(secctx, 'record_provider_result', lambda result: None)
    recent_date = datetime.now(timezone.utc).date().isoformat()
    monkeypatch.setattr(secctx, 'parse_recent_filings', lambda result, forms, limit: [
        {'form': '8-K', 'filing_date': recent_date, 'accession_number': '2', 'primary_document': 'tsla-8k.htm'},
    ])

    ctx = secctx.compute_sec_filings_context('TSLA')

    assert set(ctx['event_flags']) >= {'dilution', 'merger'}
    assert ctx['context_only_flags'] == []
    assert ctx['binary_event_risk'] is True
    assert set(ctx['filings'][0]['hard_event_flags']) >= {'dilution', 'merger'}


def test_old_8k_flags_are_context_only(monkeypatch):
    monkeypatch.setattr(secctx, 'SecSubmissionsProvider', DummyProvider)
    monkeypatch.setattr(secctx, 'ticker_to_cik', lambda result, sym: '0001318605')
    monkeypatch.setattr(secctx, 'record_provider_result', lambda result: None)
    old_date = (datetime.now(timezone.utc).date() - timedelta(days=14)).isoformat()
    monkeypatch.setattr(secctx, 'parse_recent_filings', lambda result, forms, limit: [
        {'form': '8-K', 'filing_date': old_date, 'accession_number': '2', 'primary_document': 'tsla-old-8k.htm'},
    ])

    ctx = secctx.compute_sec_filings_context('TSLA')

    assert ctx['event_flags'] == []
    assert set(ctx['context_only_flags']) >= {'dilution', 'merger'}
    assert ctx['binary_event_risk'] is False
