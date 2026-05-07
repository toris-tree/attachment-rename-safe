from __future__ import annotations
from live.providers.http_client import FetchResult
from live.providers.yahoo import parse_yahoo_candles
from live.providers.stooq import parse_stooq_candles
from live.providers.massive import parse_massive_aggs, parse_massive_snapshot, parse_massive_ticker_details
from live.providers.sec import parse_recent_filings
from live.providers.gdelt import parse_articles


def result(data):
    return FetchResult(True, "fixture", "fixture://", "2026-01-01T00:00:00Z", False, False, data, provider="fixture", confidence="high")


def test_yahoo_parser():
    r = result({"chart": {"result": [{"timestamp": [1], "indicators": {"quote": [{"open": [1], "high": [2], "low": [0.5], "close": [1.5], "volume": [100]}]}}]}})
    assert parse_yahoo_candles(r)[0]["close"] == 1.5


def test_stooq_parser():
    r = result([{"Date": "2026-01-01", "Open": "1", "High": "2", "Low": "0.5", "Close": "1.5", "Volume": "100"}])
    assert parse_stooq_candles(r)[0]["volume"] == 100


def test_massive_aggs_parser():
    r = result({"results": [{"t": 1767225600000, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 100, "vw": 1.2, "n": 9}]})
    row = parse_massive_aggs(r)[0]
    assert row["close"] == 1.5
    assert row["volume"] == 100


def test_massive_snapshot_parser():
    r = result({"ticker": {"lastQuote": {"p": 10.0, "P": 10.05, "s": 1, "S": 2}, "day": {"c": 10.1}, "prevDay": {"c": 9.9}}})
    row = parse_massive_snapshot(r)
    assert row["bid"] == 10.0
    assert row["ask"] == 10.05


def test_massive_ticker_details_parser():
    r = result({"results": {"primary_exchange": "XNAS", "market_cap": 123, "name": "Test Inc", "type": "CS", "active": True}})
    row = parse_massive_ticker_details(r)
    assert row["exchange"] == "XNAS"
    assert row["market_cap"] == 123


def test_sec_filings_parser():
    r = result({"filings": {"recent": {"form": ["8-K", "4"], "filingDate": ["2026-01-02", "2026-01-03"], "reportDate": ["2026-01-01", "2026-01-02"], "accessionNumber": ["a", "b"], "primaryDocument": ["a.htm", "b.htm"]}}})
    rows = parse_recent_filings(r)
    assert len(rows) == 1
    assert rows[0]["form"] == "8-K"


def test_gdelt_parser():
    r = result({"articles": [{"title": "A", "url": "https://x", "domain": "x", "seendate": "20260101000000"}]})
    assert parse_articles(r)[0]["title"] == "A"
