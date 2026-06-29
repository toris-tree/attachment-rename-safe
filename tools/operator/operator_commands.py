#!/usr/bin/env python3
"""Operator COMMAND registry + deterministic discovery/execution layer.

Goal (the /goal): make OpenClaw operable from Signal without memorizing
system-specific commands. The capability registry (operator_capabilities.py)
answers fuzzy *intent* ("is cls healthy"); this module adds the explicit
*command catalog* Sam asked for:

  • "what systems have commands?"      -> list_systems
  • "what commands are available for cls?" / "what can msa do?" -> list_commands
  • "run cls status" / "run msa profitability" / "show msa profitability summary"
                                       -> run_command (ALLOWLISTED, read-only)
  • "why is msa standing down?"        -> run_command (msa decision)

DESIGN / SAFETY:
  * Discovery is DETERMINISTIC — systems/commands are matched from this registry
    by alias/phrase, never guessed by an LLM.
  * Execution is ALLOWLISTED — only a Command in COMMANDS with risk=read_only AND
    signal_allowed=True is ever run, and only via its pre-declared static argv /
    reader (NO arbitrary shell, NO user-supplied arguments are ever appended).
  * Mutating / critical commands are REGISTERED but blocked (signal_allowed=False)
    so "run cls apply" fails closed with a precise reason instead of doing it.
  * classify() is PURE (text -> Decision); the subprocess/file work happens only
    inside the three handlers, after route()'s unsafe/private gates have run.

Each Command carries exactly the fields the /goal specified: system, aliases,
command name, description, the actual command, risk level, Signal allowed/not,
output mode, and report-path behavior.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from operator_core import (Capability, Decision, READ_ONLY, MUTATING, CRITICAL,
                           Request, wants_detail)
import operator_handlers as H
import operator_render as render

WS = H.WS
TOOLS = H.TOOLS
MSA = H.MSA
DROPOFF = H.DROPOFF
PY = H.PY
HOME_OPS = H.HOME_OPS
MIL = WS / "projects" / "mil-engine" / "golden_ledger.py"
GOAL_AUDIT = TOOLS / "openclaw_goal_audit.py"
PIC_LOOP = TOOLS / "prompt-intent-compiler" / "pic_loop.py"
CLS_ENGINE = TOOLS / "cls_engine.py"
MUSIC_DOWNLOADER = TOOLS / "music_downloader.py"

# Output modes (how the result is summarised for Signal).
OUT_STATUS = "status"     # reuse a tested capability handler + its renderer
OUT_SUMMARY = "summary"   # run a read-only CLI / read a file -> 1-3 key facts
OUT_REPORT = "report"     # summarise an existing on-disk report + give its path


# --------------------------------------------------------------------------- #
# System vocabulary (command-layer canonical id -> label + aliases). Used by
# discovery + run resolution. Independent of the capability ENTITY_INDEX so this
# module is self-contained and testable.
# --------------------------------------------------------------------------- #
SYSTEMS: dict[str, dict] = {
    "openclaw": {"label": "OpenClaw / estate",
                 "aliases": ["openclaw", "estate", "operator", "ops layer", "ops"]},
    "cls": {"label": "CLS — Continual Learning Substrate",
            "aliases": ["cls", "learning substrate", "continual learning", "substrate"]},
    "msa": {"label": "MSA — Market Signal Assistant",
            "aliases": ["msa", "market signal", "market advisor", "market-signal", "advisory"]},
    "pic": {"label": "PIC — Prompt Intent Compiler autoloop",
            "aliases": ["pic", "prompt intent compiler", "prompt-intent compiler",
                        "prompt-intent-compiler", "pic autoloop", "pic autonomy"]},
    "mil": {"label": "MIL-Engine — golden-ticker ledger",
            "aliases": ["mil", "mil engine", "mil-engine", "golden ledger",
                        "golden ticker", "golden-ticker"]},
    "music": {"label": "Music downloader — Zephy1 queue",
              "aliases": ["music", "music downloader", "downloads", "song downloader",
                          "zephy music", "music queue"]},
    "home-ops": {"label": "Home-Ops — hosts/network",
                 "aliases": ["home ops", "home-ops", "homeops", "home servers", "home lab"]},
}


# --------------------------------------------------------------------------- #
# Command spec
# --------------------------------------------------------------------------- #
@dataclass
class Command:
    system: str                       # canonical SYSTEMS id
    name: str                         # canonical command name ("status","profitability")
    description: str                  # one-line human description
    actual: str                       # the actual underlying command (for the record)
    risk: str = READ_ONLY             # read_only | mutating | critical
    signal_allowed: bool = True       # may it run from the Signal front door?
    output_mode: str = OUT_SUMMARY    # status | summary | report
    report_path: str = ""             # report-path behaviour note (if any)
    aliases: tuple[str, ...] = ()     # command-name synonyms (resolved under run/system)
    claim_phrases: tuple[str, ...] = ()   # distinctive phrases that claim a run w/o "run"
    # execution (exactly one is used; blocked commands set neither):
    reuse_cap_id: Optional[str] = None       # OUT_STATUS: render via this capability id
    handler: Optional[Callable] = None       # OUT_STATUS: the tested handler (req)->dict
    runner: Optional[Callable] = None        # OUT_SUMMARY/REPORT: (req)->str

    @property
    def runnable(self) -> bool:
        return self.risk == READ_ONLY and self.signal_allowed


# --------------------------------------------------------------------------- #
# Read-only execution helpers (static argv only; NO shell, NO user args appended)
# --------------------------------------------------------------------------- #
def _run_argv(argv: list[str], cwd: Path, timeout: int = 35) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                           timeout=timeout, check=False)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as e:  # pragma: no cover - environment dependent
        return 1, "", f"{type(e).__name__}: {e}"


def _verdict_tag(text: str) -> str:
    """Map a verdict/status word to a compact OK/WARN/FAIL/INFO tag."""
    t = (text or "").lower()
    if any(w in t for w in ("fail", "negative", "broken", "stand down", "critical")):
        return "FAIL"
    if any(w in t for w in ("warn", "insufficient", "weak", "stale", "negligible",
                            "watch", "blocked", "unknown")):
        return "WARN"
    if any(w in t for w in ("ok", "healthy", "positive", "pass", "green")):
        return "OK"
    return "INFO"


# --- MSA: profitability evidence (read-only: --no-write, reads ro sqlite) ----
def _run_msa_profitability(req) -> str:
    rc, out, err = _run_argv([PY, str(MSA / "scripts" / "profitability_evidence.py"),
                              "--json", "--no-write"], cwd=MSA, timeout=60)
    if rc != 0 or not out.strip():
        return f"FAIL — couldn't read MSA profitability ({H.scrub((err or 'no output').strip())[:120]})."
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return "FAIL — MSA profitability output was unparseable."
    verds = d.get("verdicts", {}) or {}
    primary = verds.get("21d") or verds.get("5d") or {}
    pv = primary.get("verdict", "n/a")
    lines = [f"{_verdict_tag(pv)} — MSA profitability (observe-only, read-only):",
             f"  21d edge: {H.scrub(pv)[:120]}"]
    esv = (d.get("edge_score_verdict") or {}).get("verdict")
    if esv:
        lines.append(f"  edge-score ranking: {H.scrub(esv)[:80]} (don't size by edge score)")
    ln, sd = d.get("live_sample_n"), d.get("stale_days")
    if ln is not None:
        lines.append(f"  live sample n={ln}" + (f", data {sd}d stale" if sd else ""))
    if req.detail:
        for hz in ("5d", "21d", "63d"):
            v = verds.get(hz)
            if v:
                lines.append(f"  {hz}: {H.scrub(v.get('why',''))[:180]}")
    lines.append("  source: scripts/profitability_evidence.py (no orders, no broker).")
    return "\n".join(lines)


# --- MSA: today's decision / why standing down (read-only: reads latest report)
_DECISION_HDR = re.compile(r"^#+\s*Today.?s decision", re.IGNORECASE)


def _run_msa_decision(req) -> str:
    adv = MSA / "reports" / "advisory"
    reports = sorted(adv.glob("20*.md"), key=lambda p: p.stat().st_mtime, reverse=True) \
        if adv.is_dir() else []
    if not reports:
        return "WARN — no MSA advisory report on disk yet; nothing to explain."
    p = reports[0]
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "FAIL — couldn't read the latest MSA advisory report."
    grab, picked = False, []
    for ln in text.splitlines():
        s = ln.strip()
        if _DECISION_HDR.search(s):
            grab = True
            continue
        if grab:
            if s.startswith("### ") or (s.startswith("## ") and not _DECISION_HDR.search(s)):
                break
            if s and not s.startswith("```"):
                picked.append(H.scrub(s.lstrip("#> ").strip())[:200])
            if len(picked) >= (10 if req.detail else 4):
                break
    body = "\n".join(f"  {x}" for x in picked) if picked else "  (no decision section found)"
    tag = _verdict_tag("stand down" if "stand down" in text.lower() else "ok")
    return f"{tag} — MSA decision ({p.stem}, observe-only):\n{body}"


# --- MIL: golden-ledger maturity summary (read-only: summary --no-write --json)
def _run_mil_summary(req) -> str:
    rc, out, err = _run_argv([PY, str(MIL), "summary", "--no-write", "--json"],
                             cwd=MIL.parent, timeout=60)
    if rc != 0 or not out.strip():
        return f"FAIL — couldn't read MIL summary ({H.scrub((err or 'no output').strip())[:120]})."
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return "FAIL — MIL summary output was unparseable."
    if not d.get("available", True):
        return "WARN — MIL golden-ledger has no gradeable data yet."
    avail = d.get("by_availability", {}) or {}
    oc = d.get("outcomes_by_status", {}) or {}
    return ("OK — MIL golden-ticker ledger (observe-only):\n"
            f"  theses {d.get('theses','?')} — trusted {avail.get('trusted',0)}, "
            f"alt-only {avail.get('alt_only',0)}, absent {avail.get('absent',0)}, "
            f"unsupported {avail.get('unsupported',0)}\n"
            f"  outcomes pending {oc.get('pending',0)}; baserate n={d.get('baserate_outcomes',0)}.")


# --- MIL: golden-ticker watchlist (read-only: summarise the EXISTING report) --
def _run_mil_watchlist(req) -> str:
    rpt = DROPOFF / "golden-ticker-watchlist.md"
    if not H._is_file(rpt):
        return ("WARN — no golden-ticker watchlist report on disk yet. "
                "Generate it from a terminal: golden_ledger.py watchlist.")
    age_h = round((time.time() - rpt.stat().st_mtime) / 3600.0, 1)
    summ = H._summarize_report(rpt, 12 if req.detail else 5)
    body = "\n".join(f"  {s}" for s in summ) if summ else "  (no readable lines)"
    return f"INFO — golden-ticker watchlist ({age_h}h old):\n{body}\n  report: {rpt}"


# --- Home-Ops: one-line-per-host brief (read-only) --------------------------
def _run_home_brief(req) -> str:
    rc, out, err = _run_argv([PY, str(HOME_OPS), "brief"], cwd=WS, timeout=25)
    if not out.strip():
        return f"FAIL — couldn't read the Home-Ops brief ({H.scrub((err or 'no output').strip())[:120]})."
    lines = [H.scrub(l.rstrip())[:200] for l in out.splitlines() if l.strip()]
    keep = lines if req.detail else lines[:8]
    head = lines[0] if lines else "home-ops"
    tag = _verdict_tag(head)
    return f"{tag} — " + "\n".join(keep)


# --- Estate: end-goal audit (read-only: --json --no-write) ------------------
def _run_goal_audit(req) -> str:
    rc, out, err = _run_argv([PY, str(GOAL_AUDIT), "--json", "--no-write"], cwd=WS, timeout=45)
    if rc != 0 or not out.strip():
        return f"FAIL — couldn't run the goal audit ({H.scrub((err or 'no output').strip())[:120]})."
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return "FAIL — goal-audit output was unparseable."
    units = d.get("units", []) or []
    stale = d.get("stale_or_blocked", []) or []
    goals = d.get("end_goals", {}) or {}
    tag = "WARN" if stale else "OK"
    head = (f"{tag} — Goal audit: {len(units)} projects across {len(goals)} end-goals; "
            f"{len(stale)} stale/blocked.")
    if stale:
        names = []
        for s in stale:
            if isinstance(s, dict):
                names.append(str(s.get("system") or s.get("id") or s.get("unit")
                                 or s.get("name") or "?"))
            else:
                names.append(str(s))
        head += "\n  stale/blocked: " + ", ".join(H.scrub(", ".join(names))[:200].split(", ")
                                                   [: (len(names) if req.detail else 6)])
    return head


# --- Estate: overnight ops digest (read-only: aggregates existing state) -----
def _run_overnight(req) -> str:
    """Deterministic overnight ops status. Aggregates read-only state only —
    private-docs ingest, Solomon/nightly, CLS, failed timers/jobs, gateway/Signal
    health, action-needed — via overnight_status.py (each source degrades to
    'unknown' on error; never raises into the Signal path)."""
    try:
        import overnight_status
        return overnight_status.build(detail=bool(getattr(req, "detail", False)))
    except Exception as e:  # never crash the Signal path
        return (f"WARN — couldn't assemble the overnight digest "
                f"({type(e).__name__}). Gateway/timers may still be fine; "
                "check `run openclaw status`.")


# --- Estate: NightOps decision-grade night-job status (read-only view) -------
def _run_nightjobs(req) -> str:
    """Outcome-verified night-job health: expected-vs-actual with REASONS
    (fresh/stale/empty/duplicate/green-but-useless), what was auto-fixed, and
    what needs approval. Read-only view (no repairs executed). Degrades, never
    raises into the Signal path."""
    try:
        import sys as _sys
        _sys.path.insert(0, str(TOOLS / "nightops"))
        import night_ops as NO
        m = NO.load_manifest()
        verdicts = NO.run_verdicts(m)
        repairs = NO.do_repairs(verdicts, NO._jobs_by_id(m), apply=False)
        return NO.render_status(verdicts, repairs, detail=bool(getattr(req, "detail", False)))
    except Exception as e:  # never crash the Signal path
        return (f"WARN — couldn't assemble night-job status ({type(e).__name__}). "
                "Try `run openclaw overnight`.")


# --- Estate: Signal router live-path proof (read-only diagnostic) ------------
def _run_router_proof(req) -> str:
    """Deterministic proof of which Signal routers are LIVE vs inert/shadowed.
    Read-only; emits router names + load state + priorities only (no secrets)."""
    try:
        import signal_router_proof as proof
        data = proof.prove(detail=bool(getattr(req, "detail", False)))
        return proof.render(data, bool(getattr(req, "detail", False)))
    except Exception as e:  # never crash the Signal path
        return (f"WARN — couldn't assemble the router proof ({type(e).__name__}).")


# --- PIC: utility-loop status, timer status, and logs (read-only) ------------
def _render_static_command(title: str, argv: list[str], timeout: int = 35,
                           ok_codes: tuple[int, ...] = (0,)) -> str:
    rc, out, err = _run_argv(argv, cwd=WS, timeout=timeout)
    body = "\n".join(x for x in (out.strip(), err.strip()) if x)
    lines = [H.scrub(x.rstrip())[:220] for x in body.splitlines() if x.strip()]
    tag = "OK" if rc in ok_codes else "WARN"
    if not lines:
        lines = [f"no output (exit {rc})"]
    return f"{tag} — {title}:\n" + "\n".join(f"  {x}" for x in lines[:14])


def _run_pic_report(req) -> str:
    return _render_static_command(
        "PIC autoloop report",
        [PY, str(PIC_LOOP), "report"],
        timeout=45,
    )


def _run_pic_report_json(req) -> str:
    return _render_static_command(
        "PIC autoloop report JSON",
        [PY, str(PIC_LOOP), "report", "--json"],
        timeout=45,
    )


def _run_pic_timer_status(req) -> str:
    return _render_static_command(
        "PIC autoloop timer status",
        ["systemctl", "--user", "status", "pic-autoloop.timer", "--no-pager"],
        timeout=20,
    )


def _run_pic_service_status(req) -> str:
    # A completed oneshot service is normally inactive/dead and systemctl returns 3.
    return _render_static_command(
        "PIC autoloop service status",
        ["systemctl", "--user", "status", "pic-autoloop.service", "--no-pager"],
        timeout=20,
        ok_codes=(0, 3),
    )


def _run_pic_logs(req) -> str:
    return _render_static_command(
        "PIC autoloop logs",
        ["journalctl", "--user", "-u", "pic-autoloop.service", "-n", "80", "--no-pager"],
        timeout=20,
    )


def _run_cls_engine_status(req) -> str:
    return _render_static_command(
        "CLS improvement engine status",
        [PY, str(CLS_ENGINE), "status"], timeout=25)


def _run_cls_digest(req) -> str:
    # the honest 'what got better today' answer (verified, user-visible deltas only)
    return _render_static_command(
        "CLS daily improvement digest", [PY, str(CLS_ENGINE), "digest"], timeout=25)


def _run_cls_improvements(req) -> str:
    return _render_static_command(
        "CLS verified improvements ledger",
        [PY, str(CLS_ENGINE), "ledger", "--limit", "12"], timeout=25)


def _run_cls_retention(req) -> str:
    # which fixes are durable vs still provisional vs demoted on recurrence
    return _render_static_command(
        "CLS retention tracker (durable vs probationary vs demoted)",
        [PY, str(CLS_ENGINE), "retention"], timeout=25)


def _run_cls_coverage(req) -> str:
    # which estate systems CLS sees/repairs, and the prioritized blind-spot gaps
    return _render_static_command(
        "CLS estate coverage audit (systems covered + blind-spot gaps)",
        [PY, str(CLS_ENGINE), "coverage"], timeout=30)


def _run_music_command(name: str, title: str, timeout: int = 45) -> Callable:
    def _runner(req) -> str:
        return _render_static_command(
            title,
            [PY, str(MUSIC_DOWNLOADER), name],
            timeout=timeout,
        )
    return _runner


# --------------------------------------------------------------------------- #
# THE COMMAND REGISTRY (the allowlist). Several read-only commands per system +
# a few blocked mutating/critical ones to prove the gate fails closed.
# --------------------------------------------------------------------------- #
COMMANDS: list[Command] = [
    # ---- OpenClaw / estate ----
    Command("openclaw", "status", "Whole-estate status (systems + hosts + jobs).",
            "openclaw_status.py --json", output_mode=OUT_STATUS,
            aliases=("status", "health", "estate"),
            reuse_cap_id="openclaw_status", handler=H.h_openclaw_status),
    Command("openclaw", "overnight", "Overnight ops digest (ingest, learning, jobs, health).",
            "overnight_status.py (read-only aggregate)", output_mode=OUT_SUMMARY,
            aliases=("overnight", "overnight status", "overnight report",
                     "nightly status", "overnight digest"),
            claim_phrases=("overnight status", "overnight report", "overnight digest",
                           "what happened overnight", "how was overnight",
                           "overnight ops", "overnight summary"),
            runner=_run_overnight),
    Command("openclaw", "nightjobs", "Outcome-verified night-job health (expected-vs-actual + reasons + auto-fixes).",
            "night_ops.py status (read-only view)", output_mode=OUT_SUMMARY,
            aliases=("nightjobs", "night jobs", "job health", "night job status",
                     "nightops", "jobs status"),
            claim_phrases=("night job status", "nightjob status", "job health",
                           "are the nightly jobs ok", "did the jobs run",
                           "which jobs failed", "nightops status"),
            runner=_run_nightjobs),
    Command("openclaw", "routers", "Signal router live-path proof (live vs inert/shadowed).",
            "signal_router_proof.py (read-only diagnostic)", output_mode=OUT_SUMMARY,
            aliases=("routers", "router proof", "signal routers", "router status"),
            claim_phrases=("router proof", "routers live", "are my routers live",
                           "signal routers", "router live path", "live path proof",
                           "which routers are live"),
            runner=_run_router_proof),
    Command("openclaw", "next", "Declared next action(s) needing attention.",
            "openclaw_next.py --json", output_mode=OUT_STATUS,
            aliases=("next", "next action", "todos"),
            reuse_cap_id="next_action", handler=H.h_next_action),
    Command("openclaw", "brief", "The daily operations brief.",
            "openclaw_daily_brief.py", output_mode=OUT_STATUS,
            aliases=("brief", "daily brief", "rundown"),
            reuse_cap_id="daily_brief", handler=H.h_daily_brief),
    Command("openclaw", "version", "Runtime vs label vs source vs latest version.",
            "version_info (gateway/service/source/appcast)", output_mode=OUT_STATUS,
            aliases=("version",), reuse_cap_id="version_info", handler=H.h_version_info),
    Command("openclaw", "goal-audit", "End-goal audit: which projects advance/feed/stale.",
            "openclaw_goal_audit.py --json --no-write", output_mode=OUT_SUMMARY,
            aliases=("goal audit", "goal-audit", "end goal", "audit goals"),
            claim_phrases=("goal audit", "end-goal audit", "end goal audit",
                           "are my projects advancing"),
            runner=_run_goal_audit),

    # ---- CLS (improvement engine; rebuilt 2026-06-20, outcome-driven) ----
    Command("cls", "status", "CLS improvement engine status (verified improvements, open blockers).",
            "cls_engine.py status", output_mode=OUT_STATUS,
            aliases=("status", "engine"),
            # "is cls healthy" / other ordinary health phrasing is intentionally
            # NOT claimed here — it fuzzy-routes to the cls_status capability.
            # claim_phrases are reserved for distinctive explicit command phrases.
            claim_phrases=("cls status", "cls engine status"),
            runner=_run_cls_engine_status),
    Command("cls", "digest", "What did CLS improve today? (verified, user-visible deltas only).",
            "cls_engine.py digest", output_mode=OUT_REPORT,
            report_path="registry/substrate/improvement/digests/latest.md",
            aliases=("digest", "what improved", "improvements today", "what got better"),
            claim_phrases=("what did cls improve", "what got better today",
                           "cls digest", "what improved today", "daily improvement"),
            runner=_run_cls_digest),
    Command("cls", "improvements", "The verified improvements ledger (outcome history).",
            "cls_engine.py ledger", output_mode=OUT_SUMMARY,
            aliases=("improvements", "ledger", "wins"),
            claim_phrases=("cls improvements", "improvement ledger", "cls wins"),
            runner=_run_cls_improvements),
    Command("cls", "retention", "Which fixes are DURABLE vs still on probation vs demoted on recurrence.",
            "cls_engine.py retention", output_mode=OUT_SUMMARY,
            aliases=("retention", "durable", "durable wins", "probation"),
            claim_phrases=("cls retention", "durable improvements", "retention tracker",
                           "what is still holding", "what got demoted"),
            runner=_run_cls_retention),
    Command("cls", "coverage", "Which estate systems CLS sees/repairs + prioritized blind-spot gaps.",
            "cls_engine.py coverage", output_mode=OUT_SUMMARY,
            aliases=("coverage", "estate coverage", "gaps", "blind spots"),
            claim_phrases=("cls coverage", "estate coverage", "what does cls cover",
                           "cls gaps", "coverage gaps", "what is cls missing"),
            runner=_run_cls_coverage),
    Command("cls", "daily", "Run the daily improvement pass (mutates: applies repairs).",
            "cls_engine.py daily", risk=MUTATING, signal_allowed=False,
            # "run" is the run-VERB (see _RUN_VERB) — never an alias, or every
            # "run cls <x>" would match this mutating command instead of guiding.
            aliases=("daily", "apply", "promote")),

    # ---- MSA ----
    Command("msa", "status", "MSA advisor status + latest advisory summary.",
            "advisory report (reports/advisory)", output_mode=OUT_STATUS,
            aliases=("status", "advisory"),
            reuse_cap_id="msa_status", handler=H.h_msa_status),
    Command("msa", "profitability", "Does MSA's advice beat SPY? (honest evidence verdict).",
            "profitability_evidence.py --json --no-write", output_mode=OUT_SUMMARY,
            report_path="reports/profitability/ (write suppressed by --no-write)",
            aliases=("profitability", "profit", "pnl", "edge"),
            claim_phrases=("profitability", "is msa profitable", "does msa beat spy",
                           "beat spy", "is the advice profitable"),
            runner=_run_msa_profitability),
    Command("msa", "decision", "Today's observe-only decision / why MSA is standing down.",
            "latest reports/advisory/<date>.md decision section", output_mode=OUT_REPORT,
            report_path="reports/advisory/<date>.md",
            aliases=("decision", "stand down", "standing down", "why down"),
            claim_phrases=("standing down", "stand down", "why is msa down",
                           "msa decision", "why no signal"),
            runner=_run_msa_decision),

    # ---- PIC / Prompt Intent Compiler autoloop ----
    Command("pic", "report", "PIC autoloop report.",
            "python3 tools/prompt-intent-compiler/pic_loop.py report",
            output_mode=OUT_SUMMARY,
            aliases=("report", "status", "autonomy status", "loop report"),
            claim_phrases=("pic status", "pic autonomy status"),
            runner=_run_pic_report),
    Command("pic", "report-json", "PIC autoloop report as JSON.",
            "python3 tools/prompt-intent-compiler/pic_loop.py report --json",
            output_mode=OUT_SUMMARY,
            aliases=("report json", "json report", "report-json", "status json"),
            runner=_run_pic_report_json),
    Command("pic", "autoloop", "Run the PIC autoloop manually.",
            "python3 tools/prompt-intent-compiler/pic_loop.py autoloop",
            risk=MUTATING, signal_allowed=False,
            aliases=("autoloop", "run autoloop", "manual autoloop"),
            claim_phrases=("run pic autoloop",)),
    Command("pic", "pause", "Pause PIC autonomy with the kill switch.",
            "python3 tools/prompt-intent-compiler/pic_loop.py disable --reason \"pause PIC autonomy\"",
            risk=MUTATING, signal_allowed=False,
            aliases=("pause", "disable", "pause autonomy", "disable autonomy"),
            claim_phrases=("pause pic autonomy", "disable pic autonomy")),
    Command("pic", "resume", "Resume PIC autonomy by removing the kill switch.",
            "python3 tools/prompt-intent-compiler/pic_loop.py enable",
            risk=MUTATING, signal_allowed=False,
            aliases=("resume", "enable", "resume autonomy", "enable autonomy"),
            claim_phrases=("resume pic autonomy", "enable pic autonomy")),
    Command("pic", "timer-status", "PIC autoloop systemd timer status.",
            "systemctl --user status pic-autoloop.timer --no-pager",
            output_mode=OUT_SUMMARY,
            aliases=("timer status", "scheduled", "schedule", "timer"),
            claim_phrases=("is pic scheduled", "pic scheduled", "pic timer status"),
            runner=_run_pic_timer_status),
    Command("pic", "service-status", "PIC autoloop systemd service status.",
            "systemctl --user status pic-autoloop.service --no-pager",
            output_mode=OUT_SUMMARY,
            aliases=("service status", "service"),
            claim_phrases=("pic service status",),
            runner=_run_pic_service_status),
    Command("pic", "logs", "PIC autoloop journal logs.",
            "journalctl --user -u pic-autoloop.service -n 80 --no-pager",
            output_mode=OUT_SUMMARY,
            aliases=("logs", "journal", "journal logs", "autoloop logs"),
            claim_phrases=("show pic autoloop logs", "pic autoloop logs"),
            runner=_run_pic_logs),
    Command("pic", "disable-timer", "Disable the PIC autoloop timer.",
            "systemctl --user disable --now pic-autoloop.timer",
            risk=MUTATING, signal_allowed=False,
            aliases=("disable timer", "stop timer", "turn off timer")),
    Command("pic", "enable-timer", "Enable the PIC autoloop timer.",
            "systemctl --user enable --now pic-autoloop.timer",
            risk=MUTATING, signal_allowed=False,
            aliases=("enable timer", "start timer", "turn on timer")),

    # ---- MIL-Engine ----
    Command("mil", "summary", "MIL golden-ledger maturity summary.",
            "golden_ledger.py summary --no-write --json", output_mode=OUT_SUMMARY,
            aliases=("summary", "maturity", "ledger summary"),
            claim_phrases=("golden ledger summary",),
            runner=_run_mil_summary),
    Command("mil", "watchlist", "Golden-ticker watchlist (reads the existing report).",
            "reads /mnt/dropoff/golden-ticker-watchlist.md", output_mode=OUT_REPORT,
            report_path="/mnt/dropoff/golden-ticker-watchlist.md",
            aliases=("watchlist", "golden watchlist", "tickers"),
            claim_phrases=("golden watchlist", "golden ticker watchlist",
                           "golden-ticker watchlist"),
            runner=_run_mil_watchlist),
    Command("mil", "build", "Rebuild the golden-ledger db (writes state).",
            "golden_ledger.py build", risk=MUTATING, signal_allowed=False,
            aliases=("build", "rebuild")),

    # ---- Music downloader (Zephy1 queue; scoped adapter, no shell exposure) ----
    Command("music", "status", "Music queue health and status counts.",
            "music_downloader.py status", output_mode=OUT_SUMMARY,
            aliases=("status", "queue", "health"),
            claim_phrases=("music status", "music queue status", "music queue health"),
            runner=_run_music_command("status", "Music downloader status")),
    Command("music", "recent", "Recent music queue rows.",
            "music_downloader.py recent", output_mode=OUT_SUMMARY,
            aliases=("recent", "latest"),
            claim_phrases=("music recent", "recent music downloads"),
            runner=_run_music_command("recent", "Recent music queue rows")),
    Command("music", "failures", "Failed music queue rows.",
            "music_downloader.py failures", output_mode=OUT_SUMMARY,
            aliases=("failures", "failed", "errors"),
            claim_phrases=("music failures", "music failed downloads"),
            runner=_run_music_command("failures", "Music queue failures")),
    Command("music", "partials", "Partial music queue rows where one output exists and another is skipped/missing.",
            "music_downloader.py partials", output_mode=OUT_SUMMARY,
            aliases=("partials", "partial", "skipped"),
            claim_phrases=("music partials", "partial music downloads"),
            runner=_run_music_command("partials", "Music queue partials")),
    Command("music", "add", "Add a music request through the scoped Signal adapter.",
            "music add <free text>", risk=MUTATING, signal_allowed=False,
            aliases=("add", "download", "get")),
    Command("music", "run", "Run Zephy1 music queue through safe-run-download-queue.ps1.",
            "music_downloader.py run", risk=MUTATING, signal_allowed=False,
            aliases=("run", "process", "start")),
    Command("music", "pick", "Confirm a pending ambiguous music match.",
            "music pick <number>", risk=MUTATING, signal_allowed=False,
            aliases=("pick", "choose", "select")),
    Command("music", "cancel", "Cancel pending ambiguous music choices.",
            "music cancel", risk=MUTATING, signal_allowed=False,
            aliases=("cancel", "clear")),

    # ---- Home-Ops ----
    Command("home-ops", "status", "Home-Ops hosts overview.",
            "home_ops.py status", output_mode=OUT_STATUS,
            aliases=("status", "hosts"),
            reuse_cap_id="home_ops_health", handler=H.h_home_ops_health),
    Command("home-ops", "brief", "One-line-per-host Home-Ops brief.",
            "home_ops.py brief", output_mode=OUT_SUMMARY,
            aliases=("brief", "hosts brief"),
            runner=_run_home_brief),
    Command("home-ops", "reboot", "Reboot a host (critical; terminal/approval only).",
            "home_ops.py plan reboot <host>", risk=CRITICAL, signal_allowed=False,
            aliases=("reboot", "power cycle")),
]


def _by_id(system: str, name: str) -> Optional[Command]:
    return next((c for c in COMMANDS if c.system == system and c.name == name), None)


# --------------------------------------------------------------------------- #
# Deterministic resolution (PURE: text -> system/command). No LLM.
# --------------------------------------------------------------------------- #
_RUN_VERB = re.compile(r"\b(run|rerun|re-run|launch|kick\s*off)\b", re.IGNORECASE)
_LIST_SYSTEMS = re.compile(
    r"\b(what|which)\s+systems?\b.*\b(commands?|run|available)\b"
    r"|\blist\s+(the\s+)?systems?\b"
    r"|\bwhat\s+can\s+(?:i|you)\s+run\b"
    r"|\b(?:what|which)\s+systems?\s+(?:are\s+there|do\s+(?:i|we)\s+have)\b",
    re.IGNORECASE)
_LIST_COMMANDS = re.compile(
    r"\bwhat\s+commands?\b"
    r"|\b(list|show)\s+(the\s+)?commands?\b"
    r"|\bcommands?\s+(for|available|does|do|of)\b",
    re.IGNORECASE)
# "what can <X> do" / "what does <X> offer" — only treated as list-commands when
# <X> resolves to a real system (so generic "what can you do" stays help).
_WHAT_CAN = re.compile(
    r"\bwhat\s+can\s+.+?\s+do\b|\bwhat\s+does\s+.+?\s+(do|offer|have)\b",
    re.IGNORECASE)
# Bare "overnight" (and tight variants) is a deterministic command, not chat.
# Kept tight so "I left it running overnight" doesn't get claimed.
_OVERNIGHT = re.compile(
    r"^\s*overnight\.?\s*$"
    r"|\bovernight\s+(?:status|report|summary|brief|recap|rundown|digest|ops|jobs?)\b"
    r"|\bnightly\s+(?:status|report|summary|digest)\b"
    r"|\bhow\s+(?:did|was|were)\s+(?:the\s+)?(?:overnight|nightly)\b"
    r"|\bwhat\s+happened\s+overnight\b",
    re.IGNORECASE)


def _phrase_in(phrase: str, low: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])", low) is not None


def resolve_system(low: str) -> Optional[str]:
    """Longest-alias system match in the (lowercased) text, or None."""
    best: Optional[tuple[int, str]] = None
    for sysid, spec in SYSTEMS.items():
        for al in spec["aliases"]:
            if _phrase_in(al, low):
                cand = (len(al), sysid)
                if best is None or cand[0] > best[0]:
                    best = cand
    return best[1] if best else None


def _match_commands(low: str, sysid: Optional[str]) -> list[tuple[int, Command]]:
    hits: list[tuple[int, Command]] = []
    for c in COMMANDS:
        if sysid and c.system != sysid:
            continue
        for al in (c.name,) + c.aliases:
            if _phrase_in(al, low):
                hits.append((len(al), c))
                break
    hits.sort(key=lambda x: -x[0])
    return hits


def resolve_by_claim(low: str) -> Optional[Command]:
    """A distinctive command phrase claims a run even without a 'run' verb."""
    best: Optional[tuple[int, Command]] = None
    for c in COMMANDS:
        for ph in c.claim_phrases:
            if _phrase_in(ph, low):
                cand = (len(ph), c)
                if best is None or cand[0] > best[0]:
                    best = cand
    return best[1] if best else None


# --------------------------------------------------------------------------- #
# The three command-layer capabilities (handlers below; classify points here).
# --------------------------------------------------------------------------- #
def _render_text(d: dict, detail: bool) -> str:
    return render._clip(d.get("text", ""), render.MAX_DETAIL if detail else render.MAX_CONCISE)


def h_list_systems(req) -> dict:
    lines = ["Systems with commands (read-only over Signal):"]
    for sysid, spec in SYSTEMS.items():
        runnable = [c.name for c in COMMANDS if c.system == sysid and c.runnable]
        if runnable:
            lines.append(f"  • {sysid} — {len(runnable)} cmd(s): {', '.join(runnable)}")
    lines.append("Ask: “what commands for <system>” or “run <system> <command>”.")
    return {"ok": True, "text": "\n".join(lines)}


def h_list_commands(req) -> dict:
    sysid = req.meta.get("system")
    if not sysid:
        d = h_list_systems(req)
        return {"ok": True, "text": "Tell me which system. " + d["text"]}
    label = SYSTEMS.get(sysid, {}).get("label", sysid)
    cmds = [c for c in COMMANDS if c.system == sysid]
    if not cmds:
        return {"ok": True, "text": f"No registered commands for '{sysid}'."}
    lines = [f"{label} — commands:"]
    for c in cmds:
        tag = "read-only" if c.runnable else f"BLOCKED ({c.risk})"
        if sysid == "pic":
            lines.append(f"  • {c.name} [{tag}]")
        else:
            lines.append(f"  • {c.name} — {c.description} [{tag}]")
    if sysid == "pic":
        lines.append("Blocked controls return the terminal command without running it.")
    lines.append(f"Run with: “run {sysid} <command>”.")
    return {"ok": True, "text": "\n".join(lines)}


def h_run_command(req) -> dict:
    cmd: Optional[Command] = req.meta.get("command")
    if cmd is None:
        return h_list_systems(req)
    # Defense in depth: re-check the allowlist at execution time.
    if not cmd.runnable:
        return {"ok": True, "text": (
            f"‘{cmd.system} {cmd.name}’ is registered but NOT runnable from Signal "
            f"({cmd.risk}). I only run safe, read-only commands here — this one needs a "
            "terminal / approval.")}
    try:
        if cmd.output_mode == OUT_STATUS and cmd.handler is not None:
            data = cmd.handler(req)
            text = render.render(cmd.reuse_cap_id or "run_command", data, req.detail)
        elif cmd.runner is not None:
            text = cmd.runner(req)
        else:  # pragma: no cover - misconfigured entry
            text = f"'{cmd.system} {cmd.name}' has no executor wired."
    except Exception as e:  # never crash the Signal path
        text = (f"I hit a problem running {cmd.system} {cmd.name} "
                f"({type(e).__name__}). Try again shortly.")
    return {"ok": True, "text": text}


# --------------------------------------------------------------------------- #
# Receipt-ingest intent (deterministic; DM-only). The ONLY live receipt path is
# the openclaw-managed `receipt-ingest` hook: Signal-GROUP-only, image-only, fires
# on message:preprocessed and silently enqueues to projects/receipts/inbox/ (the
# receipt_ingest_worker then logs it to the budget sheet). The DM path
# (veryfi-dm-enqueue) is RETIRED. So a receipt asked for as TEXT, or sent in a DM,
# used to fall through to the generic LLM. This claims a CLEAR receipt-ingest ask
# in a DM and answers deterministically (redirect / need-attachment) instead — it
# does NOT invent an extractor, open a new ingest entrypoint, or touch the group
# path. Tight enough that ambiguous receipt chatter defers to the agent.
_RECEIPT_INTENT = re.compile(
    r"\b(?:ingest|log|scan|submit|upload|expense|categori[sz]e|capture|process|"
    r"track|record|file)\b[\w\s,'\"()-]{0,24}?\breceipts?\b"
    r"|\breceipts?\b[\w\s,'\"()-]{0,24}?\b(?:ingest(?:ion)?|"
    r"(?:in)?to\s+(?:the\s+)?budget|for\s+(?:ingest|the\s+budget|expenses?))"
    r"|\b(?:here'?s|attached|sending|i'?m\s+sending|adding)\b"
    r"[\w\s,'\"()-]{0,20}?\breceipts?\b",
    re.IGNORECASE)

# A bare image/file with no caption is handled upstream (the JS adapter returns
# early on empty text); these messages always carry a clear textual ask.
_RECEIPT_REDIRECT = (
    "🧾 Receipt auto-logging runs in the dedicated receipts group, not in DMs — "
    "direct-message receipts aren't ingested. Forward this receipt image to that "
    "group and it'll be added to the budget sheet automatically.")
_RECEIPT_NEED_ATTACHMENT = (
    "🧾 To log a receipt I need the actual image — I don't see one attached. Send "
    "the receipt as a photo in the receipts group and it's logged automatically. "
    "A text message on its own can't be ingested.")


def h_receipt(req) -> dict:
    mode = (req.meta or {}).get("receipt_mode", "need_attachment")
    text = _RECEIPT_REDIRECT if mode == "redirect_group" else _RECEIPT_NEED_ATTACHMENT
    return {"ok": True, "text": text}


RECEIPT_CAP = Capability(
    id="receipt_ingest", domain="receipts",
    summary="Log a receipt image into the budget sheet (receipts group).",
    examples=[], keywords=[], handler=h_receipt, render=_render_text)


def classify_receipt(text: str, context: str = "direct",
                     has_attachment: bool = False) -> Optional[Decision]:
    """Deterministic receipt-ingest intent → Decision, or None to defer.

    Claims ONLY a clear receipt-ingest ask in a DM. Budget-GROUP receipts are owned
    by the managed receipt-ingest hook (it enqueues the image on preprocessed), so
    group context returns None and is never double-handled. Runs after route()'s
    unsafe/private gates, so a finance receipt ("log my card statement receipt")
    fails closed as private before ever reaching here."""
    low = (text or "").lower()
    if not low.strip() or not _RECEIPT_INTENT.search(low):
        return None
    if context != "direct":
        return None
    mode = "redirect_group" if has_attachment else "need_attachment"
    return _answer(RECEIPT_CAP, text, receipt_mode=mode)


LIST_SYSTEMS_CAP = Capability(
    id="list_systems", domain="discovery",
    summary="List the systems that have runnable commands.",
    examples=[], keywords=[], handler=h_list_systems, render=_render_text)
LIST_COMMANDS_CAP = Capability(
    id="list_commands", domain="discovery",
    summary="List the commands available for a system.",
    examples=[], keywords=[], handler=h_list_commands, render=_render_text)
RUN_COMMAND_CAP = Capability(
    id="run_command", domain="run",
    summary="Run a registered, read-only command (e.g. “run msa profitability”).",
    examples=[], keywords=[], handler=h_run_command, render=_render_text)

CMD_CAPS = [LIST_SYSTEMS_CAP, LIST_COMMANDS_CAP, RUN_COMMAND_CAP]


# --------------------------------------------------------------------------- #
# classify() — the deterministic command-layer router. Returns a Decision the
# capability core can act on, or None to fall through to fuzzy intent routing.
# Runs AFTER route()'s unsafe/private gates (so all existing protections apply).
# --------------------------------------------------------------------------- #
def _run_decision(cmd: Command, text: str) -> Decision:
    req = Request(text=text, detail=wants_detail(text), meta={"command": cmd})
    if not cmd.runnable:
        return Decision(action="refuse", capability=RUN_COMMAND_CAP, request=req, score=1.0,
                        reason=f"blocked: command '{cmd.system} {cmd.name}' is "
                               f"{cmd.risk}, not allowed from Signal")
    return Decision(action="answer", capability=RUN_COMMAND_CAP, request=req, score=1.0,
                    reason="run_command")


def _answer(cap: Capability, text: str, **meta) -> Decision:
    return Decision(action="answer", capability=cap,
                    request=Request(text=text, detail=wants_detail(text), meta=meta),
                    score=1.0, reason=cap.id)


def classify(text: str) -> Optional[Decision]:
    low = (text or "").lower()
    if not low.strip():
        return None

    # 0) Bare/tight "overnight" command -> the read-only overnight ops digest.
    #    Checked first so the single word isn't swallowed by fuzzy intent routing.
    if _OVERNIGHT.search(low):
        cmd = _by_id("openclaw", "overnight")
        if cmd is not None:
            return _run_decision(cmd, text)

    # 1) Discovery: list systems  (check before list_commands; more specific).
    if _LIST_SYSTEMS.search(low):
        return _answer(LIST_SYSTEMS_CAP, text)

    # 2) Discovery: list commands (optionally for a named system).
    if _LIST_COMMANDS.search(low):
        return _answer(LIST_COMMANDS_CAP, text, system=resolve_system(low))

    # 2b) "what can <system> do" — only when a real system is named (else it's
    #     the generic "what can you do" help, handled downstream).
    if _WHAT_CAN.search(low):
        sysid = resolve_system(low)
        if sysid:
            return _answer(LIST_COMMANDS_CAP, text, system=sysid)

    # 3) Explicit run intent.
    if _RUN_VERB.search(low):
        sysid = resolve_system(low)
        hits = _match_commands(low, sysid)
        if hits:
            # If no system was named and the match is a generic name shared across
            # systems, it's ambiguous -> guide rather than guess.
            if not sysid and len({c.system for _, c in hits}) > 1:
                return _answer(LIST_SYSTEMS_CAP, text)
            return _run_decision(hits[0][1], text)
        if sysid:
            return _answer(LIST_COMMANDS_CAP, text, system=sysid)
        return _answer(LIST_SYSTEMS_CAP, text)

    # 4) Distinctive command phrase claims a run without an explicit verb
    #    ("why is msa standing down", "show msa profitability summary").
    claimed = resolve_by_claim(low)
    if claimed is not None:
        return _run_decision(claimed, text)

    return None
