import subprocess

import cli.thoughts as thoughts


def test_thoughts_runs_ticker_brief_without_watchlist_requirement(monkeypatch):
    calls = []

    def fake_run(cmd, cwd, text, capture_output):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout='NVDA — WATCHLIST\nbrief text\n', stderr='')

    monkeypatch.setattr(thoughts.subprocess, 'run', fake_run)

    assert thoughts.run_ticker_brief('NVDA') == 'NVDA — WATCHLIST\nbrief text'
    assert calls == [['python3', 'live/cli.py', 'ticker', 'NVDA', '--brief']]
