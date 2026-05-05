"""SEC filings context: official-source event flags, fail-closed."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

from live.provider_health import record_provider_result
from live.providers.base import ProviderConfig
from live.providers.sec import SecSubmissionsProvider, classify_filing_text, parse_recent_filings, ticker_to_cik

HIGH_RISK_FLAGS = {"dilution", "offering", "merger", "bankruptcy", "auditor_change"}
HARD_EVENT_FORMS = {"8-K"}
CONTEXT_ONLY_FORMS = {"10-Q", "10-K"}
HARD_EVENT_MAX_AGE_DAYS = 3


def _filing_age_days(filing_date: Any) -> int | None:
    try:
        filed = date.fromisoformat(str(filing_date))
    except Exception:
        return None
    return (datetime.now(timezone.utc).date() - filed).days


def compute_sec_filings_context(symbol: str) -> dict[str, Any]:
    sym = symbol.upper()
    cfg = ProviderConfig(ROOT / "config" / "data_providers.json")
    if not cfg.external_calls_enabled or not cfg.provider_enabled("sec_submissions"):
        return {"status": "DATA_BLOCKED", "available": False, "symbol": sym, "reason": "sec_submissions_disabled_or_missing_user_agent", "filings": [], "event_flags": []}

    provider = SecSubmissionsProvider(cfg)
    tickers = provider.company_tickers()
    record_provider_result(tickers)
    cik = ticker_to_cik(tickers, sym)
    if not cik:
        return {"status": "DATA_BLOCKED", "available": False, "symbol": sym, "reason": "ticker_cik_lookup_failed", "provider_status": tickers.status, "filings": [], "event_flags": []}

    submissions = provider.submissions(cik)
    record_provider_result(submissions)
    filings = parse_recent_filings(submissions, forms={"8-K", "10-Q", "10-K"}, limit=5)
    if not submissions.available:
        return {"status": "DATA_BLOCKED", "available": False, "symbol": sym, "cik": cik, "reason": "sec_submissions_unavailable", "provider_status": submissions.status, "error": submissions.error, "filings": [], "event_flags": []}

    classified = []
    flags: set[str] = set()
    context_flags: set[str] = set()
    for filing in filings[:5]:
        doc = filing.get("primary_document")
        acc = filing.get("accession_number")
        if not doc or not acc:
            continue
        text_result = provider.filing_text(cik, str(acc), str(doc))
        record_provider_result(text_result)
        file_flags = classify_filing_text(text_result.data if text_result.available and isinstance(text_result.data, str) else None)
        form = str(filing.get("form") or "")
        age_days = _filing_age_days(filing.get("filing_date"))
        hard_event_current = form in HARD_EVENT_FORMS and age_days is not None and 0 <= age_days <= HARD_EVENT_MAX_AGE_DAYS
        if hard_event_current:
            flags.update(file_flags)
        elif form in HARD_EVENT_FORMS or form in CONTEXT_ONLY_FORMS:
            context_flags.update(file_flags)
        classified.append({
            **filing,
            "available": text_result.available,
            "provider_status": text_result.status,
            "event_flags": file_flags,
            "hard_event_flags": sorted(file_flags if hard_event_current else []),
            "context_only_flags": sorted(file_flags if not hard_event_current else []),
            "filing_age_days": age_days,
            "source": text_result.source,
        })

    return {
        "status": "OK",
        "available": True,
        "symbol": sym,
        "cik": cik,
        "filings": classified or filings,
        "event_flags": sorted(flags),
        "context_only_flags": sorted(context_flags - flags),
        "binary_event_risk": bool(flags & HIGH_RISK_FLAGS),
        "official_source": "SEC",
        "confidence": 90.0 if classified else 65.0,
    }
