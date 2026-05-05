import live.event_context as eventctx


def test_gdelt_news_is_context_not_binary_event_window(monkeypatch):
    monkeypatch.setattr(eventctx, 'compute_sec_filings_context', lambda symbol: {'status': 'OK', 'available': True, 'binary_event_risk': False, 'event_flags': []})
    monkeypatch.setattr(eventctx, 'compute_corporate_actions_context', lambda symbol: {'status': 'OK', 'available': True, 'blockers': []})

    ctx = eventctx.compute_event_context('TSLA', {'status': 'OK', 'available': True, 'binary_event_risk': True, 'event_terms': ['merger']})

    assert ctx['event_mode'] is True
    assert ctx['binary_event_window'] is False
    assert ctx['events'][0]['type'] == 'news_event_context'
    assert ctx['events'][0]['hard_blocker'] is False


def test_sec_binary_event_sets_binary_event_window(monkeypatch):
    monkeypatch.setattr(eventctx, 'compute_sec_filings_context', lambda symbol: {'status': 'OK', 'available': True, 'binary_event_risk': True, 'event_flags': ['offering']})
    monkeypatch.setattr(eventctx, 'compute_corporate_actions_context', lambda symbol: {'status': 'OK', 'available': True, 'blockers': []})

    ctx = eventctx.compute_event_context('TSLA', {'status': 'OK', 'available': True, 'binary_event_risk': True, 'event_terms': ['merger']})

    assert ctx['binary_event_window'] is True
    assert any(e['type'] == 'sec_filing_event_risk' for e in ctx['events'])
