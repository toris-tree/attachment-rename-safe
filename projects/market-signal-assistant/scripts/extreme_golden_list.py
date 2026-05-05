#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, hashlib, os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "config" / "extreme_golden_policy.json"
DATA_DIR = Path(os.environ.get("MSA_EXTREME_GOLDEN_DATA_DIR", str(ROOT / "data" / "extreme-golden")))
EVENTS = DATA_DIR / "events.jsonl"
CANDIDATES = DATA_DIR / "candidates.jsonl"
ALERTS = DATA_DIR / "alerts_outbox.jsonl"
HOLDINGS = DATA_DIR / "holdings.jsonl"
BRIEF = DATA_DIR / "morning_brief_extreme_golden.json"
MAIN_HOLDINGS = ROOT / "holdings" / "holdings.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def load_policy() -> dict[str, Any]:
    return json.loads(POLICY_PATH.read_text())


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def labels(row: dict[str, Any]) -> set[str]:
    vals: list[str] = []
    for key in ("labels", "tags"):
        v = row.get(key) or []
        if isinstance(v, list):
            vals += [str(x).lower() for x in v]
    if row.get("final_state"):
        vals.append(str(row["final_state"]).lower())
    return set(vals)


def blockers(row: dict[str, Any]) -> list[Any]:
    b = row.get("blockers", [])
    if b in (None, False, ""):
        return []
    return b if isinstance(b, list) else [b]


def n(row: dict[str, Any], key: str, default: float) -> float:
    try:
        return float(row.get(key, default))
    except Exception:
        return default


def evidence_categories(evidence: Any) -> set[str]:
    if not isinstance(evidence, list):
        return set()
    cats = set()
    for e in evidence:
        if isinstance(e, dict) and e.get("category"):
            cats.add(str(e["category"]).lower())
    return cats


def evidence_fresh(row: dict[str, Any], max_hours: int) -> bool:
    evidence = row.get("evidence")
    if not isinstance(evidence, list):
        return False
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_hours)
    for e in evidence:
        if not isinstance(e, dict):
            return False
        ts = e.get("ts") or e.get("timestamp") or row.get("as_of") or row.get("timestamp")
        if not ts:
            return False
        try:
            if parse_time(str(ts)) < cutoff:
                return False
        except Exception:
            return False
    return True


def thesis_ok(row: dict[str, Any]) -> bool:
    t = row.get("thesis") or {}
    return all(bool(t.get(k)) for k in ("written_thesis", "base_case", "invalidation_condition", "time_horizon"))


def ticker_of(row: dict[str, Any]) -> str:
    return str(row.get("ticker") or row.get("symbol") or "").upper()


def normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    ticker = ticker_of(out)
    if ticker and not out.get("ticker"):
        out["ticker"] = ticker
    # Native MSA scan rows use state_vector for most scoring fields. Keep the
    # Extreme Golden policy strict, but allow future MSA rows that explicitly
    # expose EXTREME_GOLDEN to be evaluated without a separate adapter.
    sv = out.get("state_vector") if isinstance(out.get("state_vector"), dict) else {}
    for src, dst in (
        ("confidence", "confidence"),
        ("signal_quality", "score"),
        ("risk_score", "risk_score"),
        ("final_state", "final_state"),
    ):
        if out.get(dst) is None and sv.get(src) is not None:
            out[dst] = sv.get(src)
    if out.get("regime") is None:
        out["regime"] = out.get("regime_state") or sv.get("regime_state")
    if out.get("blockers") is None and sv.get("blockers") is not None:
        out["blockers"] = sv.get("blockers")
    if out.get("actionable") is None and sv.get("actionable") is not None:
        out["actionable"] = sv.get("actionable")
    return out


def qualifies(row: dict[str, Any], policy: dict[str, Any]) -> tuple[bool, list[str], list[str]]:
    reasons: list[str] = []
    cautions: list[str] = []
    labs = labels(row)
    if not policy.get("enabled", True): reasons.append("policy_disabled")
    if str(row.get("final_state", "")).upper() not in policy["allowed_final_states"]: reasons.append("final_state_not_extreme_golden")
    if policy.get("require_actionable") and row.get("actionable") is not True: reasons.append("not_actionable")
    if policy.get("require_not_suppressed") and bool(row.get("suppressed", False)): reasons.append("suppressed")
    if policy.get("require_no_blockers") and blockers(row): reasons.append("has_blockers")
    if n(row, "score", 0) < policy["min_score"]: reasons.append("score_below_threshold")
    if n(row, "confidence", 0) < policy["min_confidence"]: reasons.append("confidence_below_threshold")
    if n(row, "regime_score", 100) < policy["min_regime_score"]: reasons.append("regime_score_below_threshold")
    if n(row, "risk_score", 0) > policy["max_risk_score"]: reasons.append("risk_score_above_threshold")
    for lab in policy.get("required_labels_all", []):
        if lab.lower() not in labs: reasons.append(f"missing_label:{lab}")
    for lab in policy.get("blocked_labels_any", []):
        if lab.lower() in labs: reasons.append(f"blocked_label:{lab}")
    for lab in policy.get("caution_labels_any", []):
        if lab.lower() in labs: cautions.append(f"caution_label:{lab}")
    ev = row.get("evidence") or []
    if not isinstance(ev, list) or len(ev) < policy["min_evidence_count"]: reasons.append("insufficient_evidence_count")
    if len(evidence_categories(ev)) < policy["min_evidence_categories"]: reasons.append("insufficient_evidence_categories")
    if policy.get("require_no_contradictions") and row.get("contradictions"): reasons.append("has_contradictions")
    if policy.get("require_negative_evidence_scan") and row.get("negative_evidence_scan") is not True: reasons.append("missing_negative_evidence_scan")
    if not thesis_ok(row): reasons.append("incomplete_thesis")
    if not evidence_fresh(row, int(policy["max_evidence_age_hours"])): reasons.append("stale_or_missing_evidence_timestamps")
    regime = str(row.get("regime", "")).lower()
    if policy.get("require_supportive_regime") and regime not in policy["allowed_regimes"]: reasons.append("unsupported_regime")
    return (not reasons, reasons, cautions)


def event_id(obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def add_candidate(row: dict[str, Any], policy: dict[str, Any], source: str) -> dict[str, Any]:
    ts = now_iso()
    hold = policy["hold_window"]
    ticker = str(row["ticker"]).upper()
    candidate = {
        "id": event_id({"ticker": ticker, "source": source, "ts": ts}),
        "ticker": ticker,
        "status": "candidate",
        "first_detected_at": ts,
        "source": source,
        "research_only": True,
        "manual_review_required": True,
        "auto_buy_supported": False,
        "score": row.get("score"),
        "confidence": row.get("confidence"),
        "regime": row.get("regime"),
        "hold_window": {
            "min_days": hold["default_min_days"],
            "base_days": hold["default_base_days"],
            "max_days": hold["default_max_days"],
            "daily_reassessment_required": hold["daily_reassessment_required"],
            "status": "planning_estimate_not_sell_date"
        },
        "thesis": row.get("thesis", {}),
        "invalidation": {
            "rules": policy["exit_rules"],
            "watch": row.get("invalidation_watch", [])
        },
        "evidence": row.get("evidence", []),
        "cautions": row.get("cautions", []),
        "disclaimer": policy["investment_disclaimer"]
    }
    append_jsonl(CANDIDATES, candidate)
    append_jsonl(EVENTS, {"ts": ts, "type": "candidate_added", "ticker": ticker, "candidate_id": candidate["id"], "source": source})
    return candidate


def existing_open_candidate(ticker: str) -> dict[str, Any] | None:
    for candidate in reversed(read_jsonl(CANDIDATES)):
        if str(candidate.get("ticker", "")).upper() == ticker and candidate.get("status") == "candidate":
            return candidate
    return None


def alert_for_candidate(c: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    return {
        "ts": now_iso(),
        "type": "instant_notification",
        "event": "new_candidate",
        "ticker": c["ticker"],
        "title": f"EXTREME GOLDEN CANDIDATE: {c['ticker']}",
        "message": (
            f"EXTREME GOLDEN CANDIDATE: {c['ticker']}\n"
            f"Confidence: {c.get('confidence')}\n"
            f"Approx hold: {c['hold_window']['base_days']} days base / "
            f"{c['hold_window']['min_days']}-{c['hold_window']['max_days']} day range\n"
            f"Status: candidate, not owned unless manually marked\n"
            f"Why: {c.get('thesis', {}).get('base_case', 'see evidence')}\n"
            f"Invalidation: {c.get('thesis', {}).get('invalidation_condition', 'see invalidation watch')}\n"
            "Action: review manually; no auto-buy."
        ),
        "delivery_mode": policy["instant_alerts"]["delivery_mode"],
        "manual_review_required": True,
        "research_only": True
    }


def scan_rows(rows: list[dict[str, Any]], source: str) -> dict[str, Any]:
    policy = load_policy()
    added, rejected, deduped = [], [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        row = normalize_row(row)
        ticker = ticker_of(row)
        if not ticker:
            continue
        ok, reasons, cautions = qualifies(row, policy)
        if ok:
            if existing_open_candidate(ticker):
                deduped.append({"ticker": ticker, "reason": "open_candidate_exists"})
                continue
            row["cautions"] = cautions
            c = add_candidate(row, policy, source)
            added.append(c)
            if policy["instant_alerts"].get("enabled"):
                append_jsonl(ALERTS, alert_for_candidate(c, policy))
        else:
            rejected.append({"ticker": ticker, "reasons": reasons})
    return {"added": added, "deduped": deduped, "rejected": rejected, "alerts_outbox": str(ALERTS)}


def scan_file(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text())
    rows = data if isinstance(data, list) else data.get("rows") or data.get("signals") or [data]
    return scan_rows(rows, str(path))


def latest_by_ticker(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out = {}
    for r in rows:
        t = str(r.get("ticker", "")).upper()
        if t:
            out[t] = r
    return out


def active_holdings_by_ticker() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = latest_by_ticker(read_jsonl(HOLDINGS))
    data = load_json(MAIN_HOLDINGS, {"holdings": []})
    for h in data.get("holdings", []):
        if not isinstance(h, dict) or not h.get("symbol") or not h.get("active", True):
            continue
        ticker = str(h["symbol"]).upper()
        out.setdefault(ticker, {"ticker": ticker, "source": "holdings/holdings.json", **h})
    return out


def morning_brief() -> dict[str, Any]:
    policy = load_policy()
    candidates = latest_by_ticker(read_jsonl(CANDIDATES))
    holdings = active_holdings_by_ticker()
    owned = set(holdings)
    not_owned = [c for t, c in candidates.items() if t not in owned and c.get("status") == "candidate"]
    brief = {
        "ts": now_iso(),
        "title": "Extreme Golden / Holdings Morning Brief Block",
        "sections": {
            "current_holdings": list(holdings.values()) if policy["morning_brief"].get("include_current_holdings") else [],
            "extreme_golden_candidates_not_owned": not_owned if policy["morning_brief"].get("include_extreme_golden_candidates_not_owned") else [],
            "changes_since_yesterday": [],
            "required_lines": [
                "Current holdings: thesis status, hold/exit signal, days held vs planned window, invalidation watch.",
                "Extreme Golden not owned: first detected time, approximate hold window, current confidence, still valid yes/no, buy/watch/pass reason.",
                "Changes: new candidate, expired/invalidated candidate, holding upgraded/downgraded, strong exit signal."
            ]
        },
        "research_only": True,
        "no_trade_execution": True
    }
    BRIEF.write_text(json.dumps(brief, indent=2, sort_keys=True), encoding="utf-8")
    return brief


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("input_json")
    sub.add_parser("morning-brief")
    args = ap.parse_args()
    if args.cmd == "scan":
        print(json.dumps(scan_file(Path(args.input_json)), indent=2, sort_keys=True))
    elif args.cmd == "morning-brief":
        print(json.dumps(morning_brief(), indent=2, sort_keys=True))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
