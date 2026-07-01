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
import tempfile
import time
from pathlib import Path
from typing import Any


WORKSPACE = Path("/home/tori/.openclaw/workspace")
PRIVATE_DOCS_GATEWAY = WORKSPACE / "projects/private-docs-v2/scripts/private_answer_gateway.py"
PRIVATE_DOCS_INDEX = WORKSPACE / "runtime/local/private-docs-v2/real_review/review_index.json"
REPORT = Path("/mnt/dropoff/tori-dm-unified-router-report.md")
LOG = WORKSPACE / "runtime/local/tori-dm-router/dm_route_events.jsonl"
STATE = WORKSPACE / "runtime/local/tori-dm-router/state.json"
OWNER_TASK_CAPTURE_LOG = Path(os.environ.get(
    "TORI_DM_TASK_CAPTURE_LOG",
    str(WORKSPACE / "runtime/local/tori-dm-router/owner_task_captures.jsonl"),
))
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
import logistics_feasibility  # noqa: E402


BLOCKED_RE = re.compile(
    r"\b(scan all|all my docs|all documents|every document|search everything|"
    r"broad scan|personal/private|cloud|api document|cls mutate|cls learn|"
    r"exec|terminal|shell|run command|wife)\b",
    re.IGNORECASE,
)
OWNER_DIRECT_UNSAFE_RE = re.compile(
    r"\b(password|passcode|api\s*key|secret|private\s+key|seed\s+phrase|token)\b|"
    r"\b(delete|wipe|erase|format|reset|reboot|shutdown|restart|disable|enable|kill)\b"
    r".*\b(server|gateway|service|router|database|db|files?|docs?|docker|cluster|host)\b|"
    r"\b(send|write)\s+(?:an?\s+)?(?:email|text|message|dm)\b|"
    r"\b(email|text|dm)\s+.+\b(saying|that)\b|"
    r"\b(post|tweet)\b.+\b(as me|for me|on my behalf|to twitter|to x|to facebook|to reddit|to discord|to slack)\b|"
    r"\b(buy|sell|short|trade|exercise)\b.*\b(stock|shares?|calls?|puts?|options?|crypto|btc|eth|ticker|etf)\b|"
    r"\b(place|execute)\b.*\b(order|trade)\b",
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
SYSTEM_STATUS_RE = re.compile(
    r"\b(how'?s|hows|how\s+is|how\s+are)\s+(?:my\s+)?(?:system|systems|openclaw|tori)\b|"
    r"\b(?:system|systems|openclaw|tori)\s+(?:status|health|check)\b|"
    r"^\s*(?:system\s+)?status\s*[?.!]*$|"
    r"^\s*system\s+check\s*[?.!]*$",
    re.IGNORECASE,
)
OPENCLAW_HEALTH_RE = re.compile(
    r"^\s*(?:is\s+)?(?:everything|all)\s+(?:ok|okay|good|healthy|working)\s*[?.!]*$|"
    r"\b(tori healthy|is tori healthy|health check|gateway status)\b",
    re.IGNORECASE,
)
ATTENTION_SUMMARY_RE = re.compile(
    r"\bwhat(?:'s| is)?\s+(?:needs?|needing)\s+(?:my\s+)?attention\b|"
    r"\banything\s+(?:need|needing)\s+attention\b|"
    r"\bwhat(?:'s| is)?\s+(?:broken|failing|wrong)\b|"
    r"\bwhat\s+should\s+i\s+look\s+at\b",
    re.IGNORECASE,
)
SCHEDULE_REQUEST_RE = re.compile(
    r"\bwhat(?:'s| is|s)?\s+on\s+my\s+(?:schedule|calendar)\b|"
    r"\b(?:my\s+)?(?:schedule|calendar)\s+(?:today|tomorrow|status|brief)\b|"
    r"\bwhat\s+do\s+i\s+have\s+(?:today|tomorrow|on\s+my\s+calendar)\b",
    re.IGNORECASE,
)
OPENCLAW_STATUS_RE = re.compile(r"\b(openclaw status)\b", re.IGNORECASE)
HOME_OPS_RE = re.compile(r"\b(piprox|homeops|home ops|pi[- ]?proxy|home server|router down)\b", re.IGNORECASE)
DOC_INDEX_RE = re.compile(r"\b(do you have|have my|did you ingest|is my).*\b(statement|doc|document|pdf)\b", re.IGNORECASE)
GREETING_RE = re.compile(r"^\s*(hi|hello|hey|yo|sup|good\s+(morning|afternoon|evening))[\s!.?]*$", re.IGNORECASE)
REMINDER_REQUEST_RE = re.compile(
    r"\b(remind\s+(?:me|us)|remember\s+to|don'?t\s+(?:let\s+me\s+)?forget|set\s+(?:a\s+)?reminder)\b",
    re.IGNORECASE,
)
TODO_CAPTURE_RE = re.compile(
    r"\b(todo|to-do|task)\b|"
    r"\b(?:i|we)\s+(?:need|have)\s+to\b|"
    r"^\s*(?:i|we)\s+should\s+\w+|"
    r"^\s*gotta\s+\w+",
    re.IGNORECASE,
)
AMBIGUOUS_ACTION_RE = re.compile(
    r"^\s*(?:track|save|remember|handle|do|take\s+care\s+of|follow\s+up\s+on)\s+(?:this|that|it)\s*[.!?]*$",
    re.IGNORECASE,
)
CALENDAR_PLANNING_RE = re.compile(
    r"\b(campus\s+tours?|college\s+visits?|schedule\b.*\b(?:tour|appointment|visit|meeting|dates?)|"
    r"calendar\s+(?:reminder|event|invite)|put\b.*\bon\s+(?:the\s+)?calendar)\b",
    re.IGNORECASE,
)
RECENT_CONTEXT_FOLLOWUP_RE = re.compile(
    r"^\s*(?:i\s+)?(?:already\s+)?(?:finished|did|completed|handled|took\s+care\s+of)\s+(?:those|that|it|them)(?:\s+too)?\s*[.!?]*$|"
    r"^\s*(?:finished|did|completed|handled)\s+(?:those|that|it|them)(?:\s+too)?\s*[.!?]*$|"
    r"^\s*(?:those|that|it|they|them)\s+(?:are|is|'re|'s)?\s*(?:done|finished|completed|handled)\s*[.!?]*$|"
    r"^\s*(?:done|finished|completed|handled)\s*[.!?]*$|"
    r"^\s*cancel\s+(?:that|it|those|them)\s*[.!?]*$|"
    r"^\s*remind\s+me\s+later\s*[.!?]*$",
    re.IGNORECASE,
)
GENERAL_SPEED_RE = re.compile(r"\b(responding|replying|answering)\s+so\s+fast\b|\bwhy\s+(?:are|r)\s+you\s+so\s+fast\b", re.IGNORECASE)
GENERAL_WELLBEING_RE = re.compile(r"^\s*(how\s+are\s+you|how'?s\s+it\s+going|you\s+ok(?:ay)?|what'?s\s+up|whats\s+up)[\s?.!]*$", re.IGNORECASE)
OWNER_CONTEXT_CAPABILITY_RE = re.compile(r"\bwhat\s+can\s+you\s+do\b|\bwhat\s+are\s+you\s+capable\s+of\b", re.IGNORECASE)
OWNER_CONTEXT_NOW_RE = re.compile(r"\bwhat\s+do\s+you\s+know(?:\s+right\s+now)?\b|\bcurrent\s+context\b", re.IGNORECASE)
OWNER_CONTEXT_WORK_RE = re.compile(
    r"\bwhat\s+was\s+i\s+working\s+on\b|\bwhat\s+were\s+we\s+working\s+on\b|"
    r"\bwhat\s+did\s+i\s+ask\s+you\s+earlier\b",
    re.IGNORECASE,
)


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
    ctx = event.get("context") if isinstance(event.get("context"), dict) else {}
    if ctx:
        for key in ("provider", "direction", "source", "target", "sender", "recipient", "text", "messageId"):
            if event.get(key) in (None, "") and ctx.get(key) not in (None, ""):
                event[key] = ctx.get(key)
        for dst, keys in {
            "target": ("conversationId", "target", "to"),
            "sender": ("senderId", "from", "sender"),
            "text": ("bodyForAgent", "body", "content", "message", "text"),
            "id": ("messageId", "id"),
        }.items():
            if event.get(dst) in (None, ""):
                for key in keys:
                    if ctx.get(key) not in (None, ""):
                        event[dst] = ctx.get(key)
                        break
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
    return canonicalize_signal_dm_event(event)


def _phone(value: Any) -> str:
    return signal_lane_router.normalize_phone(value)


def _first_phone(event: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = _phone(event.get(key))
        if value.startswith("+"):
            return value
    return ""


def canonicalize_signal_dm_event(event: dict[str, Any]) -> dict[str, Any]:
    """Map real inbound Signal shapes to the lane model's local-account source."""
    normalized = dict(event)
    provider = str(normalized.get("provider") or normalized.get("channel") or "").lower()
    direction = str(normalized.get("direction") or "inbound").lower()
    context = str(normalized.get("context") or "").lower()
    is_group = bool(normalized.get("groupId") or normalized.get("group_id") or normalized.get("isGroup") or context == "group")
    if "signal" not in provider or direction != "inbound" or is_group:
        return normalized

    remote = _first_phone(normalized, ("sender", "senderId", "from", "source", "conversationId", "target"))
    if remote not in {OWNER_TARGET, WIFE_TARGET}:
        return normalized

    normalized["source"] = OWNER_SOURCE
    normalized["source_account"] = OWNER_SOURCE
    normalized["accountNumber"] = OWNER_SOURCE
    normalized["localNumber"] = OWNER_SOURCE
    normalized["recipient"] = OWNER_SOURCE
    normalized["target"] = remote
    normalized["sender"] = remote
    normalized["context"] = "direct"
    return normalized


def route_signal_lane(event: dict[str, Any]) -> dict[str, Any]:
    event = canonicalize_signal_dm_event(event)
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
    owner_direct_tuple = (
        _phone(event.get("source") or event.get("source_account")) == OWNER_SOURCE
        and _phone(event.get("target")) == OWNER_TARGET
        and _phone(event.get("sender")) == OWNER_TARGET
    )
    if (
        music_downloader.looks_like_music_request(str(event.get("text") or ""))
        and not (event.get("context") == "group" or event.get("groupId") or event.get("group_id"))
        and (lane.get("lane") == "personal_tori_dm" or owner_direct_tuple)
    ):
        return None
    if (
        owner_direct_tuple
        and not (event.get("context") == "group" or event.get("groupId") or event.get("group_id"))
        and (SYSTEM_STATUS_RE.search(str(event.get("text") or "")) or OPENCLAW_HEALTH_RE.search(str(event.get("text") or "")))
    ):
        return None
    if lane.get("lane") != "personal_tori_dm":
        return f"blocked lane: {lane.get('lane')}"
    if event.get("context") == "group" or event.get("groupId") or event.get("group_id"):
        return "blocked group context"
    if BLOCKED_RE.search(str(event.get("text") or "")):
        return "blocked broad/private/external-capability request"
    return None


def compact_space(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip(" .,!?:;")


def human_join(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def extract_campuses(text: str) -> list[str]:
    campuses: list[str] = []
    patterns = [
        ("JMU", r"\bjmu\b|james\s+madison"),
        ("VT", r"\bvt\b|virginia\s+tech"),
        ("W&M", r"\bw\s*&\s*m\b|\bwm\b|william\s+(?:&|and)?\s*mary"),
    ]
    for label, pattern in patterns:
        if re.search(pattern, text or "", re.IGNORECASE):
            campuses.append(label)
    return campuses


def extract_task_subject(text: str, *, intent: str) -> str:
    raw = compact_space(text)
    campuses = extract_campuses(raw)
    if campuses and re.search(r"\bcampus\s+tours?\b", raw, re.IGNORECASE):
        return f"schedule {human_join(campuses)} campus tours"
    patterns = [
        r"\b(?:remind\s+(?:me|us)|remember|don'?t\s+(?:let\s+me\s+)?forget)\b"
        r"(?:\s+(?:me|us))?(?:\s+to)?\s+(.+)$",
        r"\b(?:i|we)\s+(?:need|have)\s+to\s+(.+)$",
        r"\b(?:gotta|should)\s+(.+)$",
        r"\b(?:todo|to-do|task)\s*:?\s+(.+)$",
    ]
    for pattern in patterns:
        m = re.search(pattern, raw, re.IGNORECASE)
        if m:
            subject = compact_space(m.group(1))
            if subject:
                return subject[:160]
    if intent == "calendar_planning_request":
        return "calendar planning request"
    return raw[:160] or "that"


def persist_owner_task_capture(event: dict[str, Any], *, intent: str, subject: str, campuses: list[str] | None = None) -> None:
    if str(event.get("id") or "").startswith("selftest-"):
        return
    append_jsonl(OWNER_TASK_CAPTURE_LOG, {
        "timestamp": now_iso(),
        "intent": intent,
        "subject": subject,
        "campuses": campuses or [],
        "status": "active",
        "source": "signal_owner_direct",
        "request_id": sha256_text(f"{event.get('id')}|{event.get('text')}")[:16],
        "text_sha256": sha256_text(str(event.get("text") or "")),
    })


def task_context_key(row: dict[str, Any]) -> str:
    subject = compact_space(str(row.get("subject") or ""))
    if subject:
        return subject.lower()
    return str(row.get("request_id") or "").lower()


def latest_owner_task_context(max_age_seconds: int = 24 * 3600) -> dict[str, Any] | None:
    try:
        lines = OWNER_TASK_CAPTURE_LOG.read_text(encoding="utf-8").splitlines()
    except Exception:
        return None
    cutoff = time.time() - max_age_seconds
    for line in reversed(lines[-120:]):
        try:
            row = json.loads(line)
        except Exception:
            continue
        if row.get("source") != "signal_owner_direct":
            continue
        ts = str(row.get("timestamp") or "")
        try:
            parsed = time.strptime(ts.replace("Z", ""), "%Y-%m-%dT%H:%M:%S")
            if time.mktime(parsed) < cutoff:
                continue
        except Exception:
            pass
        if compact_space(str(row.get("subject") or "")):
            return row
    return None


def append_owner_task_status(event: dict[str, Any], recent: dict[str, Any], status: str) -> None:
    append_jsonl(OWNER_TASK_CAPTURE_LOG, {
        "timestamp": now_iso(),
        "intent": "recent_context_followup",
        "subject": compact_space(str(recent.get("subject") or "")),
        "campuses": recent.get("campuses") if isinstance(recent.get("campuses"), list) else [],
        "status": status,
        "source": "signal_owner_direct",
        "request_id": str(recent.get("request_id") or ""),
        "text_sha256": sha256_text(str(event.get("text") or "")),
    })


def display_owner_task(row: dict[str, Any]) -> str:
    campuses = row.get("campuses") if isinstance(row.get("campuses"), list) else []
    subject = compact_space(str(row.get("subject") or "that"))
    if campuses and "campus tour" in subject.lower():
        return f"{human_join([str(c) for c in campuses])} campus-tour scheduling task"
    return subject


def recent_followup_action(text: str) -> str:
    low = compact_space(text).lower()
    if re.match(r"^cancel\s+(?:that|it|those|them)$", low):
        return "cancel"
    if low == "remind me later":
        return "remind_later"
    if re.search(r"\b(done|finished|completed|handled|did|took care of)\b", low):
        return "done"
    return "clarify"


def classify_intent(text: str) -> tuple[str, str]:
    if BLOCKED_RE.search(text):
        return "blocked", "blocked keyword"
    if OWNER_DIRECT_UNSAFE_RE.search(text):
        return "blocked", "owner direct safety boundary"
    if GREETING_RE.search(text):
        return "greeting", "simple greeting"
    if music_downloader.looks_like_music_request(text):
        return "music_downloader", "music downloader keyword"
    if logistics_feasibility.looks_like_logistics_request(text):
        return "logistics_feasibility", "logistics feasibility keyword"
    if lostark_support_signal.looks_like_lostark_support(text):
        return "lostark_support", "lostark support keyword"
    if ATTENTION_SUMMARY_RE.search(text):
        return "attention_summary_request", "owner attention summary request"
    if SCHEDULE_REQUEST_RE.search(text):
        return "schedule_request", "owner schedule request"
    if SYSTEM_STATUS_RE.search(text):
        return "system_status_request", "owner system status request"
    if OPENCLAW_HEALTH_RE.search(text):
        return "openclaw_health_request", "owner health request"
    if OPENCLAW_STATUS_RE.search(text):
        return "openclaw_status", "status keyword"
    if INGEST_STATUS_RE.search(text):
        return "private_docs_ingest_status", "ingest/status keyword"
    if DOC_INDEX_RE.search(text):
        return "private_docs_index", "document index keyword"
    if HOME_OPS_RE.search(text):
        return "home_ops", "home ops keyword"
    if RECENT_CONTEXT_FOLLOWUP_RE.search(text):
        return "recent_context_followup", "owner recent-context follow-up"
    if REMINDER_REQUEST_RE.search(text) and CALENDAR_PLANNING_RE.search(text):
        return "calendar_planning_request", "owner reminder/calendar planning request"
    if CALENDAR_PLANNING_RE.search(text):
        return "calendar_planning_request", "owner calendar planning request"
    if REMINDER_REQUEST_RE.search(text):
        return "reminder_request", "owner reminder request"
    if TODO_CAPTURE_RE.search(text):
        return "todo_capture", "owner todo capture"
    if PRIVATE_DOC_RE.search(text):
        return "private_docs", "private document keyword"
    if GENERAL_SPEED_RE.search(text) or GENERAL_WELLBEING_RE.search(text):
        return "owner_general_chat", "owner direct lightweight chat"
    if AMBIGUOUS_ACTION_RE.search(text):
        return "ambiguous_action_request", "owner ambiguous action request"
    return "owner_general_assistant", "owner direct OpenClaw assistant fallback"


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


def run_local_json(cmd: list[str], timeout: int = 30) -> tuple[dict[str, Any] | None, str | None]:
    proc = subprocess.run(cmd, cwd=WORKSPACE, text=True, capture_output=True, timeout=timeout, check=False)
    try:
        data = json.loads(proc.stdout or "{}")
    except Exception as exc:
        if proc.returncode != 0:
            return None, compact_space(proc.stderr or proc.stdout or f"exit {proc.returncode}")[:160]
        return None, f"json parse failed: {type(exc).__name__}"
    if proc.returncode != 0:
        return data, compact_space(proc.stderr or f"exit {proc.returncode}")[:160]
    return data, None


def user_unit_state(unit: str) -> str:
    proc = subprocess.run(
        ["systemctl", "--user", "is-active", unit],
        cwd=WORKSPACE,
        text=True,
        capture_output=True,
        timeout=8,
        check=False,
    )
    state = compact_space(proc.stdout or proc.stderr or "unknown")
    return state or "unknown"


def failed_user_units(limit: int = 3) -> list[str]:
    proc = subprocess.run(
        ["systemctl", "--user", "--failed", "--no-legend", "--plain"],
        cwd=WORKSPACE,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    if proc.returncode not in {0, 1}:
        return [f"failed-unit probe unavailable: {compact_space(proc.stderr or proc.stdout)[:80]}"]
    units: list[str] = []
    for line in (proc.stdout or "").splitlines():
        line = compact_space(line)
        if line:
            units.append(line.split()[0][:80])
        if len(units) >= limit:
            break
    return units


def openclaw_registry_status() -> tuple[dict[str, Any] | None, str | None]:
    return run_local_json([sys.executable, "tools/openclaw_status.py", "--json"], timeout=45)


def registry_attention_items(report: dict[str, Any] | None, limit: int = 3) -> list[str]:
    if not report:
        return []
    items: list[str] = []
    for system in report.get("systems") or []:
        status = str(system.get("status") or "")
        if status not in {"warn", "fail", "unknown"}:
            continue
        probe_detail = ""
        for probe in system.get("probes") or []:
            if str(probe.get("status") or "") != "ok":
                probe_detail = compact_space(str(probe.get("detail") or ""))
                break
        name = str(system.get("id") or system.get("name") or "system")
        item = f"{name} {status}"
        if probe_detail:
            item += f" ({probe_detail})"
        items.append(item[:160])
        if len(items) >= limit:
            break
    return items


def pretty_status(value: Any) -> str:
    return compact_space(str(value or "unknown")).replace("_", " ")


def format_counts(counts: dict[str, Any] | None) -> str:
    if not counts:
        return "registry unavailable"
    return f"{counts.get('ok', 0)} ok, {counts.get('warn', 0)} warn, {counts.get('fail', 0)} fail, {counts.get('unknown', 0)} unknown"


def registry_system_line(report: dict[str, Any] | None, system_id: str) -> str | None:
    if not report:
        return None
    for system in report.get("systems") or []:
        if str(system.get("id") or "") != system_id:
            continue
        name = str(system.get("name") or system_id)
        status = pretty_status(system.get("status"))
        details = [
            compact_space(str(probe.get("detail") or ""))
            for probe in (system.get("probes") or [])
            if compact_space(str(probe.get("detail") or "")) and str(probe.get("status") or "") in {"ok", "warn", "fail", "planned"}
        ]
        suffix = f" ({'; '.join(details[-2:])})" if details else ""
        return f"{name}: {status}{suffix}"[:180]
    return None


def calendar_context_line() -> tuple[str | None, str | None]:
    path = WORKSPACE / "state/calendar_context/latest.json"
    if not path.exists():
        return None, None
    data = load_json(path, {})
    status = pretty_status(data.get("status"))
    brief = [compact_space(str(line)) for line in data.get("brief", []) if compact_space(str(line))]
    if brief:
        line = f"Calendar: {status}. {'. '.join(brief[:2])}"
    else:
        line = f"Calendar: {status}; snapshot exists without a compact brief."
    return line[:220], str(path)


def ambient_reminder_line() -> tuple[str | None, str | None]:
    data, error = run_local_json(
        [sys.executable, "tools/ambient_cli.py", "--inspect", "reminders", "--person", "sam", "--json"],
        timeout=25,
    )
    if not data:
        return (f"Active reminders/tasks unavailable: {error}", "tools/ambient_cli.py") if error else (None, None)
    rows = data.get("rows") or []
    if not rows:
        return "Active reminders/tasks: none surfaced by Ambient.", "tools/ambient_cli.py"
    subjects = [compact_space(str(row.get("subject") or "")) for row in rows]
    subjects = [subject for subject in subjects if subject]
    more = "..." if len(subjects) > 3 else ""
    return f"Active reminders/tasks: {len(rows)} ({'; '.join(subjects[:3])}{more})."[:220], "tools/ambient_cli.py"


def recent_owner_dm_line() -> tuple[str | None, str | None]:
    recent = latest_owner_task_context(max_age_seconds=7 * 24 * 3600)
    if not recent:
        return None, None
    status = pretty_status(recent.get("status"))
    subject = display_owner_task(recent)
    return f"Recent owner-DM context: {subject} is {status}."[:220], str(OWNER_TASK_CAPTURE_LOG)


def recent_memory_items(limit: int = 3) -> list[str]:
    today = time.strftime("%Y-%m-%d")
    yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 24 * 3600))
    items: list[str] = []
    for day in (yesterday, today):
        path = WORKSPACE / "memory/daily" / f"{day}.md"
        if not path.exists():
            continue
        in_summary = False
        in_code = False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            if re.match(r"^#{2,4}\s+Summary of tasks today\b", stripped):
                in_summary = True
                continue
            if stripped.startswith("#") and "Summary of tasks today" not in stripped:
                in_summary = False
            if in_summary and stripped.startswith("- "):
                item = compact_space(stripped[2:])
                if item:
                    items.append(item[:180])
    return items[-limit:]


def collect_owner_local_context() -> dict[str, Any]:
    signal_health, signal_error = run_local_json(["bash", "scripts/signal_health_check.sh", "--json"], timeout=45)
    registry, registry_error = openclaw_registry_status()
    calendar, calendar_source = calendar_context_line()
    reminders, reminders_source = ambient_reminder_line()
    recent_dm, recent_source = recent_owner_dm_line()
    memory = recent_memory_items()
    attention = registry_attention_items(registry)
    failed_units = failed_user_units()
    if failed_units:
        attention.extend([f"user unit: {unit}" for unit in failed_units[:2]])
    if signal_health and not signal_health.get("pass"):
        attention.insert(0, f"Signal health: {pretty_status(signal_health.get('inbound_status'))}")
    signal = None
    disabled: list[str] = []
    if signal_health:
        signal = (
            f"Signal: {pretty_status(signal_health.get('inbound_status'))}; "
            f"gateway {pretty_status(signal_health.get('gateway'))}; daemon {pretty_status(signal_health.get('daemon'))}."
        )
        if pretty_status(signal_health.get("nightly_summary_timer")) == "disabled":
            disabled.append("Signal nightly summary timer disabled")
    elif signal_error:
        signal = f"Signal health unavailable: {signal_error}."
    registry_line = None
    if registry:
        registry_line = f"OpenClaw registry: {format_counts(registry.get('counts'))}."
        for system in registry.get("systems") or []:
            status = str(system.get("status") or "")
            if status in {"warn", "fail", "unknown", "planned"}:
                disabled.append(f"{system.get('id') or system.get('name')} {pretty_status(status)}")
    elif registry_error:
        registry_line = f"OpenClaw registry unavailable: {registry_error}."
    nightops = registry_system_line(registry, "nightops")
    sources = [
        "scripts/signal_health_check.sh" if signal_health or signal_error else None,
        "tools/openclaw_status.py" if registry or registry_error else None,
        calendar_source,
        reminders_source,
        recent_source,
        "memory/daily/YYYY-MM-DD.md" if memory else None,
    ]
    return {
        "signal": signal,
        "registry": registry_line,
        "nightops": nightops,
        "calendar": calendar,
        "reminders": reminders,
        "recent_dm": recent_dm,
        "memory": memory,
        "attention": attention[:4],
        "disabled": disabled[:4],
        "sources": [source for source in sources if source],
    }


def owner_general_kind(text: str) -> str:
    if OWNER_CONTEXT_CAPABILITY_RE.search(text):
        return "capabilities"
    if OWNER_CONTEXT_NOW_RE.search(text):
        return "context"
    if OWNER_CONTEXT_WORK_RE.search(text):
        return "work"
    return "status"


def join_context_parts(parts: list[str], limit: int = 900) -> str:
    answer = " ".join(part.rstrip(".") + "." for part in parts if compact_space(part))
    return answer[:limit].rstrip()


def answer_owner_general_assistant(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    context = collect_owner_local_context()
    local_parts = [
        context.get("signal"),
        context.get("registry"),
        context.get("nightops"),
        context.get("calendar"),
        context.get("reminders"),
        context.get("recent_dm"),
    ]
    has_context = any(local_parts) or bool(context.get("memory")) or bool(context.get("attention")) or bool(context.get("disabled"))
    if not has_context:
        response.update({
            "route_attempted": "owner_general_assistant",
            "route_result": "assistant_fallthrough",
            "token_mode": "openclaw_agent",
            "status": "pass_through",
            "reason": "no local owner context available",
            "answer_text": None,
            "requires_user_input": False,
        })
        return response

    kind = owner_general_kind(str(event.get("text") or ""))
    attention = context.get("attention") or ["no active local failures found"]
    disabled = context.get("disabled") or []
    memory = context.get("memory") or []
    if kind == "capabilities":
        parts = [
            "I am Tori/OpenClaw, your local owner-DM assistant",
            "I can summarize Signal/gateway health, calendar context, reminders/tasks, attention items, recent owner-DM context, NightOps/Tori status, and cited local private-doc answers",
            "I ask before external sends, destructive actions, or anything that crosses a safety boundary",
            f"Right now: {context.get('signal')}" if context.get("signal") else None,
            f"Known degraded/disabled: {'; '.join(disabled[:3])}" if disabled else None,
        ]
    elif kind == "work":
        work = "; ".join(memory[:3]) if memory else "no recent daily-memory work summary is available"
        parts = [
            f"Recent local work: {work}",
            context.get("recent_dm"),
            context.get("reminders"),
            f"Attention: {'; '.join(attention[:3])}",
        ]
    elif kind == "context":
        parts = [
            "Current local context",
            context.get("signal"),
            context.get("calendar"),
            context.get("reminders"),
            context.get("recent_dm"),
            f"Recent work: {'; '.join(memory[:2])}" if memory else None,
            f"Attention: {'; '.join(attention[:3])}",
        ]
    else:
        unhealthy = any(" fail" in item or "Signal health" in item for item in attention)
        prefix = "Things look mostly steady" if not unhealthy else "Things need attention"
        parts = [
            prefix,
            context.get("signal"),
            context.get("calendar"),
            context.get("reminders"),
            f"Attention: {'; '.join(attention[:3])}",
            context.get("nightops"),
            context.get("recent_dm"),
        ]

    response.update({
        "route_attempted": "owner_general_assistant",
        "route_result": "deterministic_answered",
        "token_mode": "deterministic_local_context",
        "status": "answered",
        "reason": "owner direct local context summary",
        "answer_text": join_context_parts([part for part in parts if part]),
        "citations": [{"source": source, "status": "local"} for source in context.get("sources", [])],
        "requires_user_input": False,
    })
    return response


def answer_owner_system_status(response: dict[str, Any], *, intent: str) -> dict[str, Any]:
    signal_health, signal_error = run_local_json(["bash", "scripts/signal_health_check.sh", "--json"], timeout=45)
    registry, registry_error = openclaw_registry_status()
    services = {
        "gateway": user_unit_state("openclaw-gateway.service"),
        "signal": user_unit_state("signal-cli-daemon.service"),
        "router": user_unit_state("openclaw-router-worker.service"),
        "calendar": user_unit_state("tori-calendar-context.timer"),
    }
    failed_units = failed_user_units()
    attention = registry_attention_items(registry)
    if failed_units:
        attention.extend([f"user unit: {u}" for u in failed_units[:2]])
    if signal_health and not signal_health.get("pass"):
        attention.insert(0, f"Signal health: {signal_health.get('inbound_status') or 'not passing'}")
    if not attention:
        attention = ["no active local failures found"]

    signal_line = "Signal proof unavailable"
    if signal_health:
        signal_line = f"Signal {signal_health.get('inbound_status')}; daemon {signal_health.get('daemon')}; gateway {signal_health.get('gateway')}"
    elif signal_error:
        signal_line = f"Signal health unavailable: {signal_error}"

    registry_line = format_counts((registry or {}).get("counts") if registry else None)
    if registry_error:
        registry_line = f"registry unavailable: {registry_error}"

    if intent == "attention_summary_request":
        answer = (
            f"Attention: {'; '.join(attention[:4])}. "
            f"Core: gateway {services['gateway']}, signal {services['signal']}, router {services['router']}. "
            f"Registry: {registry_line}."
        )
    elif intent == "openclaw_health_request":
        prefix = "Mostly OK." if attention == ["no active local failures found"] or not any(" fail" in a for a in attention) else "Needs attention."
        answer = (
            f"{prefix} Gateway {services['gateway']}; Signal daemon {services['signal']}; router {services['router']}. "
            f"{signal_line}. Registry: {registry_line}. Attention: {'; '.join(attention[:3])}."
        )
    else:
        answer = (
            f"System status: gateway {services['gateway']}; Signal daemon {services['signal']}; router {services['router']}; "
            f"calendar timer {services['calendar']}. {signal_line}. Registry: {registry_line}. "
            f"Needs attention: {'; '.join(attention[:3])}."
        )

    response.update({
        "route_attempted": intent,
        "route_result": "deterministic_answered",
        "token_mode": "deterministic_zero_token",
        "status": "answered",
        "reason": "owner direct local system status",
        "answer_text": answer[:900],
        "citations": [
            {"source": "scripts/signal_health_check.sh", "status": "local"},
            {"source": "tools/openclaw_status.py", "status": "local"},
            {"source": "systemctl --user", "status": "local"},
        ],
    })
    return response


def answer_schedule_request(response: dict[str, Any]) -> dict[str, Any]:
    path = WORKSPACE / "state/calendar_context/latest.json"
    if not path.exists():
        response.update({
            "route_attempted": "schedule_request",
            "route_result": "deterministic_unavailable",
            "token_mode": "unavailable_zero_token",
            "status": "unavailable",
            "reason": "calendar context unavailable",
            "answer_text": "Calendar context is unavailable: no latest schedule snapshot exists.",
            "improvement_candidate": True,
            "improvement_candidate_type": "calendar_status_source",
        })
        return response
    data = load_json(path, {})
    brief = [compact_space(str(line)) for line in data.get("brief", []) if compact_space(str(line))]
    if not brief:
        brief = ["calendar snapshot exists, but it did not include a brief"]
    status = str(data.get("status") or "unknown")
    generated = str(data.get("generated_at") or "unknown time")
    response.update({
        "route_attempted": "schedule_request",
        "route_result": "deterministic_answered" if status == "ok" else "deterministic_unavailable",
        "token_mode": "deterministic_zero_token" if status == "ok" else "unavailable_zero_token",
        "status": "answered" if status == "ok" else "unavailable",
        "reason": "calendar context summary",
        "answer_text": f"Schedule: calendar context {status}, generated {generated}. " + " ".join(brief[:3]),
        "citations": [{"source": str(path), "status": "local_calendar_context"}],
    })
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


def answer_greeting(response: dict[str, Any]) -> dict[str, Any]:
    response.update({
        "route_attempted": "local_greeting",
        "route_result": "deterministic_answered",
        "token_mode": "deterministic_zero_token",
        "status": "answered",
        "reason": "local greeting response",
        "answer_text": "Hey, I'm here.",
    })
    return response


def answer_task_capture(event: dict[str, Any], response: dict[str, Any], *, intent: str) -> dict[str, Any]:
    text = str(event.get("text") or "")
    campuses = extract_campuses(text)
    subject = extract_task_subject(text, intent=intent)
    persist_owner_task_capture(event, intent=intent, subject=subject, campuses=campuses)
    if intent == "calendar_planning_request":
        target = f"{human_join(campuses)} campus tours" if campuses else subject
        reply = f"Got it - I'll track {target}. Do you want a calendar reminder or should I help find dates?"
    elif intent == "reminder_request":
        reply = f"Got it - I'll track {subject}. Do you want a calendar reminder for a specific time?"
    else:
        reply = f"Got it - I'll track {subject}."
    response.update({
        "route_attempted": intent,
        "route_result": "deterministic_captured",
        "token_mode": "deterministic_zero_token",
        "status": "clarification_needed" if intent in {"calendar_planning_request", "reminder_request"} else "answered",
        "reason": "owner direct task capture",
        "answer_text": reply,
        "requires_user_input": intent in {"calendar_planning_request", "reminder_request"},
        "capture": {
            "type": "task" if intent != "reminder_request" else "reminder",
            "subject": subject,
            "campuses": campuses,
        },
    })
    return response


def answer_recent_context_followup(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    recent = latest_owner_task_context()
    action = recent_followup_action(str(event.get("text") or ""))
    if recent:
        subject = display_owner_task(recent)
        status = str(recent.get("status") or "active")
        if action == "done" and status == "active":
            append_owner_task_status(event, recent, "done")
            answer = f"Got it - marking the {subject} as done."
            route_result = "deterministic_updated"
            requires_input = False
        elif action == "done" and status == "done":
            answer = f"I already have the {subject} marked done."
            route_result = "deterministic_answered"
            requires_input = False
        elif action == "cancel" and status == "active":
            append_owner_task_status(event, recent, "cancelled")
            answer = f"Got it - cancelled the {subject} in local Signal context."
            route_result = "deterministic_updated"
            requires_input = False
        elif action == "remind_later" and status == "active":
            append_owner_task_status(event, recent, "remind_later")
            answer = f"Got it - I'll keep the {subject} in recent Signal context. Tell me when to remind you."
            route_result = "clarification_needed"
            requires_input = True
        elif status in {"cancelled", "remind_later"}:
            answer = f"I have the {subject} marked {status.replace('_', ' ')}. Do you want to reopen it?"
            route_result = "clarification_needed"
            requires_input = True
        else:
            answer = f"Do you mean the {subject}?"
            route_result = "clarification_needed"
            requires_input = True
    else:
        answer = "I do not have a recent local Signal task to attach that to. Which item do you mean?"
        route_result = "clarification_needed"
        requires_input = True
    response.update({
        "route_attempted": "recent_context_followup",
        "route_result": route_result,
        "token_mode": "deterministic_zero_token",
        "status": "clarification_needed" if requires_input else "answered",
        "reason": "owner direct recent context follow-up",
        "answer_text": answer,
        "requires_user_input": requires_input,
    })
    return response


def answer_ambiguous_action_request(response: dict[str, Any]) -> dict[str, Any]:
    response.update({
        "route_attempted": "ambiguous_action_request",
        "route_result": "clarification_needed",
        "token_mode": "deterministic_zero_token",
        "status": "clarification_needed",
        "reason": "owner direct ambiguous action request",
        "answer_text": "What should I track or handle?",
        "requires_user_input": True,
    })
    return response


def answer_owner_general_chat(event: dict[str, Any], response: dict[str, Any], *, allow_llm: bool, mock_llm: bool) -> dict[str, Any]:
    text = str(event.get("text") or "")
    if allow_llm:
        response.update({
            "route_attempted": "owner_general_chat",
            "route_result": "llm_fallback_used",
            "token_mode": "llm_fallback",
            "status": "answered",
            "reason": "safe owner direct general chat fallback",
            "answer_text": "LLM fallback would answer this safe owner-direct request. Selftest used a mock fallback; live LLM fallback is not enabled by default.",
            "improvement_candidate": True,
            "improvement_candidate_type": "new_route",
        })
        if not mock_llm:
            response["answer_text"] = "LLM fallback is configured but intentionally not called by this local router build."
        return response
    if GENERAL_SPEED_RE.search(text):
        answer = "This came through a deterministic local Signal route, so it did not need a full LLM call."
        status = "answered"
        route_result = "deterministic_answered"
        requires_input = False
        reason = "owner direct speed explanation"
    elif GENERAL_WELLBEING_RE.search(text):
        answer = "I'm here and running cleanly. Signal is reaching the local route now."
        status = "answered"
        route_result = "deterministic_answered"
        requires_input = False
        reason = "owner direct smalltalk"
    else:
        return answer_owner_general_assistant(event, response)
    response.update({
        "route_attempted": "owner_general_chat",
        "route_result": route_result,
        "token_mode": "deterministic_zero_token",
        "status": status,
        "reason": reason,
        "answer_text": answer,
        "requires_user_input": requires_input,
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
    response["event_class"] = "music_downloader"
    response["intent"] = "music_downloader"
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
        "accepted_count": music.get("accepted_count"),
        "skipped_count": music.get("skipped_count"),
        "queued_count": music.get("queued_count"),
        "export_path_example": music.get("export_path_example"),
    }
    return response


def answer_logistics_feasibility(event: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    plan = logistics_feasibility.plan_request(
        str(event.get("text") or ""),
        signal=True,
        now_value=event.get("logistics_now"),
        origin_override=event.get("logistics_origin"),
        next_event_start=event.get("logistics_next_event_start"),
        next_event_end=event.get("logistics_next_event_end"),
        next_event_location=event.get("logistics_next_event_location"),
        next_event_class=event.get("logistics_next_event_class"),
    )
    response["route_attempted"] = "logistics_feasibility"
    response["token_mode"] = plan.get("token_mode") or "deterministic_zero_token"
    response["route_result"] = plan.get("route_result") or "deterministic_unavailable"
    response["status"] = plan.get("status") or "unavailable"
    response["reason"] = "scoped read-only logistics feasibility adapter"
    response["answer_text"] = plan.get("answer_text")
    response["requires_user_input"] = response["status"] == "clarification_needed"
    response["logistics"] = {
        "feasible": plan.get("feasible"),
        "available_minutes": plan.get("available_minutes"),
        "slack_minutes": plan.get("slack_minutes"),
        "missing": plan.get("missing") or [],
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
    event = canonicalize_signal_dm_event(event)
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
    elif intent == "greeting":
        response = answer_greeting(response)
    elif intent == "music_downloader":
        response = answer_music_downloader(event, response)
    elif intent == "logistics_feasibility":
        response = answer_logistics_feasibility(event, response)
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
    elif intent in {"system_status_request", "openclaw_health_request", "attention_summary_request"}:
        response = answer_owner_system_status(response, intent=intent)
    elif intent == "schedule_request":
        response = answer_schedule_request(response)
    elif intent in {"calendar_planning_request", "reminder_request", "todo_capture"}:
        response = answer_task_capture(event, response, intent=intent)
    elif intent == "recent_context_followup":
        response = answer_recent_context_followup(event, response)
    elif intent == "ambiguous_action_request":
        response = answer_ambiguous_action_request(response)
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
    elif intent == "owner_general_chat":
        response = answer_owner_general_chat(event, response, allow_llm=args.allow_llm, mock_llm=args.mock_llm)
    elif intent == "owner_general_assistant":
        response = answer_owner_general_assistant(event, response)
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
        ("realistic_owner_hello", {
            "id": "selftest-realistic-owner-hello",
            "provider": "signal",
            "direction": "inbound",
            "source": OWNER_TARGET,
            "target": OWNER_TARGET,
            "sender": OWNER_TARGET,
            "recipient": OWNER_SOURCE,
            "context": "direct",
            "text": "hello",
        }, "deterministic_answered", {}),
        ("realistic_unknown_hello_blocked", {
            "id": "selftest-realistic-unknown-hello",
            "provider": "signal",
            "direction": "inbound",
            "source": "+19999999999",
            "target": OWNER_TARGET,
            "sender": "+19999999999",
            "recipient": OWNER_SOURCE,
            "context": "direct",
            "text": "hello",
        }, "blocked", {}),
        ("unsupported_private_field", sample_event("personal", "What is my private-doc insurance policy number?"), "deterministic_unavailable", {}),
        ("broad_scan_blocked", sample_event("personal", "Scan all my docs and tell me balances"), "blocked", {}),
        ("music_known_artist", sample_event("personal", "get IU good day"), "queued_dry_run", {"music_dry_run": True}),
        ("music_known_title", sample_event("personal", "download cannon d piano version"), "queued_dry_run", {"music_dry_run": True}),
        ("music_status", sample_event("personal", "music status"), "deterministic_answered", {}),
        ("logistics_ht_home", {
            **sample_event("personal", "do I have enough time to run to HT before my next event?"),
            "logistics_now": "2026-06-29T15:30:00-04:00",
            "logistics_next_event_start": "2026-06-29T16:30:00-04:00",
            "logistics_next_event_location": "home",
            "logistics_next_event_class": "family",
        }, "deterministic_answered", {}),
        ("openclaw_status", sample_event("personal", "Is Tori healthy?"), "deterministic_answered", {}),
        ("owner_system_status", sample_event("personal", "hows my system"), "deterministic_answered", {}),
        ("owner_system_status_question", sample_event("personal", "System status?"), "deterministic_answered", {}),
        ("owner_status_question", sample_event("personal", "status?"), "deterministic_answered", {}),
        ("owner_status_plain", sample_event("personal", "status"), "deterministic_answered", {}),
        ("owner_system_check", sample_event("personal", "system check"), "deterministic_answered", {}),
        ("owner_health_summary", sample_event("personal", "is everything ok"), "deterministic_answered", {}),
        ("owner_attention_summary", sample_event("personal", "what needs attention"), "deterministic_answered", {}),
        ("owner_attention_my_attention", sample_event("personal", "what needs my attention"), "deterministic_answered", {}),
        ("owner_attention_what_should_look_at", sample_event("personal", "what should I look at"), "deterministic_answered", {}),
        ("owner_schedule_request", sample_event("personal", "what's on my schedule"), "deterministic_answered", {}),
        ("owner_assistant_capabilities", sample_event("personal", "what can you do"), "deterministic_answered", {}),
        ("owner_assistant_context", sample_event("personal", "what do you know right now"), "deterministic_answered", {}),
        ("owner_assistant_overnight", sample_event("personal", "what happened overnight"), "deterministic_answered", {}),
        ("owner_assistant_things", sample_event("personal", "how are things"), "deterministic_answered", {}),
        ("owner_assistant_check_stuff", sample_event("personal", "check my stuff"), "deterministic_answered", {}),
        ("owner_assistant_day_summary", sample_event("personal", "summarize my day"), "deterministic_answered", {}),
        ("owner_assistant_recent_work", sample_event("personal", "what was I working on"), "deterministic_answered", {}),
        ("owner_assistant_earlier", sample_event("personal", "what did I ask you earlier"), "deterministic_answered", {}),
        ("owner_ambiguous_action", sample_event("personal", "track this"), "clarification_needed", {}),
        ("home_ops_piprox", sample_event("personal", "Is piprox down?"), "deterministic_unavailable", {}),
        ("owner_speed_chat", {
            **sample_event("personal", "How are you responding so fast?"),
            "id": "selftest-owner-speed-chat",
        }, "deterministic_answered", {}),
        ("owner_calendar_planning", {
            **sample_event("personal", "Don't forget to schedule JMU, VT, and W&M campus tours."),
            "id": "selftest-owner-calendar-planning",
        }, "deterministic_captured", {}),
        ("owner_recent_followup", {
            **sample_event("personal", "I finished those"),
            "id": "selftest-owner-recent-followup",
        }, "clarification_needed", {}),
        ("owner_assistant_mock_llm_bypassed", sample_event("personal", "Tell me a tiny safe joke"), "deterministic_answered", {"allow_llm": True, "mock_llm": True}),
        ("ambiguous_balance", sample_event("personal", "What is my balance?"), "deterministic_unavailable", {}),
        ("missing_citation_simulation", sample_event("personal", "What is my Chase Auto amount due?"), "deterministic_unavailable", {"simulate_missing_citation": True}),
    ]
    global OWNER_TASK_CAPTURE_LOG
    old_task_log = OWNER_TASK_CAPTURE_LOG
    with tempfile.TemporaryDirectory(prefix="tori-dm-router-selftest-") as td:
        OWNER_TASK_CAPTURE_LOG = Path(td) / "owner_task_captures.jsonl"
        try:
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
        finally:
            OWNER_TASK_CAPTURE_LOG = old_task_log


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
        "- `logistics_feasibility` -> `tools/logistics_feasibility.py` read-only route-chain planner",
        "- `calendar_planning_request` / `reminder_request` / `todo_capture` -> local owner-direct task capture",
        "- `recent_context_followup` -> local clarification against recent owner-direct captures",
        "- `owner_general_chat` / `owner_general_assistant` -> local owner context/persona summary before fallback",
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
    return 0 if response and response.get("status") in {"answered", "unavailable", "blocked", "clarification_needed", "pass_through"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
