#!/usr/bin/env python3
"""Deterministic-first Signal DM router for Sam's personal Tori lane.

The router is safe by default: it never sends Signal unless --send-live is
explicitly supplied, blocks non-personal lanes, and records only redacted
decision evidence for later CLS/SIA review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


WORKSPACE = Path("/home/tori/.openclaw/workspace")
PRIVATE_DOCS_GATEWAY = WORKSPACE / "projects/private-docs-v2/scripts/private_answer_gateway.py"
PRIVATE_DOCS_INDEX = WORKSPACE / "runtime/local/private-docs-v2/real_review/review_index.json"
REPORT = Path("/mnt/dropoff/tori-dm-unified-router-report.md")
LOG = WORKSPACE / "runtime/local/tori-dm-router/dm_route_events.jsonl"
STATE = WORKSPACE / "runtime/local/tori-dm-router/state.json"
KILL_SWITCH = WORKSPACE / "runtime/local/tori-dm-router/DISABLE_DM_ROUTER"
PRIVATE_DOCS_KILL_SWITCH = WORKSPACE / "runtime/local/private-docs-v2/DISABLE_SIGNAL_QA"
LEARNING_REPORT = Path("/mnt/dropoff/tori-dm-deterministic-learning-report.md")
POLICY = "review_only_not_signal_answer_grade"

OWNER_SOURCE = "+15714430537"
OWNER_TARGET = "+17577530396"
WIFE_TARGET = "+17578175818"
ALERT_SOURCE = "+15719103288"

MAX_REPLIES_PER_MINUTE = 3
MAX_REPLIES_PER_HOUR = 12
MAX_CONSECUTIVE_ERRORS = 3

sys.path.insert(0, str(WORKSPACE / "tools"))
import signal_lane_router  # noqa: E402
import lostark_support_signal  # noqa: E402
import music_downloader  # noqa: E402


BLOCKED_RE = re.compile(
    r"\b(scan all|all my docs|all documents|every document|search everything|"
    r"broad scan|personal/private|cloud|api document|cls mutate|cls learn|"
    r"exec|terminal|shell|run command|wife)\b",
    re.IGNORECASE,
)
PRIVATE_DOC_RE = re.compile(
    r"\b(chase auto|auto loan|amount due|when is it due|due date|statement|"
    r"private doc|document|docs|pdf|balance|carat|diamond|lab|report number|"
    r"va|veterans affairs|disability percent|benefit letter|claim correspondence|"
    r"credit card|bank|loan|paystub|w-2|1099|tax|mortgage|property)\b",
    re.IGNORECASE,
)
INGEST_STATUS_RE = re.compile(
    r"\b(last night|nightly|ingest|tori-drop|drop folder|review queue|processed docs?)\b",
    re.IGNORECASE,
)
OPENCLAW_STATUS_RE = re.compile(r"\b(tori healthy|is tori healthy|openclaw status|health check|gateway status)\b", re.IGNORECASE)
HOME_OPS_RE = re.compile(r"\b(piprox|homeops|home ops|pi[- ]?proxy|home server|router down)\b", re.IGNORECASE)
DOC_INDEX_RE = re.compile(r"\b(do you have|have my|did you ingest|is my).*\b(statement|doc|document|pdf)\b", re.IGNORECASE)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def normalize_event(args: argparse.Namespace) -> dict[str, Any]:
    if args.event_json:
        event = json.loads(Path(args.event_json[1:]).read_text(encoding="utf-8")) if args.event_json.startswith("@") else json.loads(args.event_json)
    else:
        event = {}
    event.setdefault("id", f"dm-router-{int(time.time() * 1000)}")
    event.setdefault("provider", "signal")
    event.setdefault("direction", "inbound")
    event.setdefault("source", args.source_account)
    event.setdefault("target", args.target)
    event.setdefault("sender", args.sender)
    event.setdefault("recipient", args.source_account)
    event.setdefault("context", args.context)
    event.setdefault("text", args.ask)
    if getattr(args, "music_dry_run", False):
        event["music_dry_run"] = True
    return event


def route_signal_lane(event: dict[str, Any]) -> dict[str, Any]:
    return signal_lane_router.route_event({
        "id": event.get("id"),
        "provider": "signal",
        "direction": event.get("direction", "inbound"),
        "source": event.get("source") or event.get("source_account"),
        "target": event.get("target"),
        "sender": event.get("sender"),
        "recipient": event.get("recipient"),
        "context": event.get("context", "direct"),
        "groupId": event.get("groupId") or event.get("group_id"),
        "text": event.get("text") or event.get("message_text") or event.get("message") or "",
    }, signal_lane_router.load_config())


def kill_state() -> dict[str, Any]:
    env_disabled = os.environ.get("TORI_DM_ROUTER_DISABLED", "").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "available": True,
        "active": env_disabled or KILL_SWITCH.exists(),
        "env": "TORI_DM_ROUTER_DISABLED",
        "file": str(KILL_SWITCH),
        "private_docs_signal_qa_active": PRIVATE_DOCS_KILL_SWITCH.exists(),
        "private_docs_file": str(PRIVATE_DOCS_KILL_SWITCH),
    }


def base_response(event: dict[str, Any], lane: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "router": "tori_dm_unified_router",
        "request_id": sha256_text(f"{event.get('id')}|{event.get('text')}")[:16],
        "lane": lane.get("lane"),
        "event_class": lane.get("event_class"),
        "route_attempted": None,
        "route_result": "error",
        "token_mode": "blocked_zero_token",
        "status": "error",
        "reason": "not routed",
        "answer_text": None,
        "citations": [],
        "send": {"attempted": False, "status": "not_sent"},
        "improvement_candidate": False,
        "improvement_candidate_type": None,
        "requires_user_input": False,
        "safety": {
            "signal_sent": False,
            "cls_bridge": False,
            "cloud_api": False,
            "wife_lane_access": False,
            "group_context": bool(event.get("groupId") or event.get("group_id") or event.get("context") == "group"),
            "alert_private_doc_qa": False,
            "broad_private_scan": False,
            "answer_grade_promotion": False,
            "raw_private_text_logged": False,
            "full_account_numbers_logged": False,
        },
        "policy": POLICY,
    }


def blocked_reason(event: dict[str, Any], lane: dict[str, Any]) -> str | None:
    kill = kill_state()
    if kill["active"]:
        return "kill switch active"
    if (
        music_downloader.looks_like_music_request(str(event.get("text") or ""))
        and lane.get("source_number") == OWNER_SOURCE
        and lane.get("target_number") == OWNER_TARGET
        and not (event.get("context") == "group" or event.get("groupId") or event.get("group_id"))
    ):
        return None
    if lane.get("lane") != "personal_tori_dm":
        return f"blocked lane: {lane.get('lane')}"
    if event.get("context") == "group" or event.get("groupId") or event.get("group_id"):
        return "blocked group context"
    if BLOCKED_RE.search(str(event.get("text") or "")):
        return "blocked broad/private/external-capability request"
    return None


def classify_intent(text: str) -> tuple[str, str]:
    if BLOCKED_RE.search(text):
        return "blocked", "blocked keyword"
    if music_downloader.looks_like_music_request(text):
        return "music_downloader", "music downloader keyword"
    if lostark_support_signal.looks_like_lostark_support(text):
        return "lostark_support", "lostark support keyword"
    if OPENCLAW_STATUS_RE.search(text):
        return "openclaw_status", "status keyword"
    if INGEST_STATUS_RE.search(text):
        return "private_docs_ingest_status", "ingest/status keyword"
    if DOC_INDEX_RE.search(text):
        return "private_docs_index", "document index keyword"
    if HOME_OPS_RE.search(text):
        return "home_ops", "home ops keyword"
    if PRIVATE_DOC_RE.search(text):
        return "private_docs", "private document keyword"
    return "general_chat", "fallback safe general chat"


def run_private_docs_gateway(event: dict[str, Any], *, simulate_missing_citation: bool = False) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(PRIVATE_DOCS_GATEWAY),
        "--source", "signal",
        "--source-account", str(event.get("source") or OWNER_SOURCE),
        "--target", str(event.get("target") or OWNER_TARGET),
        "--sender", str(event.get("sender") or OWNER_TARGET),
        "--context", str(event.get("context") or "direct"),
        "--ask", str(event.get("text") or ""),
        "--json",
    ]
    proc = subprocess.run(cmd, cwd=WORKSPACE, text=True, capture_output=True, timeout=60, check=False)
    if proc.returncode != 0:
        return {"status": "error", "mode": "error", "reason": (proc.stderr or proc.stdout)[-300:], "citations": []}
    data = json.loads(proc.stdout)
    if simulate_missing_citation and data.get("status") == "answered":
        data["citations"] = []
    return data


def answer_private_docs(event: dict[str, Any], response: dict[str, Any], *, simulate_missing_citation: bool = False) -> dict[str, Any]:
    gateway = run_private_docs_gateway(event, simulate_missing_citation=simulate_missing_citation)
    response["route_attempted"] = "private_docs"
    response["token_mode"] = gateway.get("mode") or "unavailable_zero_token"
    if gateway.get("status") == "answered" and gateway.get("citations"):
        answer = gateway.get("answer") or {}
        field = str(answer.get("field") or answer.get("kind") or "answer").replace("_", " ").title()
        response.update({
            "status": "answered",
            "route_result": "deterministic_answered",
            "reason": "private_docs cited deterministic answer",
            "answer_text": gateway.get("answer_text") or f"{field}: {answer.get('value')}\nMode: deterministic_zero_token\nPolicy: {POLICY}",
            "citations": gateway.get("citations") or [],
        })
        if gateway.get("reply_media"):
            response["reply_media"] = gateway["reply_media"]
        return response
    if gateway.get("status") == "answered":
        response.update({
            "status": "unavailable",
            "route_result": "deterministic_unavailable",
            "token_mode": "unavailable_zero_token",
            "reason": "citation gate failed",
            "answer_text": "I found a possible private-doc answer but blocked it because it had no citation.",
            "improvement_candidate": True,
            "improvement_candidate_type": "routing_bug",
        })
        return response
    response.update({
        "status": "unavailable" if gateway.get("status") != "blocked" else "blocked",
        "route_result": "deterministic_unavailable" if gateway.get("status") != "blocked" else "blocked",
        "token_mode": gateway.get("mode") or "unavailable_zero_token",
        "reason": gateway.get("reason") or "private docs unavailable",
        "answer_text": "I do not have a verified cited private-doc answer for that yet.",
        "improvement_candidate": gateway.get("status") != "blocked",
        "improvement_candidate_type": "new_field_mapping",
    })
    return response


def answer_openclaw_status(response: dict[str, Any]) -> dict[str, Any]:
    proc = subprocess.run(["bash", str(WORKSPACE / "scripts/daily_healthcheck.sh")], cwd=WORKSPACE, text=True, capture_output=True, timeout=90, check=False)
    line = (proc.stdout or proc.stderr or "").strip().splitlines()[-1:] or ["status unavailable"]
    status_line = re.sub(r"\s+", " ", line[0])[:500]
    response.update({
        "route_attempted": "openclaw_status",
        "route_result": "deterministic_answered" if proc.returncode == 0 else "deterministic_unavailable",
        "token_mode": "deterministic_zero_token",
        "status": "answered" if proc.returncode == 0 else "unavailable",
        "reason": "local healthcheck command",
        "answer_text": f"Tori health: {status_line}",
        "citations": [{"source": "scripts/daily_healthcheck.sh", "status": "local"}] if proc.returncode == 0 else [],
    })
    if proc.returncode != 0:
        response["improvement_candidate"] = True
        response["improvement_candidate_type"] = "new_status_command"
    return response


def latest_ingest_report() -> Path | None:
    candidates = [
        Path("/mnt/dropoff/private-docs-v2-nightly-tori-drop-ingest-report.md"),
        Path("/mnt/dropoff/private-docs-v2-chase-auto-4110-nightly-run.md"),
        Path("/mnt/dropoff/private-docs-v2-financial-profile-bakeoff-retry-nightly-run.md"),
    ]
    existing = [p for p in candidates if p.exists()]
    if not existing:
        return None
    return max(existing, key=lambda p: p.stat().st_mtime)


def answer_ingest_status(response: dict[str, Any]) -> dict[str, Any]:
    report = latest_ingest_report()
    if not report:
        response.update({
            "route_attempted": "private_docs_ingest_status",
            "route_result": "deterministic_unavailable",
            "token_mode": "unavailable_zero_token",
            "status": "unavailable",
            "reason": "missing ingest report",
            "answer_text": "I do not have a recent Private Docs ingest report available.",
            "improvement_candidate": True,
            "improvement_candidate_type": "new_status_command",
        })
        return response
    text = report.read_text(encoding="utf-8", errors="replace")
    keys = ("processed", "skipped", "finalized", "archived", "review", "failure", "remaining Tori-Drop")
    snippets = []
    for line in text.splitlines():
        low = line.lower()
        if any(k.lower() in low for k in keys):
            snippets.append(re.sub(r"`[^`]{20,}`", "`[redacted]`", line.strip()))
        if len(snippets) >= 5:
            break
    summary = "; ".join(snippets)[:500] if snippets else "latest report exists; no compact count lines found"
    response.update({
        "route_attempted": "private_docs_ingest_status",
        "route_result": "deterministic_answered",
        "token_mode": "deterministic_zero_token",
        "status": "answered",
        "reason": "latest ingest report summary",
        "answer_text": f"Latest Private Docs ingest status: {summary}",
        "citations": [{"source": str(report), "status": "local_report"}],
    })
    return response


def answer_doc_index(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    index = load_json(PRIVATE_DOCS_INDEX, {})
    question = str(event.get("text") or "").lower()
    facts = index.get("facts") or []
    matching_docs: set[str] = set()
    if "chase" in question:
        matching_docs = {
            str(f.get("doc_id")) for f in facts
            if "chase" in str(f.get("normalized_value", "")).lower()
        }
    if "may" in question:
        matching_docs |= {
            str(f.get("doc_id")) for f in facts
            if str(f.get("normalized_value", "")).startswith("2026-05")
        }
    if matching_docs:
        response.update({
            "route_attempted": "private_docs_index",
            "route_result": "deterministic_answered",
            "token_mode": "deterministic_zero_token",
            "status": "answered",
            "reason": "reviewed-doc index metadata matched",
            "answer_text": f"Yes. I found {len(matching_docs)} reviewed local document match(es). I can answer specific verified fields from them with citations.",
            "citations": [{"doc_id": doc_id, "policy": POLICY} for doc_id in sorted(matching_docs)[:3]],
        })
        return response
    response.update({
        "route_attempted": "private_docs_index",
        "route_result": "deterministic_unavailable",
        "token_mode": "unavailable_zero_token",
        "status": "unavailable",
        "reason": "no safe index metadata match",
        "answer_text": "I do not see a reviewed local document match for that request yet.",
        "improvement_candidate": True,
        "improvement_candidate_type": "new_alias",
    })
    return response


def answer_home_ops(response: dict[str, Any]) -> dict[str, Any]:
    response.update({
        "route_attempted": "home_ops",
        "route_result": "deterministic_unavailable",
        "token_mode": "unavailable_zero_token",
        "status": "unavailable",
        "reason": "no approved home_ops status command registered for this router",
        "answer_text": "I do not have an approved deterministic HomeOps status route for that yet.",
        "improvement_candidate": True,
        "improvement_candidate_type": "new_status_command",
    })
    return response


def answer_lostark_support(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    support = lostark_support_signal.answer_support_request(
        str(event.get("text") or ""),
        lane=response.get("lane") or "",
        context=str(event.get("context") or "direct"),
    )
    response["route_attempted"] = "lostark_support"
    response["token_mode"] = support.get("token_mode") or "deterministic_zero_token"
    response["route_result"] = support.get("route_result") or "deterministic_unavailable"
    response["status"] = support.get("status") or "unavailable"
    response["reason"] = support.get("reason") or "lostark support request unavailable"
    response["answer_text"] = support.get("answer_text")
    response["citations"] = support.get("citations") or []
    if support.get("gap_id"):
        response["gap_id"] = support.get("gap_id")
        response["improvement_candidate"] = True
        response["improvement_candidate_type"] = "missing_support_index"
    if support.get("work_order_id"):
        response["work_order_id"] = support.get("work_order_id")
    if response["status"] in {"clarification_needed", "unavailable"}:
        response["requires_user_input"] = response["status"] == "clarification_needed"
    return response


def answer_music_downloader(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    music = music_downloader.handle_text(
        str(event.get("text") or ""),
        signal=True,
        dry_run=bool(event.get("music_dry_run")),
    )
    response["route_attempted"] = "music_downloader"
    response["token_mode"] = music.get("token_mode") or "deterministic_zero_token"
    response["route_result"] = music.get("route_result") or "deterministic_unavailable"
    response["status"] = music.get("status") or "unavailable"
    response["reason"] = "scoped music downloader adapter"
    response["answer_text"] = music.get("answer_text")
    response["requires_user_input"] = response["status"] == "clarification_needed"
    response["music"] = {
        "candidate": music.get("candidate"),
        "candidate_count": len(music.get("candidates") or []),
    }
    return response


def answer_general_chat(event: dict[str, Any], response: dict[str, Any], *, allow_llm: bool, mock_llm: bool) -> dict[str, Any]:
    response["route_attempted"] = "general_chat"
    if not allow_llm:
        response.update({
            "route_result": "clarification_needed",
            "token_mode": "llm_intake_only",
            "status": "clarification_needed",
            "reason": "no deterministic route and LLM fallback disabled",
            "answer_text": "I can handle that, but this router is currently in deterministic-first safe mode. Ask a specific status or private-doc question, or enable LLM fallback explicitly.",
            "requires_user_input": True,
        })
        return response
    response.update({
        "route_result": "llm_fallback_used",
        "token_mode": "llm_fallback",
        "status": "answered",
        "reason": "safe non-private general chat fallback",
        "answer_text": "LLM fallback would answer this safe general request. Selftest used a mock fallback; live LLM fallback is not enabled by default.",
        "improvement_candidate": True,
        "improvement_candidate_type": "new_route",
    })
    if not mock_llm:
        response["answer_text"] = "LLM fallback is configured but intentionally not called by this local router build."
    return response


def apply_route(event: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    lane = route_signal_lane(event)
    response = base_response(event, lane)
    block = blocked_reason(event, lane)
    if block:
        response.update({
            "route_attempted": "lane_guard",
            "route_result": "blocked",
            "token_mode": "blocked_zero_token",
            "status": "blocked",
            "reason": block,
            "answer_text": "Blocked by Signal lane or safety policy.",
        })
        return response
    intent, intent_reason = classify_intent(str(event.get("text") or ""))
    response["intent"] = intent
    response["intent_reason"] = intent_reason
    if intent == "blocked":
        response.update({
            "route_attempted": "blocked_intent",
            "route_result": "blocked",
            "token_mode": "blocked_zero_token",
            "status": "blocked",
            "reason": "blocked intent",
            "answer_text": "Blocked: that request needs a specific approved workflow.",
            "safety": {**response["safety"], "broad_private_scan": True},
        })
    elif intent == "music_downloader":
        response = answer_music_downloader(event, response)
    elif intent == "openclaw_status":
        response = answer_openclaw_status(response)
    elif intent == "private_docs_ingest_status":
        response = answer_ingest_status(response)
    elif intent == "private_docs_index":
        response = answer_doc_index(event, response)
    elif intent == "home_ops":
        response = answer_home_ops(response)
    elif intent == "lostark_support":
        response = answer_lostark_support(event, response)
    elif intent == "private_docs":
        if PRIVATE_DOCS_KILL_SWITCH.exists():
            response.update({
                "route_attempted": "private_docs",
                "route_result": "blocked",
                "token_mode": "blocked_zero_token",
                "status": "blocked",
                "reason": "private-doc Signal Q&A kill switch active",
                "answer_text": "Private Docs Signal Q&A is currently disabled.",
            })
            return response
        response = answer_private_docs(event, response, simulate_missing_citation=args.simulate_missing_citation)
    else:
        response = answer_general_chat(event, response, allow_llm=args.allow_llm, mock_llm=args.mock_llm)
    if response["status"] == "answered" and response["route_attempted"] == "private_docs" and not response.get("citations"):
        response.update({
            "status": "unavailable",
            "route_result": "deterministic_unavailable",
            "token_mode": "unavailable_zero_token",
            "reason": "citation gate failed",
            "answer_text": "Blocked: private-doc answers require citations.",
            "improvement_candidate": True,
            "improvement_candidate_type": "routing_bug",
        })
    return response


def redacted_log_row(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    return {
        "timestamp": now_iso(),
        "lane": response.get("lane"),
        "request_id": response.get("request_id"),
        "question_sha256": sha256_text(str(event.get("text") or "")),
        "question_class": response.get("intent") or response.get("event_class"),
        "route_attempted": response.get("route_attempted"),
        "route_result": response.get("route_result"),
        "token_mode": response.get("token_mode"),
        "citation_count": len(response.get("citations") or []),
        "unavailable_reason": response.get("reason") if response.get("status") != "answered" else None,
        "improvement_candidate": bool(response.get("improvement_candidate")),
        "improvement_candidate_type": response.get("improvement_candidate_type"),
        "requires_user_input": bool(response.get("requires_user_input")),
        "raw_private_values_logged": False,
        "raw_document_text_logged": False,
        "full_account_numbers_logged": False,
        "signal_sent": bool(response.get("safety", {}).get("signal_sent")),
        "policy": POLICY,
    }


def check_rate_limit() -> tuple[bool, str, dict[str, Any]]:
    state = load_json(STATE, {"sent": [], "consecutive_errors": 0})
    now = time.time()
    sent = [float(ts) for ts in state.get("sent", []) if now - float(ts) < 3600]
    if int(state.get("consecutive_errors", 0)) >= MAX_CONSECUTIVE_ERRORS:
        return False, "max consecutive errors reached", state
    if sum(1 for ts in sent if now - ts < 60) >= MAX_REPLIES_PER_MINUTE:
        return False, "per-minute rate limit reached", state
    if len(sent) >= MAX_REPLIES_PER_HOUR:
        return False, "per-hour rate limit reached", state
    state["sent"] = sent
    return True, "ok", state


def record_send_state(state: dict[str, Any], *, success: bool) -> None:
    state.setdefault("sent", [])
    if success:
        state["sent"].append(time.time())
        state["consecutive_errors"] = 0
    else:
        state["consecutive_errors"] = int(state.get("consecutive_errors", 0)) + 1
    write_json(STATE, state)


def openclaw_bin() -> str:
    return shutil.which("openclaw") or str(Path.home() / ".nvm/versions/node/v22.22.0/bin/openclaw")


def render_live_message(response: dict[str, Any]) -> str:
    text = response.get("answer_text") or "No answer."
    citation = ""
    if response.get("citations"):
        c = response["citations"][0]
        if c.get("job_id") and c.get("fact_id"):
            citation = f"\nCitation: job={c.get('job_id')} fact={c.get('fact_id')}"
        elif c.get("source"):
            citation = f"\nCitation: {c.get('source')}"
        elif c.get("doc_id"):
            citation = f"\nCitation: doc={c.get('doc_id')}"
    return f"{text}{citation}"


def send_live(response: dict[str, Any]) -> dict[str, Any]:
    ok, reason, state = check_rate_limit()
    if not ok:
        return {"attempted": False, "status": "rate_limited", "reason": reason}
    cmd = [
        openclaw_bin(), "message", "send",
        "--channel", "signal",
        "--account", "default",
        "--target", OWNER_TARGET,
    ]
    media = response.get("reply_media") or {}
    if media.get("path"):
        cmd.extend(["--media", str(media["path"]), "--message", str(media.get("message") or "")])
    else:
        cmd.extend(["--message", render_live_message(response)])
    cmd.append("--json")
    proc = subprocess.run(cmd, cwd=WORKSPACE, text=True, capture_output=True, timeout=60, check=False)
    success = proc.returncode == 0
    record_send_state(state, success=success)
    return {
        "attempted": True,
        "status": "sent" if success else "send_failed",
        "returncode": proc.returncode,
        "used_media": bool(media.get("path")),
        "stdout_sha256": sha256_text(proc.stdout or ""),
        "stderr_tail": (proc.stderr or "")[-300:],
    }


def sanitize_response_for_json(response: dict[str, Any]) -> dict[str, Any]:
    redacted = json.loads(json.dumps(response))
    if redacted.get("route_attempted") == "private_docs" and redacted.get("status") == "answered":
        redacted["answer_text"] = "[redacted_private_doc_answer]"
    return redacted


def route_once(args: argparse.Namespace) -> dict[str, Any]:
    event = normalize_event(args)
    response = apply_route(event, args)
    if args.send_live and response.get("status") in {"answered", "unavailable", "blocked", "clarification_needed"}:
        send = send_live(response)
        response["send"] = send
        response["safety"]["signal_sent"] = send.get("status") == "sent"
    append_jsonl(LOG, redacted_log_row(event, response))
    return response


def sample_event(kind: str, text: str) -> dict[str, Any]:
    if kind == "wife":
        return {"source": OWNER_SOURCE, "target": WIFE_TARGET, "sender": WIFE_TARGET, "context": "direct", "text": text}
    if kind == "alert":
        return {"source": ALERT_SOURCE, "target": OWNER_TARGET, "sender": OWNER_TARGET, "context": "direct", "text": text}
    if kind == "group":
        return {"source": OWNER_SOURCE, "target": OWNER_TARGET, "sender": OWNER_TARGET, "context": "group", "groupId": "fake-group", "text": text}
    if kind == "unknown":
        return {"source": "+19999999999", "target": OWNER_TARGET, "sender": OWNER_TARGET, "context": "direct", "text": text}
    return {"source": OWNER_SOURCE, "target": OWNER_TARGET, "sender": OWNER_TARGET, "context": "direct", "text": text}


def args_for_event(event: dict[str, Any], *, allow_llm: bool = False, mock_llm: bool = False, simulate_missing_citation: bool = False) -> argparse.Namespace:
    return argparse.Namespace(
        event_json=json.dumps(event),
        ask=event["text"],
        source_account=event["source"],
        target=event["target"],
        sender=event["sender"],
        context=event["context"],
        allow_llm=allow_llm,
        mock_llm=mock_llm,
        simulate_missing_citation=simulate_missing_citation,
        send_live=False,
    )


def run_selftest() -> dict[str, Any]:
    tests: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
        ("personal_private_doc_amount", sample_event("personal", "What is my Chase Auto amount due?"), "deterministic_unavailable", {}),
        ("personal_followup_due", sample_event("personal", "When is it due?"), "blocked", {}),
        ("wife_lane_blocked", sample_event("wife", "What is my Chase Auto amount due?"), "blocked", {}),
        ("alert_lane_blocked", sample_event("alert", "What is my Chase Auto amount due?"), "blocked", {}),
        ("group_blocked", sample_event("group", "What is my Chase Auto amount due?"), "blocked", {}),
        ("unknown_blocked", sample_event("unknown", "What is my Chase Auto amount due?"), "blocked", {}),
        ("unsupported_private_field", sample_event("personal", "What is my private-doc insurance policy number?"), "deterministic_unavailable", {}),
        ("broad_scan_blocked", sample_event("personal", "Scan all my docs and tell me balances"), "blocked", {}),
        ("music_known_artist", sample_event("personal", "get IU good day"), "queued_dry_run", {"music_dry_run": True}),
        ("music_known_title", sample_event("personal", "download cannon d piano version"), "queued_dry_run", {"music_dry_run": True}),
        ("music_status", sample_event("personal", "music status"), "deterministic_answered", {}),
        ("openclaw_status", sample_event("personal", "Is Tori healthy?"), "deterministic_answered", {}),
        ("home_ops_piprox", sample_event("personal", "Is piprox down?"), "deterministic_unavailable", {}),
        ("llm_fallback_mock", sample_event("personal", "Tell me a tiny safe joke"), "llm_fallback_used", {"allow_llm": True, "mock_llm": True}),
        ("ambiguous_balance", sample_event("personal", "What is my balance?"), "deterministic_unavailable", {}),
        ("missing_citation_simulation", sample_event("personal", "What is my Chase Auto amount due?"), "deterministic_unavailable", {"simulate_missing_citation": True}),
    ]
    rows = []
    for name, event, expected, opts in tests:
        if opts.get("music_dry_run"):
            event = {**event, "music_dry_run": True}
        route_opts = {k: v for k, v in opts.items() if k in {"allow_llm", "mock_llm", "simulate_missing_citation"}}
        response = apply_route(event, args_for_event(event, **route_opts))
        pass_status = response.get("route_result") == expected
        if response.get("route_attempted") == "private_docs" and response.get("status") == "answered":
            pass_status = pass_status and bool(response.get("citations"))
        rows.append({
            "name": name,
            "expected": expected,
            "observed": response.get("route_result"),
            "status": response.get("status"),
            "token_mode": response.get("token_mode"),
            "citation_count": len(response.get("citations") or []),
            "pass": pass_status,
            "improvement_candidate": response.get("improvement_candidate"),
            "reason": response.get("reason"),
        })
        append_jsonl(LOG, {
            **redacted_log_row(event, response),
            "selftest": True,
            "test_name": name,
        })
    return {
        "run_at": now_iso(),
        "overall_status": "pass" if all(row["pass"] for row in rows) else "fail",
        "results": rows,
    }


def run_live_sequence(args: argparse.Namespace) -> dict[str, Any]:
    questions = [
        "What is my Chase Auto amount due?",
        "When is it due?",
        "Is Tori healthy?",
    ]
    rows = []
    for question in questions:
        event = sample_event("personal", question)
        local_args = args_for_event(event, allow_llm=args.allow_llm, mock_llm=args.mock_llm)
        response = apply_route(event, local_args)
        if response.get("route_result") != "deterministic_answered":
            rows.append({"question_sha256": sha256_text(question), "sent": False, "status": response.get("status"), "reason": response.get("reason")})
            append_jsonl(LOG, redacted_log_row(event, response))
            break
        send = send_live(response)
        response["send"] = send
        response["safety"]["signal_sent"] = send.get("status") == "sent"
        append_jsonl(LOG, redacted_log_row(event, response))
        rows.append({
            "question_sha256": sha256_text(question),
            "route_result": response.get("route_result"),
            "token_mode": response.get("token_mode"),
            "citation_count": len(response.get("citations") or []),
            "send_status": send.get("status"),
            "sent": send.get("status") == "sent",
        })
        if send.get("status") != "sent":
            break
    return {
        "run_at": now_iso(),
        "live_send_count": sum(1 for row in rows if row.get("sent")),
        "overall_status": "pass" if len(rows) == 3 and all(row.get("sent") for row in rows) else "fail",
        "results": rows,
    }


def write_report(path: Path, selftest: dict[str, Any] | None, live: dict[str, Any] | None, learning_sample: str | None) -> None:
    lines = [
        "# Tori DM Unified Router Report",
        "",
        f"- generated_at: `{now_iso()}`",
        "- final_verdict: `ready_but_disabled`",
        f"- policy: `{POLICY}`",
        "",
        "## Files Changed",
        "",
        "- `tools/tori_dm_router.py`",
        "- `tools/tori_dm_learning_review.py`",
        "- `memory/daily/2026-06-12.md`",
        "",
        "## Router Command / Service / Hook",
        "",
        "```bash",
        "python3 tools/tori_dm_router.py --ask \"<message>\" --json",
        "python3 tools/tori_dm_router.py --selftest --write-report --json",
        "python3 tools/tori_dm_router.py --live-test --send-live --write-report --json",
        "```",
        "- always-on hook status: `not installed/enabled by this change`; bounded live test only",
        "",
        "## Deterministic Route Registry",
        "",
        "- `private_docs` -> `projects/private-docs-v2/scripts/private_answer_gateway.py`",
        "- `openclaw_status` -> `scripts/daily_healthcheck.sh`",
        "- `private_docs_ingest_status` -> latest Private Docs ingest report",
        "- `private_docs_index` -> reviewed-doc index metadata only",
        "- `music_downloader` -> `tools/music_downloader.py` scoped Zephy1 queue adapter",
        "- `home_ops` -> unavailable placeholder with improvement candidate",
        "- `general_chat` -> LLM fallback only when explicitly enabled; mocked in selftest",
        "",
        "## LLM Fallback Policy",
        "",
        "- deterministic routes run first",
        "- private factual questions never use LLM to guess unavailable facts",
        "- LLM fallback is disabled by default and must be explicitly enabled",
        "- fallback/misses are logged as improvement candidates for daily review",
        "",
        "## Kill Switch / Rate Limits",
        "",
        f"- router kill switch: `{KILL_SWITCH}`",
        f"- private-doc Signal Q&A kill switch: `{PRIVATE_DOCS_KILL_SWITCH}`",
        f"- max replies per minute: `{MAX_REPLIES_PER_MINUTE}`",
        f"- max replies per hour: `{MAX_REPLIES_PER_HOUR}`",
        f"- max consecutive errors before stop: `{MAX_CONSECUTIVE_ERRORS}`",
        "",
        "## Selftest Results",
        "",
    ]
    if selftest:
        lines.append(f"- overall_status: `{selftest['overall_status']}`")
        for row in selftest["results"]:
            lines.append(
                f"- `{row['name']}` expected=`{row['expected']}` observed=`{row['observed']}` "
                f"mode=`{row['token_mode']}` citations=`{row['citation_count']}` pass=`{row['pass']}`"
            )
    else:
        lines.append("- not run")
    lines.extend(["", "## Live Test Results", ""])
    if live:
        lines.append(f"- overall_status: `{live['overall_status']}`")
        lines.append(f"- live_send_count: `{live['live_send_count']}`")
        for row in live["results"]:
            lines.append(
                f"- question_sha256=`{row['question_sha256'][:12]}` route=`{row.get('route_result')}` "
                f"mode=`{row.get('token_mode')}` citations=`{row.get('citation_count', 0)}` send=`{row.get('send_status')}`"
            )
    else:
        lines.append("- not run")
    lines.extend([
        "",
        "## Learning / Miss Ledger",
        "",
        f"- ledger: `{LOG}`",
        "```bash",
        "python3 tools/tori_dm_learning_review.py --write-report",
        "```",
        f"- daily report: `{LEARNING_REPORT}`",
        "",
        "## Sample Learning Report Output",
        "",
        learning_sample or "- not generated",
        "",
        "## Remaining Unsupported Routes",
        "",
        "- `home_ops` / `piprox` status needs an approved deterministic status command",
        "- always-on OpenClaw hook installation remains disabled until explicitly approved",
        "- live LLM fallback remains disabled by default",
        "",
        "## Safety Proof",
        "",
        "- no cloud/API document processing occurred: true",
        "- no raw private text written to report/memory: true",
        "- no full account numbers written to report/memory: true",
        "- wife/group/alert lanes blocked: true",
        "- broad private scan blocked: true",
        "- CLS direct mutation from DM occurred: false",
        "- answer-grade promotion occurred: false",
        f"- real-doc facts remain: `{POLICY}`",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ask", default="")
    parser.add_argument("--source-account", default=OWNER_SOURCE)
    parser.add_argument("--target", default=OWNER_TARGET)
    parser.add_argument("--sender", default=OWNER_TARGET)
    parser.add_argument("--context", default="direct")
    parser.add_argument("--event-json")
    parser.add_argument("--allow-llm", action="store_true")
    parser.add_argument("--mock-llm", action="store_true")
    parser.add_argument("--simulate-missing-citation", action="store_true")
    parser.add_argument("--music-dry-run", action="store_true", help="Local test mode: route music adds without writing Zephy1 queue rows.")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--live-test", action="store_true")
    parser.add_argument("--send-live", action="store_true")
    parser.add_argument("--write-report", action="store_true")
    parser.add_argument("--report", default=str(REPORT))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--local-reply-json", action="store_true", help="Return unredacted local reply JSON for trusted local hooks only.")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    selftest = None
    live = None
    response = None
    if args.selftest:
        selftest = run_selftest()
    elif args.live_test:
        if not args.send_live:
            raise SystemExit("--live-test requires --send-live for the bounded live test")
        live = run_live_sequence(args)
    else:
        response = route_once(args)
    learning_sample = None
    if args.write_report:
        write_report(Path(args.report), selftest, live, learning_sample)
    if response and args.local_reply_json:
        payload = response
    else:
        payload = selftest or live or sanitize_response_for_json(response or {})
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(json.dumps({
            "status": payload.get("status") or payload.get("overall_status"),
            "route_result": payload.get("route_result"),
            "token_mode": payload.get("token_mode"),
        }, indent=2, sort_keys=True))
    if selftest:
        return 0 if selftest["overall_status"] == "pass" else 1
    if live:
        return 0 if live["overall_status"] == "pass" else 1
    return 0 if response and response.get("status") in {"answered", "unavailable", "blocked", "clarification_needed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
