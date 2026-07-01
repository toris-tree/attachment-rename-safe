#!/usr/bin/env python3
"""Scoped Tori/Signal adapter for the Zephy1 music download queue.

Contract: docs/core/MUSIC_DOWNLOADER_CAPABILITY.md

This module never exposes shell access to Signal. It only calls:
- read-only Zephy1 queue/log/status snippets
- Z:\\music\\tools\\add-download-queue.ps1
- Z:\\music\\tools\\safe-run-download-queue.ps1
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from pathlib import PureWindowsPath
from typing import Any
from urllib.parse import urlparse


WORKSPACE = Path("/home/tori/.openclaw/workspace")
CONFIG = WORKSPACE / "config/music_downloader.json"
STATE_DIR = WORKSPACE / "runtime/local/music-downloader"
PENDING = Path(os.environ.get("MUSIC_DOWNLOADER_PENDING", str(STATE_DIR / "pending.json")))
AUDIT = Path(os.environ.get("MUSIC_DOWNLOADER_AUDIT", str(STATE_DIR / "audit.jsonl")))
LAST_BATCH = Path(os.environ.get("MUSIC_DOWNLOADER_LAST_BATCH", str(STATE_DIR / "last_batch.json")))
BATCH_DIR = Path(os.environ.get("MUSIC_DOWNLOADER_BATCH_DIR", str(STATE_DIR / "batches")))
ACTIVE_RUN_TARGET = Path(os.environ.get("MUSIC_DOWNLOADER_ACTIVE_RUN_TARGET", str(STATE_DIR / "active_run_target.json")))
LAST_TERMINAL_RESULT = Path(os.environ.get("MUSIC_DOWNLOADER_LAST_TERMINAL_RESULT", str(STATE_DIR / "last_terminal_result.json")))
LAST_FAILED_REPLY = Path(os.environ.get("MUSIC_DOWNLOADER_LAST_FAILED_REPLY", str(STATE_DIR / "last_failed_reply.json")))
DISABLE = STATE_DIR / "DISABLE"
DISABLE_SIGNAL = STATE_DIR / "DISABLE_SIGNAL"
DISABLE_RUN = STATE_DIR / "DISABLE_RUN"
DROPOFF_MUSIC = Path("/mnt/dropoff/music")

REMOTE_ROOT = r"Z:\music"
REMOTE_QUEUE = rf"{REMOTE_ROOT}\manifests\download_queue.csv"
REMOTE_ADD = rf"{REMOTE_ROOT}\tools\add-download-queue.ps1"
REMOTE_SAFE_RUN = rf"{REMOTE_ROOT}\tools\safe-run-download-queue.ps1"
REMOTE_LOCK = rf"{REMOTE_ROOT}\manifests\download_queue.lock"

OWNER_SOURCE = "+15714430537"
OWNER_TARGET = "+17577530396"

TTL_SECONDS = 20 * 60
BROAD_DEFAULT_LIMIT = 30
BROAD_SEARCH_LIMIT = 50
MAX_PREVIEW_LINES = 10


ARTIST_ALIASES: list[tuple[str, str]] = [
    ("big bang", "BIGBANG"),
    ("bigbang", "BIGBANG"),
    ("g-dragon", "G-DRAGON"),
    ("gdragon", "G-DRAGON"),
    ("taeyang", "Taeyang"),
    ("iu", "IU"),
    ("bts", "BTS"),
    ("blackpink", "BLACKPINK"),
    ("twice", "TWICE"),
    ("2ne1", "2NE1"),
    ("wonder girls", "Wonder Girls"),
    ("girls generation", "Girls' Generation"),
    ("snsd", "Girls' Generation"),
    ("h.o.t", "H.O.T"),
    ("hot", "H.O.T"),
    ("s.e.s", "S.E.S"),
    ("ses", "S.E.S"),
    ("seo taiji", "Seo Taiji"),
]

VARIANT_WORDS = {
    "piano", "instrumental", "acoustic", "cover", "remix", "live",
    "karaoke", "version", "orchestra", "orchestral", "performance",
}

KPOP_CONTEXT_RE = re.compile(
    r"\b(k[- ]?pop|bts|blackpink|twice|newjeans|new jeans|aespa|ive|le sserafim|"
    r"lesserafim|stray kids|seventeen|enhypen|ateez|txt|tomorrow x together|nct|"
    r"lisa|jennie|rose|rosé|iu|gidle|g-idle|itzy|red velvet|exo|bigbang|"
    r"babymonster|illit|riize|zerobaseone|zb1|nmixx|kpop demon hunters)\b|[\uac00-\ud7af]",
    re.IGNORECASE,
)

MUSIC_COMMAND_RE = re.compile(
    r"^\s*(music\s+)?(?P<cmd>add|download|get|status|run|retry|pick|cancel|recent|failures|partials|last|alternatives)\b",
    re.IGNORECASE,
)

NATURAL_MUSIC_DOWNLOAD_RE = re.compile(
    r"\b(download|get|grab|queue|add)\b.+\b("
    r"song|songs|track|tracks|music|album|playlist|hit|hits|"
    r"kpop|k-pop|pop|rap|hip[- ]?hop|artist|artists|"
    r"latest|top|chart|charts|weekly|this week"
    r")\b",
    re.IGNORECASE,
)

BROAD_CHART_MUSIC_RE = re.compile(
    r"\b(download|get|grab|queue|add)\b.+\b("
    r"top|latest|popular|weekly|this week|chart|charts|hits"
    r")\b.*\b("
    r"kpop|k-pop|songs|music|hits|tracks"
    r")\b",
    re.IGNORECASE,
)

URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def clean_text(value: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|]", "", value or "")
    value = re.sub(r"\s+", " ", value).strip()
    return value[:180]


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{int(time.time() * 1000)}")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def redact_audit_details(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): redact_audit_details(v)
            for k, v in value.items()
            if str(k) not in {"request"}
        }
    if isinstance(value, list):
        return [redact_audit_details(v) for v in value]
    return value


def load_config() -> dict[str, Any]:
    data = load_json(CONFIG, {})
    dropoff_dir = str(data.get("dropoff_music_dir") or DROPOFF_MUSIC)
    return {
        "enabled": bool(data.get("enabled", True)),
        "allow_signal": bool(data.get("allow_signal", True)),
        "allow_run": bool(data.get("allow_run", True)),
        "ssh_host": str(data.get("ssh_host") or "zephyrus"),
        "default_broad_limit": int(data.get("default_broad_limit") or BROAD_DEFAULT_LIMIT),
        "broad_search_limit": int(data.get("broad_search_limit") or BROAD_SEARCH_LIMIT),
        "dropoff_music_dir": dropoff_dir,
    }


def kill_state() -> dict[str, Any]:
    cfg = load_config()
    return {
        **cfg,
        "enabled": cfg["enabled"] and not DISABLE.exists(),
        "allow_signal": cfg["allow_signal"] and not DISABLE_SIGNAL.exists(),
        "allow_run": cfg["allow_run"] and not DISABLE_RUN.exists(),
        "disable_file": str(DISABLE),
        "disable_signal_file": str(DISABLE_SIGNAL),
        "disable_run_file": str(DISABLE_RUN),
    }


def audit(action: str, *, text: str = "", result: str = "", details: dict[str, Any] | None = None) -> None:
    row = {
        "timestamp": now_iso(),
        "capability": "music_downloader",
        "action": action,
        "result": result,
        "request_sha256": sha256_text(text) if text else "",
        "details": redact_audit_details(details or {}),
    }
    append_jsonl(AUDIT, row)


def sanitize_diagnostic(value: Any, *, limit: int = 1200) -> str:
    text = str(value or "").replace("\x00", "")
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[-limit:]


def short_ytdlp_reason(output: Any) -> str:
    text = str(output or "")
    lines = [sanitize_diagnostic(line, limit=500) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return "yt-dlp produced no diagnostic output"
    priority_patterns = [
        r"does not pass filter",
        r"Unsupported URL",
        r"This video is unavailable",
        r"Video unavailable",
        r"Private video",
        r"Sign in to confirm",
        r"Requested format is not available",
        r"No video formats found",
        r"unable to download video data",
        r"HTTP Error \d+",
        r"ffmpeg.*error",
        r"postprocess.*error",
    ]
    for line in lines:
        match = re.search(r"\bERROR:\s*.*", line, re.IGNORECASE)
        if match:
            return sanitize_diagnostic(match.group(0), limit=240)
    for pattern in priority_patterns:
        for line in lines:
            if re.search(pattern, line, re.IGNORECASE):
                return sanitize_diagnostic(line, limit=240)
    useful = [
        line for line in lines
        if "yt-dlp version" not in line.lower()
        and "it is strongly recommended" not in line.lower()
        and "to suppress this warning" not in line.lower()
        and not is_ytdlp_progress_or_setup_line(line)
    ]
    if not useful:
        return "yt-dlp produced no final file"
    return sanitize_diagnostic((useful or lines)[-1], limit=240)


def is_ytdlp_progress_or_setup_line(line: str) -> bool:
    text = sanitize_diagnostic(line, limit=500).lower()
    if not text:
        return True
    progress_patterns = [
        r"^\[youtube\].*(extracting url|downloading webpage|downloading .*api json|downloading player|downloading m3u8|solving js)",
        r"^\[info\].*downloading \d+ format",
        r"^\[download\]\s+(destination:|\d+(?:\.\d+)?%|100%|has already been downloaded)",
        r"^\[extractaudio\]\s+destination:",
        r"^deleting original file ",
    ]
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in progress_patterns)


def is_generic_ytdlp_reason(reason: Any) -> bool:
    text = sanitize_diagnostic(reason, limit=500)
    if not text:
        return True
    return (
        text in {"yt-dlp produced no diagnostic output", "yt-dlp produced no final file"}
        or is_ytdlp_progress_or_setup_line(text)
    )


def runner_failure_reason(result: dict[str, Any] | None) -> str:
    if not isinstance(result, dict):
        return ""
    for key in ("stderr_full", "stderr", "stderr_tail"):
        reason = short_ytdlp_reason(result.get(key))
        if not is_generic_ytdlp_reason(reason):
            return reason
    return ""


def persist_terminal_result(result: dict[str, Any], *, text: str = "", terminal_status: str = "") -> dict[str, Any]:
    payload = {
        "timestamp": now_iso(),
        "terminal_status": terminal_status or str(result.get("terminal_status") or result.get("route_result") or ""),
        "route_result": result.get("route_result"),
        "status": result.get("status"),
        "answer_text": result.get("answer_text"),
        "request_sha256": sha256_text(text) if text else "",
        "batch_id": result.get("batch_id") or (result.get("export") or {}).get("batch_id"),
        "queue_ids": result.get("queue_ids") or [
            str(r.get("queue_id"))
            for r in ((result.get("export") or {}).get("rows") or [])
            if r.get("queue_id")
        ],
        "export": result.get("export"),
    }
    write_json(LAST_TERMINAL_RESULT, payload)
    return result


def format_last_terminal_result(payload: dict[str, Any] | None) -> str:
    if not isinstance(payload, dict):
        return "No terminal music result is recorded yet."
    answer = sanitize_diagnostic(payload.get("answer_text"), limit=1500)
    status = sanitize_diagnostic(payload.get("terminal_status") or payload.get("route_result"), limit=120)
    at = sanitize_diagnostic(payload.get("timestamp"), limit=80)
    return f"Last music result ({status}, {at}): {answer or 'no reply text recorded'}"


def format_last_status_suffix() -> str:
    payload = load_json(LAST_TERMINAL_RESULT, None)
    if not isinstance(payload, dict):
        return ""
    status = sanitize_diagnostic(payload.get("terminal_status") or payload.get("route_result"), limit=80)
    answer = sanitize_diagnostic(payload.get("answer_text"), limit=500)
    if not status and not answer:
        return ""
    return f"\nLast result: {status}. {answer}"


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def ps_json_expr(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False)
    encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')) | ConvertFrom-Json)"


def ps_text_expr(value: str) -> str:
    encoded = base64.b64encode(str(value).encode("utf-8")).decode("ascii")
    return f"[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))"


def encode_pwsh(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def run_ssh_pwsh(script: str, *, timeout: int = 45, ssh_host: str | None = None) -> subprocess.CompletedProcess[str]:
    host = ssh_host or load_config()["ssh_host"]
    return subprocess.run(
        ["ssh", host, "pwsh", "-NoLogo", "-NoProfile", "-EncodedCommand", encode_pwsh(script)],
        cwd=WORKSPACE,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def load_search_fixture(kind: str, key: str) -> list[dict[str, Any]] | None:
    fixture_path = os.environ.get("MUSIC_DOWNLOADER_SEARCH_FIXTURE", "").strip()
    if not fixture_path:
        return None
    data = load_json(Path(fixture_path), {})
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return None
    section = data.get(kind)
    if isinstance(section, list):
        return section
    if isinstance(section, dict):
        return section.get(key) or section.get("*")
    return None


@dataclass
class MusicCandidate:
    artist: str
    title: str
    request: str
    want_mp3: bool = True
    want_mp4: bool = False
    mp3_query: str = ""
    mp4_query: str = ""
    confidence: float = 0.0
    source: str = "deterministic"
    url: str = ""
    source_class: str = ""
    uploader: str = ""
    duration: int = 0
    skip_reason: str = ""

    def compact(self) -> dict[str, Any]:
        data = asdict(self)
        if data.get("url"):
            data["url"] = scrub_url(data["url"])
        return data


class ZephyMusicClient:
    def __init__(self, ssh_host: str | None = None) -> None:
        self.ssh_host = ssh_host or load_config()["ssh_host"]

    def _json(self, script: str, *, timeout: int = 45) -> Any:
        proc = run_ssh_pwsh(script, timeout=timeout, ssh_host=self.ssh_host)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "remote command failed")[-500:])
        raw = (proc.stdout or "").strip()
        return json.loads(raw) if raw else {}

    def status(self) -> dict[str, Any]:
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
$Lock = {ps_quote(REMOTE_LOCK)}
if (-not (Test-Path $Queue)) {{
  [pscustomobject]@{{ exists=$false; total=0; counts=@{{}}; failed=0; pending=0; running=0; lock=(Test-Path $Lock) }} | ConvertTo-Json -Depth 6
  exit
}}
$rows = @(Import-Csv $Queue)
$counts = @{{}}
foreach ($r in $rows) {{
  $k = "$($r.mp4_status)/$($r.mp3_status)"
  if (-not $counts.ContainsKey($k)) {{ $counts[$k] = 0 }}
  $counts[$k] += 1
}}
$failed = @($rows | Where-Object {{ $_.mp4_status -eq 'failed' -or $_.mp3_status -eq 'failed' }}).Count
$pending = @($rows | Where-Object {{ $_.mp4_status -eq 'pending' -or $_.mp3_status -eq 'pending' }}).Count
$running = @($rows | Where-Object {{ $_.mp4_status -eq 'running' -or $_.mp3_status -eq 'running' }}).Count
[pscustomobject]@{{ exists=$true; total=$rows.Count; counts=$counts; failed=$failed; pending=$pending; running=$running; lock=(Test-Path $Lock) }} | ConvertTo-Json -Depth 6
"""
        return self._json(script)

    def rows(self, mode: str, limit: int = 10) -> list[dict[str, Any]]:
        where = {
            "recent": "$true",
            "failures": "$_.mp4_status -eq 'failed' -or $_.mp3_status -eq 'failed'",
            "partials": "($_.mp4_status -ne $_.mp3_status) -or ($_.mp4_status -eq 'skipped' -and $_.mp3_status -eq 'done') -or ($_.mp4_status -eq 'done' -and $_.mp3_status -eq 'skipped')",
        }[mode]
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
if (-not (Test-Path $Queue)) {{ @() | ConvertTo-Json -Depth 6; exit }}
$rows = @(Import-Csv $Queue | Where-Object {{ {where} }} | Sort-Object created_at -Descending | Select-Object -First {int(limit)})
$rows | Select-Object queue_id,created_at,request,artist,title,year,want_mp4,want_mp3,mp4_status,mp3_status,mp4_path,mp3_path,mp4_query,mp3_query,error | ConvertTo-Json -Depth 6
"""
        data = self._json(script)
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []

    def enqueue(self, c: MusicCandidate, *, priority: int = 50) -> dict[str, Any]:
        payload = {
            "artist": c.artist,
            "title": c.title,
            "request": c.request,
            "priority": priority,
            "want_mp3": c.want_mp3,
            "want_mp4": c.want_mp4,
            "mp3_query": c.mp3_query,
            "mp4_query": c.mp4_query,
        }
        script = rf"""
$p = {ps_quote(json.dumps(payload))} | ConvertFrom-Json
& {ps_quote(REMOTE_ADD)} `
  -Artist $p.artist `
  -Title $p.title `
  -Request $p.request `
  -Priority ([int]$p.priority) `
  -WantMp3 ([bool]$p.want_mp3) `
  -WantMp4 ([bool]$p.want_mp4) `
  -Mp3Query $p.mp3_query `
  -Mp4Query $p.mp4_query
"""
        proc = run_ssh_pwsh(script, timeout=45, ssh_host=self.ssh_host)
        return {"returncode": proc.returncode, "stdout": (proc.stdout or "").strip(), "stderr": (proc.stderr or "").strip()}

    def latest_rows(self, candidates: list[MusicCandidate], *, request: str = "") -> list[dict[str, Any]]:
        pairs = [{"artist": c.artist, "title": c.title, "mp3_query": c.mp3_query, "mp4_query": c.mp4_query, "url": c.url} for c in candidates]
        if not pairs:
            return []
        request_filter = clean_text(request)
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
if (-not (Test-Path $Queue)) {{ @() | ConvertTo-Json -Depth 6; exit }}
$pairs = {ps_json_expr(pairs)}
$request = {ps_text_expr(request_filter)}
$rows = @(Import-Csv $Queue)
$out = @()
foreach ($p in $pairs) {{
  $matches = @($rows | Where-Object {{
    (
      ($_.artist -eq $p.artist -and $_.title -eq $p.title) -or
      (($p.mp3_query -ne '') -and ($_.mp3_query -eq $p.mp3_query)) -or
      (($p.mp4_query -ne '') -and ($_.mp4_query -eq $p.mp4_query)) -or
      (($p.url -ne '') -and (($_.mp3_query -eq $p.url) -or ($_.mp4_query -eq $p.url)))
    ) -and
    (($request -eq '') -or ($_.request -eq $request))
  }} | Sort-Object created_at -Descending | Select-Object -First 1)
  foreach ($m in $matches) {{
    $out += [pscustomobject]@{{
      queue_id=$m.queue_id; created_at=$m.created_at; request=$m.request;
      artist=$m.artist; title=$m.title; want_mp4=$m.want_mp4; want_mp3=$m.want_mp3;
      mp4_status=$m.mp4_status; mp3_status=$m.mp3_status;
      mp4_path=$m.mp4_path; mp3_path=$m.mp3_path;
      mp4_query=$m.mp4_query; mp3_query=$m.mp3_query; error=$m.error;
      source_class=$m.source_class; broadcast_audio_authorized=$m.broadcast_audio_authorized
    }}
  }}
}}
$out | ConvertTo-Json -Depth 6
"""
        data = self._json(script)
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []

    def run_safe(self) -> dict[str, Any]:
        script = rf"& {ps_quote(REMOTE_SAFE_RUN)}"
        proc = run_ssh_pwsh(script, timeout=900, ssh_host=self.ssh_host)
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        return {
            "returncode": proc.returncode,
            "stdout": sanitize_diagnostic(stdout, limit=1000),
            "stderr": sanitize_diagnostic(stderr, limit=1000),
            "stdout_full": sanitize_diagnostic(stdout, limit=20000),
            "stderr_full": sanitize_diagnostic(stderr, limit=20000),
            "stdout_tail": sanitize_diagnostic(stdout, limit=4000),
            "stderr_tail": sanitize_diagnostic(stderr, limit=4000),
            "decode_warning": "\ufffd" in stdout or "\ufffd" in stderr,
        }

    def diagnose_download_query(self, kind: str, query: str, *, trusted_broadcast: bool = False) -> dict[str, Any]:
        kind = "mp4" if kind == "mp4" else "mp3"
        query = str(query or "").replace("\x00", "").strip()[:1000]
        if not query:
            return {"returncode": None, "reason": f"{kind}: missing query/url", "output": ""}
        if kind == "mp3":
            if trusted_broadcast:
                match_filter = "!is_live & duration >= 135 & duration <= 330"
                reject_title = "concert|fancam|remix|reaction|cover|dance practice|mv|music video"
            else:
                match_filter = "!is_live & duration >= 180 & duration <= 330"
                reject_title = "stage|concert|fancam|remix|reaction|cover|dance practice|performance|mv|music video"
        else:
            match_filter = "!is_live & duration >= 120 & duration <= 600"
            reject_title = "stage|concert|fancam|remix|reaction|cover|dance practice|performance"
        script = rf"""
$ErrorActionPreference = 'Continue'
function Resolve-YtdlpTarget($query) {{
  $q = "$query".Trim()
  if ($q -match '^https?://') {{ return $q }}
  return "ytsearch1:$q"
}}
$target = {ps_text_expr(query)}
$lines = @(& yt-dlp --simulate --no-playlist --no-update --match-filter {ps_quote(match_filter)} --reject-title {ps_quote(reject_title)} (Resolve-YtdlpTarget $target) 2>&1)
$code = $LASTEXITCODE
[pscustomobject]@{{ returncode=$code; output=($lines | Select-Object -Last 80) -join "`n" }} | ConvertTo-Json -Depth 4
"""
        try:
            data = self._json(script, timeout=90)
        except Exception as exc:
            reason = sanitize_diagnostic(str(exc), limit=220)
            return {"returncode": None, "reason": reason or "yt-dlp diagnostic probe failed", "output": ""}
        output = str(data.get("output") or "") if isinstance(data, dict) else ""
        return {
            "returncode": data.get("returncode") if isinstance(data, dict) else None,
            "reason": short_ytdlp_reason(output),
            "output": sanitize_diagnostic(output, limit=1200),
        }

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        query = clean_text(query)
        if not query:
            return []
        fixture = load_search_fixture("search", query)
        if fixture is not None:
            return fixture[:limit]
        script = rf"""
$ErrorActionPreference = 'SilentlyContinue'
yt-dlp --dump-json --flat-playlist --playlist-end {int(limit)} {ps_quote("ytsearch" + str(int(limit)) + ":" + query)}
"""
        proc = run_ssh_pwsh(script, timeout=35, ssh_host=self.ssh_host)
        if proc.returncode != 0:
            return []
        out: list[dict[str, Any]] = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            out.append(item)
        return out

    def playlist_entries(self, url: str, limit: int = 100) -> list[dict[str, Any]]:
        safe_url = scrub_url(url) or url
        fixture = load_search_fixture("playlist", safe_url)
        if fixture is not None:
            return fixture[:limit]
        script = rf"""
$ErrorActionPreference = 'SilentlyContinue'
yt-dlp --dump-json --flat-playlist --playlist-end {int(limit)} {ps_quote(safe_url)}
"""
        proc = run_ssh_pwsh(script, timeout=50, ssh_host=self.ssh_host)
        if proc.returncode != 0:
            return []
        out: list[dict[str, Any]] = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            out.append(item)
        return out

    def metadata(self, url: str) -> dict[str, Any]:
        script = rf"yt-dlp --dump-single-json --no-playlist {ps_quote(url)}"
        proc = run_ssh_pwsh(script, timeout=40, ssh_host=self.ssh_host)
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            return {}
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            return {}

    def rows_by_queue_ids(self, queue_ids: list[str]) -> list[dict[str, Any]]:
        ids = [clean_text(str(q)) for q in queue_ids if clean_text(str(q))]
        if not ids:
            return []
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
if (-not (Test-Path $Queue)) {{ @() | ConvertTo-Json -Depth 6; exit }}
$ids = @({", ".join(ps_quote(i) for i in ids)})
$rows = @(Import-Csv $Queue)
$out = @()
foreach ($id in $ids) {{
  $matches = @($rows | Where-Object {{ $_.queue_id -eq $id }} | Select-Object -First 1)
  foreach ($m in $matches) {{
    $out += [pscustomobject]@{{
      queue_id=$m.queue_id; created_at=$m.created_at; request=$m.request;
      artist=$m.artist; title=$m.title; want_mp4=$m.want_mp4; want_mp3=$m.want_mp3;
      mp4_status=$m.mp4_status; mp3_status=$m.mp3_status;
      mp4_path=$m.mp4_path; mp3_path=$m.mp3_path;
      mp4_query=$m.mp4_query; mp3_query=$m.mp3_query; error=$m.error
    }}
  }}
}}
$out | ConvertTo-Json -Depth 6
"""
        data = self._json(script)
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []

    def retry_queue_id(self, queue_id: str) -> dict[str, Any]:
        queue_id = clean_text(queue_id)
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
$QueueId = {ps_quote(queue_id)}
if (-not (Test-Path $Queue)) {{
  [pscustomobject]@{{ ok=$false; reason="queue_missing"; row=$null }} | ConvertTo-Json -Depth 6
  exit
}}
$rows = @(Import-Csv $Queue)
$row = $rows | Where-Object {{ $_.queue_id -eq $QueueId }} | Select-Object -First 1
if (-not $row) {{
  [pscustomobject]@{{ ok=$false; reason="row_not_found"; row=$null }} | ConvertTo-Json -Depth 6
  exit
}}
if (($row.mp3_status -eq "done") -or ($row.mp4_status -eq "done")) {{
  [pscustomobject]@{{ ok=$false; reason="already_done"; row=$row }} | ConvertTo-Json -Depth 6
  exit
}}
$changed = $false
if ($row.want_mp3 -eq "true") {{
  $row.mp3_status = "pending"
  $row.mp3_path = ""
  $changed = $true
}}
if ($row.want_mp4 -eq "true") {{
  $row.mp4_status = "pending"
  $row.mp4_path = ""
  $changed = $true
}}
$row.error = ""
if ($changed) {{
  $rows | Export-Csv -Path $Queue -NoTypeInformation -Encoding UTF8
}}
$reason = if ($changed) {{ "reset" }} else {{ "nothing_to_retry" }}
[pscustomobject]@{{ ok=$changed; reason=$reason; row=$row }} | ConvertTo-Json -Depth 6
"""
        data = self._json(script)
        return data if isinstance(data, dict) else {"ok": False, "reason": "bad_retry_response", "row": None}

    def remote_file_size(self, remote_path: str) -> int:
        script = rf"""
$Path = {ps_quote(remote_path)}
if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {{ Write-Output "-1"; exit }}
Write-Output ([System.IO.FileInfo]$Path).Length
"""
        proc = run_ssh_pwsh(script, timeout=30, ssh_host=self.ssh_host)
        if proc.returncode != 0:
            return -1
        try:
            return int(str(proc.stdout or "").strip())
        except ValueError:
            return -1

    def remote_queue_file_size(self, queue_id: str, kind: str) -> int:
        field = "mp4_path" if kind == "mp4" else "mp3_path"
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
$QueueId = {ps_quote(queue_id)}
$Field = {ps_quote(field)}
$row = @(Import-Csv $Queue | Where-Object {{ $_.queue_id -eq $QueueId }} | Select-Object -First 1)
if (-not $row) {{ Write-Output "-1"; exit }}
$Path = [string]$row.$Field
if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {{ Write-Output "-1"; exit }}
Write-Output ([System.IO.FileInfo]$Path).Length
"""
        proc = run_ssh_pwsh(script, timeout=30, ssh_host=self.ssh_host)
        if proc.returncode != 0:
            return -1
        try:
            return int(str(proc.stdout or "").strip())
        except ValueError:
            return -1

    def copy_remote_file(self, remote_path: str, dest: Path) -> dict[str, Any]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        script = rf"""
$Path = {ps_quote(remote_path)}
if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {{
  [Console]::Error.WriteLine("missing_remote_file")
  exit 3
}}
$bytes = [System.IO.File]::ReadAllBytes($Path)
[Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)
"""
        with dest.open("wb") as fh:
            proc = subprocess.run(
                ["ssh", self.ssh_host, "pwsh", "-NoLogo", "-NoProfile", "-EncodedCommand", encode_pwsh(script)],
                cwd=WORKSPACE,
                stdout=fh,
                stderr=subprocess.PIPE,
                timeout=240,
                check=False,
            )
        if proc.returncode != 0:
            try:
                dest.unlink()
            except FileNotFoundError:
                pass
        return {
            "returncode": proc.returncode,
            "stderr": (proc.stderr or b"").decode("utf-8", errors="replace")[-500:],
        }

    def copy_remote_queue_file(self, queue_id: str, kind: str, dest: Path) -> dict[str, Any]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        field = "mp4_path" if kind == "mp4" else "mp3_path"
        script = rf"""
$Queue = {ps_quote(REMOTE_QUEUE)}
$QueueId = {ps_quote(queue_id)}
$Field = {ps_quote(field)}
$row = @(Import-Csv $Queue | Where-Object {{ $_.queue_id -eq $QueueId }} | Select-Object -First 1)
if (-not $row) {{
  [Console]::Error.WriteLine("missing_queue_row")
  exit 4
}}
$Path = [string]$row.$Field
if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {{
  [Console]::Error.WriteLine("missing_remote_file")
  exit 3
}}
$bytes = [System.IO.File]::ReadAllBytes($Path)
[Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)
"""
        with dest.open("wb") as fh:
            proc = subprocess.run(
                ["ssh", self.ssh_host, "pwsh", "-NoLogo", "-NoProfile", "-EncodedCommand", encode_pwsh(script)],
                cwd=WORKSPACE,
                stdout=fh,
                stderr=subprocess.PIPE,
                timeout=240,
                check=False,
            )
        if proc.returncode != 0:
            try:
                dest.unlink()
            except FileNotFoundError:
                pass
        return {
            "returncode": proc.returncode,
            "stderr": (proc.stderr or b"").decode("utf-8", errors="replace")[-500:],
        }


def scrub_url(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme:
        return ""
    if parsed.netloc.endswith("youtube.com") or parsed.netloc.endswith("youtu.be"):
        if parsed.netloc.endswith("youtu.be"):
            return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        video_id = ""
        for part in parsed.query.split("&"):
            if part.startswith("v="):
                video_id = part.split("=", 1)[1]
                break
        return f"{parsed.scheme}://{parsed.netloc}/watch?v={video_id}" if video_id else f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def strip_music_prefix(text: str) -> tuple[str, str]:
    raw = text.strip()
    low = raw.lower()
    if low.startswith("music "):
        rest = raw[6:].strip()
        m = re.match(r"^(add|download|get)\b\s*(.*)$", rest, re.IGNORECASE)
        if m:
            return "add", m.group(2).strip()
        m = re.match(r"^(status|run|retry|cancel|recent|failures|partials|last|alternatives)\b\s*(.*)$", rest, re.IGNORECASE)
        if m:
            return m.group(1).lower(), m.group(2).strip()
        m = re.match(r"^pick\s+(\d+)\b", rest, re.IGNORECASE)
        if m:
            return "pick", m.group(1)
        return "add", rest
    m = re.match(r"^(download|get|add)\b\s*(.*)$", raw, re.IGNORECASE)
    if m:
        return "add", m.group(2).strip()

    m = re.search(r"\b(download|get|grab|queue|add)\b\s+(.+)$", raw, re.IGNORECASE)
    if m and (NATURAL_MUSIC_DOWNLOAD_RE.search(raw) or BROAD_CHART_MUSIC_RE.search(raw)):
        return "add", m.group(2).strip()

    return "unknown", raw


def looks_like_music_request(text: str) -> bool:
    raw = text.strip()
    if not raw:
        return False
    if is_authorization_followup_text(raw):
        return True
    if has_pending_followup(raw):
        return True
    if raw.lower().startswith("music "):
        return True
    m = re.match(r"^(download|get|add)\b\s+(.+)$", raw, re.IGNORECASE)
    if not m:
        if NATURAL_MUSIC_DOWNLOAD_RE.search(raw) or BROAD_CHART_MUSIC_RE.search(raw):
            low = raw.lower()
            if re.search(r"\b(private|document|doc|pdf|receipt|bill|statement|file|folder|repo|backup)\b", low):
                return False
            return True
        return False
    rest = m.group(2).strip().lower()
    if re.search(r"\b(private|document|doc|pdf|receipt|bill|statement|file|folder|repo|backup)\b", rest):
        return False
    if any(alias == rest or rest.startswith(alias + " ") for alias, _ in ARTIST_ALIASES):
        return True
    if "canon" in rest or "cannon" in rest:
        return True
    if re.search(r"\b(song|music|lyrics|mv|mp3|mp4|piano|instrumental|cover|remix|live|audio|video)\b", rest):
        return True
    return m.group(1).lower() in {"download", "get"}


def parse_wants(text: str) -> tuple[bool, bool]:
    low = text.lower()
    want_mp3 = True
    want_mp4 = False
    if re.search(r"\b(mp3\s*(and|&|\+)\s*mp4|audio\s*(and|&|\+)\s*video|both audio and video)\b", low):
        return True, True
    if re.search(r"\b(mp3 only|audio only|song only|no video|without video)\b", low):
        want_mp4 = False
        want_mp3 = True
    if re.search(r"\b(mp4 only|video only|mv only|music video only|no audio|no mp3)\b", low):
        want_mp3 = False
        want_mp4 = True
    elif re.search(r"\b(mp4|video download|download video|music video)\b", low):
        want_mp4 = True
    return want_mp3, want_mp4


def wants_broad_playlist(text: str) -> bool:
    low = text.lower()
    return bool(
        BROAD_CHART_MUSIC_RE.search(text)
        or re.search(r"\b(top|latest|popular|weekly|this week)\b.*\b(kpop|k-pop|hits?|songs?|tracks?)\b", low)
        or re.search(r"\bplaylist\b", low)
    )


def extract_limit(text: str, *, default: int | None = None) -> int | None:
    low = text.lower()
    if re.search(r"\ball\b", low):
        return None
    m = re.search(r"\btop\s+(\d{1,3})\b", low) or re.search(r"\b(\d{1,3})\s+(?:songs?|tracks?|hits?)\b", low)
    if m:
        return max(1, min(int(m.group(1)), 100))
    return default


def source_permissions(text: str) -> dict[str, bool]:
    low = text.lower()
    return {
        "allow_mv": bool(re.search(r"\b(mv ok|mvs ok|music video ok|video ok|official mv|official video|music video)\b", low)),
        "allow_broadcast": bool(re.search(r"\b(broadcast ok|performance ok|live ok|stage ok|music show ok|mbc ok|sbs ok|kbs ok)\b", low)),
    }


def is_playlist_request(text: str) -> bool:
    return bool(re.search(r"\bplaylist\b", text, re.IGNORECASE) or any(is_playlist_url(u) for u in URL_RE.findall(text)))


def is_playlist_url(url: str) -> bool:
    parsed = urlparse(url)
    return bool("list=" in parsed.query or "/playlist" in parsed.path.lower())


def normalize_duration(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def primary_artist_hint(title: str) -> str:
    title = clean_text(title)
    m = re.match(r"^(.+?)\s+-\s+.+$", title)
    if m:
        return clean_text(m.group(1))
    m = re.match(r"^([A-Za-z0-9가-힣.'& ]{2,40})\s+['\"‘’“”(\[]", title)
    if m:
        return clean_text(m.group(1))
    words = re.findall(r"[A-Za-z0-9가-힣]+", title)
    return clean_text(words[0]) if words else ""


def uploader_matches_artist(title: str, uploader: str) -> bool:
    artist = primary_artist_hint(title).lower()
    uploader_low = uploader.lower()
    if not artist or not uploader_low:
        return False
    artist_tokens = [t for t in re.findall(r"[a-z0-9가-힣]+", artist) if len(t) > 1]
    if not artist_tokens:
        return False
    return any(t in uploader_low for t in artist_tokens)


def trusted_broadcast_source(text: str) -> bool:
    low = text.lower()
    return bool(re.search(r"sbs|mbc|kbs|inkigayo|music\s*bank|show!?\s*music\s*core|musiccore|m\s*countdown|studio\s*choom", low))


def source_class_for_item(item: dict[str, Any]) -> tuple[str, str, int]:
    title = str(item.get("title") or "")
    uploader = str(item.get("uploader") or item.get("channel") or "")
    low = f"{title} {uploader}".lower()
    uploader_low = uploader.lower().strip()
    is_topic = uploader_low.endswith(" - topic") or uploader_low.endswith(" topic") or uploader_low == "topic"
    artist_uploader = uploader_matches_artist(title, uploader)
    is_official_uploader = is_topic or (bool(re.search(r"\bofficial\b", uploader_low)) and artist_uploader)
    duration = normalize_duration(item.get("duration"))
    if item.get("_type") == "playlist" or (not duration and re.search(r"\bplaylist\b", low)):
        return "playlist_container", "playlist container; inspect entries instead", -80
    if duration and duration < 90:
        return "short_or_clip", "too short for a full song", -100
    if re.search(r"\b(shorts?|snippet|preview|teaser|trailer|clip|sample)\b", low):
        return "short_or_clip", "short/snippet/preview", -100
    if duration and duration > 600:
        return "compilation_or_mix", "too long; likely mix or compilation", -95
    if re.search(r"\b(most viewed|ranking|chart|charts)\b", low):
        return "compilation_or_mix", "chart/ranking video is not an individual song", -95
    if re.search(r"\b(top|best)\b.*\b(k[- ]?pop|hits?|songs?|tracks?)\b", low):
        return "compilation_or_mix", "top-hits list video is not an individual song", -95
    if re.search(r"\b(nonstop|no stop|mix|compilation|top\s+\d+|hour|hours|full album|mega mix|megamix)\b", low):
        return "compilation_or_mix", "mix/compilation is not a single clean track", -95
    if re.search(r"\b(dance practice|dance version|choreography|relay dance|concert|fancam|reaction|cover)\b", low):
        return "blocked_visual_performance", "dance/concert/fancam/cover/reaction sources are blocked for MP3", -90
    if trusted_broadcast_source(low) or re.search(r"\b(broadcast|stage|performance)\b", low):
        if trusted_broadcast_source(low) or artist_uploader or is_official_uploader:
            return "broadcast_live", "trusted broadcast/stage source needs broadcast ok", 10
        return "fan_or_untrusted_upload", "untrusted stage/performance source is blocked for MP3", -90
    if is_topic:
        return "topic_track", "topic track", 95
    if re.search(r"\b(official audio|audio track|provided to youtube|auto-generated)\b", low) and (is_official_uploader or artist_uploader):
        return "clean_release_audio", "clean released audio", 100
    if re.search(r"\b(official lyric|official lyrics)\b", low) or (is_official_uploader and re.search(r"\b(lyric video|lyrics video|lyrics)\b", low)):
        return "official_lyric_audio", "official lyric/audio upload", 85
    if re.search(r"\b(official mv|official m/v|music video|official video|mv\b|m/v)\b", low):
        return "official_mv", "official MV needs MV ok", 40
    if re.search(r"\b(album|single|provided by|release)\b", low) and (is_topic or artist_uploader):
        return "album_or_single_track", "album/single track", 90
    if duration and 110 <= duration <= 420 and re.search(r"\s-\s", title) and artist_uploader:
        return "album_or_single_track", "individual full-song result", 70
    return "fan_or_untrusted_upload", "not clearly an official clean full-song source", -40


def candidate_allowed(source_class: str, permissions: dict[str, bool]) -> tuple[bool, str]:
    if source_class in {"clean_release_audio", "topic_track", "album_or_single_track", "official_lyric_audio"}:
        return True, ""
    if source_class == "official_mv":
        return bool(permissions.get("allow_mv")), "MV source requires `MV ok`."
    if source_class == "broadcast_live":
        return bool(permissions.get("allow_broadcast")), "Broadcast/stage/performance source requires `broadcast ok`."
    return False, {
        "playlist_container": "Playlist containers are inspected; the container itself is not queued.",
        "short_or_clip": "Rejected short/snippet/preview.",
        "compilation_or_mix": "Rejected long compilation/mix.",
        "blocked_visual_performance": "Rejected dance/concert/fancam/cover/reaction source.",
        "fan_or_untrusted_upload": "Rejected untrusted/non-official source.",
    }.get(source_class, "Rejected by source policy.")


def matches_request_context(request: str, item: dict[str, Any]) -> tuple[bool, str]:
    if not re.search(r"\bk[- ]?pop\b", request, re.IGNORECASE):
        return True, ""
    haystack = f"{item.get('title') or ''} {item.get('uploader') or item.get('channel') or ''}"
    if KPOP_CONTEXT_RE.search(haystack):
        return True, ""
    return False, "not clearly a K-pop source"


def item_url(item: dict[str, Any]) -> str:
    url = str(item.get("webpage_url") or item.get("url") or "")
    if url and re.match(r"^[A-Za-z0-9_-]{8,}$", url) and not url.startswith("http"):
        return f"https://www.youtube.com/watch?v={url}"
    return scrub_url(url)


def candidate_from_item(item: dict[str, Any], request: str, *, source: str, source_class: str, score: float) -> MusicCandidate:
    raw_title = clean_text(str(item.get("title") or ""))
    uploader = clean_text(str(item.get("uploader") or item.get("channel") or ""))
    artist, title = parse_result_title(raw_title, uploader)
    want_mp3, want_mp4 = parse_wants(request)
    url = item_url(item)
    query = url or clean_text(f"{artist} {title}")
    return MusicCandidate(
        artist=artist,
        title=title,
        request=clean_text(request),
        want_mp3=want_mp3,
        want_mp4=want_mp4,
        mp3_query=query,
        mp4_query=query if want_mp4 else "",
        confidence=max(0.0, min(1.0, score / 100.0)),
        source=source,
        url=url,
        source_class=source_class,
        uploader=uploader,
        duration=normalize_duration(item.get("duration")),
    )


def sort_candidates(candidates: list[MusicCandidate]) -> list[MusicCandidate]:
    class_rank = {
        "clean_release_audio": 0,
        "topic_track": 1,
        "album_or_single_track": 2,
        "official_lyric_audio": 3,
        "official_mv": 4,
        "broadcast_live": 5,
        "performance_or_dance": 6,
    }
    return sorted(candidates, key=lambda c: (class_rank.get(c.source_class, 99), -c.confidence, c.artist.lower(), c.title.lower()))


def dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = item_url(item) or clean_text(str(item.get("title") or "")).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def classify_preview_items(items: list[dict[str, Any]], request: str, *, source: str, permissions: dict[str, bool]) -> tuple[list[MusicCandidate], list[dict[str, Any]]]:
    allowed_candidates: list[MusicCandidate] = []
    accepted: list[MusicCandidate] = []
    skipped: list[dict[str, Any]] = []
    for item in dedupe_items(items):
        source_class, class_reason, class_score = source_class_for_item(item)
        c = candidate_from_item(item, request, source=source, source_class=source_class, score=class_score)
        allowed, skip_reason = candidate_allowed(source_class, permissions)
        context_ok, context_reason = matches_request_context(request, item)
        if allowed and not context_ok:
            allowed = False
            skip_reason = context_reason
        if allowed:
            allowed_candidates.append(c)
        else:
            skipped.append({
                "title": clean_text(str(item.get("title") or c.title)),
                "uploader": c.uploader,
                "source_class": source_class,
                "reason": skip_reason or class_reason or "duplicate or lower-ranked source",
                "url": c.url,
                "duration": c.duration,
            })
    seen_tracks: set[tuple[str, str]] = set()
    for c in sort_candidates(allowed_candidates):
        track_key = (c.artist.lower(), c.title.lower())
        if track_key in seen_tracks:
            skipped.append({
                "title": clean_text(f"{c.artist} - {c.title}"),
                "uploader": c.uploader,
                "source_class": c.source_class,
                "reason": "duplicate lower-ranked source",
                "url": c.url,
                "duration": c.duration,
            })
            continue
        seen_tracks.add(track_key)
        accepted.append(c)
    return sort_candidates(accepted), skipped


def broad_search_queries(text: str) -> list[str]:
    low = text.lower()
    genre = "K-pop" if re.search(r"\bk[- ]?pop\b", low) else "music"
    year = time.strftime("%Y")
    if "this week" in low or "weekly" in low:
        return [
            f"{genre} weekly chart top songs {year} official audio",
            f"{genre} latest hits official audio",
        ]
    return [
        f"{genre} top songs {year} official audio",
        f"{genre} top hits lyric audio",
    ]


def build_preview_from_items(text: str, items: list[dict[str, Any]], *, source: str, default_limit: int | None) -> dict[str, Any]:
    permissions = source_permissions(text)
    accepted, skipped = classify_preview_items(items, text, source=source, permissions=permissions)
    explicit_limit = extract_limit(text, default=default_limit)
    selection_limit = len(accepted) if explicit_limit is None else explicit_limit
    slug = export_slug_for_request(text, accepted, source=source)
    return {
        "type": "preview",
        "created_at": now_iso(),
        "expires_at": int(time.time()) + TTL_SECONDS,
        "request_sha256": sha256_text(text),
        "request": clean_text(text),
        "source": source,
        "allow_mv": permissions["allow_mv"],
        "allow_broadcast": permissions["allow_broadcast"],
        "default_limit": selection_limit,
        "accepted": [asdict(c) for c in accepted],
        "skipped": skipped,
        "export_slug": slug,
    }


def build_broad_preview(text: str, client: ZephyMusicClient) -> dict[str, Any]:
    cfg = load_config()
    limit = extract_limit(text, default=int(cfg["default_broad_limit"]))
    search_limit = int(cfg["broad_search_limit"]) if limit is None else max(int(cfg["broad_search_limit"]), limit)
    items: list[dict[str, Any]] = []
    for query in broad_search_queries(text):
        items.extend(client.search(query, limit=min(search_limit, 50)))
        if len(dedupe_items(items)) >= search_limit:
            break
    return build_preview_from_items(text, dedupe_items(items)[:search_limit], source="broad_search", default_limit=limit)


def build_playlist_preview(text: str, client: ZephyMusicClient) -> tuple[dict[str, Any] | None, str]:
    urls = URL_RE.findall(text)
    if not urls:
        return None, "Send the playlist link and I’ll inspect the individual tracks first."
    url = scrub_url(urls[0])
    cfg = load_config()
    limit = extract_limit(text, default=None)
    inspect_limit = int(cfg["broad_search_limit"]) if limit is None else max(limit, int(cfg["broad_search_limit"]))
    items = client.playlist_entries(url, limit=min(inspect_limit, 100))
    if not items:
        return None, "I could not inspect that playlist safely. Send individual songs or a different playlist link."
    return build_preview_from_items(text, items, source="playlist", default_limit=limit or int(cfg["default_broad_limit"])), ""


def has_variant(text: str) -> bool:
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    return bool(words & VARIANT_WORDS)


def trim_noise(text: str) -> str:
    text = URL_RE.sub("", text)
    text = re.sub(r"\b(mp3 only|audio only|song only|no video|without video|mp4 only|video only|mv only|music video only|no audio|no mp3)\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" -:/")
    return text.strip()


def split_artist_title(text: str) -> tuple[str, str] | None:
    s = trim_noise(text)
    by = re.match(r"^(?P<title>.+?)\s+by\s+(?P<artist>.+)$", s, re.IGNORECASE)
    if by:
        return clean_text(by.group("artist")), clean_text(by.group("title"))
    delim = re.match(r"^(?P<artist>.+?)\s*(?:-|/|:)\s*(?P<title>.+)$", s)
    if delim:
        return clean_text(delim.group("artist")), clean_text(delim.group("title"))
    low = s.lower()
    for alias, canonical in sorted(ARTIST_ALIASES, key=lambda x: len(x[0]), reverse=True):
        if low == alias:
            return None
        if low.startswith(alias + " "):
            return canonical, clean_text(s[len(alias):])
    return None


def known_title_candidate(text: str, request: str) -> MusicCandidate | None:
    low = text.lower()
    want_mp3, want_mp4 = parse_wants(request)
    if "canon" in low or "cannon" in low:
        title = "Canon in D"
        if "piano" in low:
            title = "Canon in D piano version"
        query = clean_text(f"Pachelbel {title}")
        return MusicCandidate(
            artist="Pachelbel",
            title=title,
            request=clean_text(request),
            want_mp3=want_mp3,
            want_mp4=want_mp4,
            mp3_query=query,
            mp4_query=query if want_mp4 else "",
            confidence=0.86,
            source="known_title",
        )
    return None


def candidate_from_metadata(url: str, meta: dict[str, Any], request: str, *, source_class: str = "") -> MusicCandidate:
    title_raw = clean_text(str(meta.get("title") or "Linked music request"))
    uploader = clean_text(str(meta.get("uploader") or meta.get("channel") or "Linked Music"))
    artist, title = parse_result_title(title_raw, uploader)
    want_mp3, want_mp4 = parse_wants(request)
    safe_url = scrub_url(url)
    return MusicCandidate(
        artist=artist or uploader or "Linked Music",
        title=title or title_raw or "Linked music request",
        request=clean_text(request),
        want_mp3=want_mp3,
        want_mp4=want_mp4,
        mp3_query=safe_url,
        mp4_query=safe_url if want_mp4 else "",
        confidence=0.92 if meta else 0.82,
        source="direct_link",
        url=safe_url,
        source_class=source_class,
        uploader=uploader,
        duration=normalize_duration(meta.get("duration")),
    )


def parse_result_title(title: str, uploader: str = "") -> tuple[str, str]:
    t = re.sub(r"\[[^\]]+\]|\([^\)]*(official|mv|music video|lyrics?|audio|hd|4k)[^\)]*\)", "", title, flags=re.IGNORECASE)
    t = re.sub(r"\s+", " ", t).strip(" -")
    m = re.match(r"^(.+?)\s+-\s+(.+)$", t)
    if m:
        return clean_text(m.group(1)), clean_text(m.group(2))
    return clean_text(uploader or "Unknown Artist"), clean_text(t)


def score_candidate(query: str, title: str) -> float:
    q_terms = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1}
    t_terms = {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 1}
    if not q_terms:
        return 0.0
    return len(q_terms & t_terms) / max(len(q_terms), 1)


def candidates_from_search(query: str, items: list[dict[str, Any]], request: str) -> list[MusicCandidate]:
    accepted, _ = classify_preview_items(items, request, source="ytsearch", permissions=source_permissions(request))
    return accepted[:5]


def audio_alternative_queries(text: str) -> list[str]:
    cleaned = trim_noise(text)
    if not cleaned:
        return []
    return [
        clean_text(f"{cleaned} official audio"),
        clean_text(f"{cleaned} topic"),
        clean_text(f"{cleaned} lyrics audio"),
    ]


def audio_safe_candidates_for_query(text: str, client: ZephyMusicClient, *, limit: int = 10) -> tuple[list[MusicCandidate], list[dict[str, Any]]]:
    items: list[dict[str, Any]] = []
    for query in [trim_noise(text), *audio_alternative_queries(text)]:
        if not query:
            continue
        items.extend(client.search(query, limit=limit))
    accepted, skipped = classify_preview_items(dedupe_items(items), text, source="ytsearch", permissions=source_permissions(text))
    return accepted[:5], skipped


def format_no_audio_safe(text: str, skipped: list[dict[str, Any]]) -> str:
    lines = [
        "I could not find an audio-safe MP3 source to queue for that request.",
        "The visible results are blocked or weak for audio. Reply `MV ok` to allow official video sources, `broadcast ok` to allow trusted broadcast/live/stage sources, or try `music alternatives <artist/title>`.",
    ]
    if skipped:
        lines.append("Skipped examples:")
        for item in skipped[:5]:
            title = clean_text(str(item.get("title") or "?"))
            reason = sanitize_diagnostic(str(item.get("reason") or item.get("source_class") or "skipped"), limit=160)
            lines.append(f"- {title}: {reason}")
    return "\n".join(lines)


def format_choice_lines(candidates: list[MusicCandidate], *, intro: str) -> str:
    lines = [intro]
    for i, c in enumerate(candidates[:5], 1):
        label = c.source_class.replace("_", " ") if c.source_class else "audio candidate"
        lines.append(f"{i}. {c.artist} - {c.title} ({label})")
    lines.append("Or reply `music cancel`.")
    return "\n".join(lines)


def preview_from_skipped(text: str, skipped: list[dict[str, Any]], *, allow_mv: bool = False, allow_broadcast: bool = False) -> dict[str, Any]:
    return {
        "type": "preview",
        "created_at": now_iso(),
        "expires_at": int(time.time()) + TTL_SECONDS,
        "request_sha256": sha256_text(text),
        "request": clean_text(text),
        "source": "authorization",
        "allow_mv": allow_mv,
        "allow_broadcast": allow_broadcast,
        "default_limit": 1,
        "accepted": [],
        "skipped": skipped,
        "export_slug": export_slug_for_request(text, []),
    }


def resolve_add_request(text: str, client: ZephyMusicClient | None = None) -> tuple[str, MusicCandidate | None, list[MusicCandidate], str]:
    request = clean_text(text)
    cleaned = trim_noise(text)
    urls = URL_RE.findall(text)
    client = client or ZephyMusicClient()
    if urls:
        url = scrub_url(urls[0])
        meta = client.metadata(url)
        if meta:
            source_class, class_reason, _ = source_class_for_item(meta)
            allowed, skip_reason = candidate_allowed(source_class, source_permissions(text))
            if not allowed:
                return "rejected_source", None, [], skip_reason or class_reason
            return "candidate", candidate_from_metadata(url, meta, request, source_class=source_class), [], "direct link"
        return "candidate", candidate_from_metadata(url, meta, request), [], "direct link"

    known = known_title_candidate(cleaned, request)
    if known:
        return "candidate", known, [], "known title"

    pair = split_artist_title(cleaned)
    if pair:
        artist, title = pair
        if not title or len(title) < 2:
            return "too_vague", None, [], "missing title"
        want_mp3, want_mp4 = parse_wants(text)
        custom = has_variant(text)
        query = clean_text(f"{artist} {title}")
        c = MusicCandidate(
            artist=artist,
            title=title,
            request=request,
            want_mp3=want_mp3,
            want_mp4=want_mp4,
            mp3_query=query if custom else "",
            mp4_query=query if custom else "",
            confidence=0.88,
            source="artist_title",
        )
        return "candidate", c, [], "artist/title pattern"

    if len(re.findall(r"\w+", cleaned)) < 2:
        return "too_vague", None, [], "too few search terms"

    candidates, skipped = audio_safe_candidates_for_query(cleaned, client)
    if candidates:
        # Title-only or lyric-fragment search is intentionally confirmation-gated.
        return "ambiguous", None, candidates, "search candidates need confirmation"
    if skipped:
        return "no_audio_safe", None, [], json.dumps({"answer": format_no_audio_safe(text, skipped), "skipped": skipped}, ensure_ascii=False)
    return "too_vague", None, [], "no resolvable artist/title/link"


def save_pending(candidates: list[MusicCandidate], *, text: str) -> dict[str, Any]:
    pending_candidates = []
    for c in candidates[:5]:
        data = asdict(c)
        data["request"] = clean_text(f"{c.artist} {c.title}") or "Signal music request"
        pending_candidates.append(data)
    pending = {
        "type": "choices",
        "created_at": now_iso(),
        "expires_at": int(time.time()) + TTL_SECONDS,
        "request_sha256": sha256_text(text),
        "candidates": pending_candidates,
    }
    write_json(PENDING, pending)
    return pending


def save_preview(preview: dict[str, Any]) -> dict[str, Any]:
    write_json(PENDING, preview)
    return preview


def load_pending() -> dict[str, Any] | None:
    data = load_json(PENDING, None)
    if not isinstance(data, dict):
        return None
    if int(data.get("expires_at") or 0) < int(time.time()):
        try:
            PENDING.unlink()
        except FileNotFoundError:
            pass
        return None
    return data


def clear_pending() -> None:
    try:
        PENDING.unlink()
    except FileNotFoundError:
        pass


def parse_followup_selection(text: str, pending: dict[str, Any] | None = None) -> tuple[str, int | None]:
    raw = text.strip()
    low = raw.lower()
    if low.startswith("music "):
        low = low[6:].strip()
    if low in {"cancel", "cancel that", "cancel it", "stop", "stop that", "stop it", "never mind", "never mind that", "nevermind", "nevermind that"}:
        return "cancel", None
    if low in {"confirm", "yes", "queue", "queue them", "do it", "ok", "okay"}:
        return "confirm", None
    if low == "all" or low.endswith(" all"):
        return "all", None
    if re.fullmatch(r"\d{1,3}", low):
        return "limit", int(low)
    if re.search(r"\b(mv ok|mvs ok|music video ok|video ok)\b", low):
        return "allow_mv", None
    if re.search(r"\b(broadcast ok|performance ok|live ok|stage ok|music show ok|mbc ok|sbs ok|kbs ok)\b", low):
        return "allow_broadcast", None
    if pending and pending.get("type") == "choices":
        m = re.match(r"^(?:pick\s*)?(\d{1,2})$", low)
        if m:
            return "pick", int(m.group(1))
    return "", None


def is_authorization_followup_text(text: str) -> bool:
    action, _ = parse_followup_selection(text, {"type": "preview"})
    return action in {"allow_mv", "allow_broadcast"}


def has_pending_followup(text: str) -> bool:
    pending = load_pending()
    if not pending:
        return False
    action, _ = parse_followup_selection(text, pending)
    return bool(action)


def response(status: str, route_result: str, answer: str, **extra: Any) -> dict[str, Any]:
    return {
        "status": status,
        "route_result": route_result,
        "token_mode": "deterministic_zero_token",
        "answer_text": answer,
        **extra,
    }


def format_status(data: dict[str, Any]) -> str:
    if not data.get("exists"):
        return "Music queue is missing or empty."
    counts = data.get("counts") or {}
    count_text = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no status counts"
    lock = "running" if data.get("lock") else "idle"
    return (
        f"Music queue: {data.get('total', 0)} rows; {data.get('pending', 0)} pending; "
        f"{data.get('failed', 0)} failed; runner {lock}. Counts: {count_text}"
    )


def format_rows(label: str, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return f"Music {label}: none."
    lines = [f"Music {label}:"]
    for i, row in enumerate(rows[:10], 1):
        artist = clean_text(str(row.get("artist") or "?"))
        title = clean_text(str(row.get("title") or "?"))
        mp4 = row.get("mp4_status") or "?"
        mp3 = row.get("mp3_status") or "?"
        err = clean_text(str(row.get("error") or ""))
        reason = row_skip_reason(row)
        suffix = f" ({err[:80]})" if err and label == "failures" else f" ({reason})" if reason else ""
        lines.append(f"{i}. {artist} - {title}: mp4={mp4}, mp3={mp3}{suffix}")
    return "\n".join(lines)


def row_skip_reason(row: dict[str, Any]) -> str:
    error = clean_text(str(row.get("error") or ""))
    if error:
        return f"error: {error[:140]}"
    reasons: list[str] = []
    for kind in ("mp3", "mp4"):
        if str(row.get(f"{kind}_status") or "").lower() != "skipped":
            continue
        if str(row.get(f"want_{kind}") or "").lower() != "true":
            continue
        yt_dlp_reason = sanitize_diagnostic(row.get(f"{kind}_yt_dlp_reason"), limit=240)
        if yt_dlp_reason and not is_generic_ytdlp_reason(yt_dlp_reason):
            reasons.append(f"{kind}: {yt_dlp_reason}")
            continue
        query = str(row.get(f"{kind}_query") or "").strip()
        title = str(row.get("title") or "")
        request = str(row.get("request") or "")
        haystack = f"{title} {request} {query}".lower()
        if not query:
            reasons.append(f"{kind}: missing query/url")
            continue
        if kind == "mp3" and row_mv_audio_block_reason(row):
            reasons.append(f"{kind}: MP3 extraction from MV is blocked by runner policy")
            continue
        source_class = str(row.get("source_class") or "")
        if kind == "mp3" and re.search(r"\b(dance practice|dance version|concert|fancam|reaction|cover)\b", haystack):
            reasons.append(f"{kind}: runner policy rejects dance/concert/fancam/cover/reaction sources for audio")
            continue
        if kind == "mp3" and source_class != "broadcast_live" and not trusted_broadcast_source(haystack) and re.search(r"\b(performance|mv|music video|stage|remix)\b", haystack):
            reasons.append(f"{kind}: runner policy rejects non-authorized performance/MV/stage-style sources for audio")
            continue
        if kind == "mp4" and re.search(r"\b(performance|stage|concert|fancam|remix|reaction|cover|dance practice)\b", haystack):
            reasons.append(f"{kind}: runner policy rejects performance/stage-style videos")
            continue
        reasons.append(f"{kind}: yt-dlp produced no final file")
    return "; ".join(reasons)


def candidate_mv_audio_block_reason(candidate: MusicCandidate) -> str:
    if candidate.source_class == "official_mv" and candidate.want_mp3 and not candidate.want_mp4:
        return "This official MV is allowed for selection, but MP3 extraction from MV is blocked by runner policy. No file exported."
    return ""


def row_mv_audio_block_reason(row: dict[str, Any]) -> str:
    if str(row.get("want_mp3") or "").lower() != "true" or str(row.get("want_mp4") or "").lower() == "true":
        return ""
    haystack = f"{row.get('title') or ''} {row.get('request') or ''} {row.get('mp3_query') or ''}".lower()
    if re.search(r"\b(performance|stage|concert|fancam|dance practice|dance version|studio choom)\b", haystack):
        return ""
    if re.search(r"\b(official mv|official m/v|official music video|music video|mv\b|m/v)\b", haystack):
        return "This official MV is allowed for selection, but MP3 extraction from MV is blocked by runner policy. No file exported."
    return ""


def annotate_rows_with_candidate_policy(rows: list[dict[str, Any]], batch: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not rows or not isinstance(batch, dict):
        return rows
    candidates = [c for c in batch.get("candidates", []) if isinstance(c, dict)]
    if not candidates:
        return rows
    out: list[dict[str, Any]] = []
    for idx, original in enumerate(rows):
        row = dict(original)
        candidate: dict[str, Any] | None = candidates[idx] if idx < len(candidates) else None
        if not candidate:
            row_title = clean_text(f"{row.get('artist') or ''} {row.get('title') or ''}").lower()
            row_query = str(row.get("mp3_query") or row.get("mp4_query") or "")
            for c in candidates:
                c_title = clean_text(f"{c.get('artist') or ''} {c.get('title') or ''}").lower()
                c_query = str(c.get("mp3_query") or c.get("mp4_query") or c.get("url") or "")
                if (row_query and c_query and row_query == c_query) or (row_title and c_title and (row_title in c_title or c_title in row_title)):
                    candidate = c
                    break
        if candidate:
            row.setdefault("source_class", candidate.get("source_class") or "")
            if candidate.get("source_class") == "broadcast_live":
                row["broadcast_audio_authorized"] = "true"
            if candidate.get("source_class") == "official_mv":
                row["mv_selection_authorized"] = "true"
        out.append(row)
    return out


def annotate_queue_rows_for_candidates(rows: list[dict[str, Any]], candidates: list[MusicCandidate]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, original in enumerate(rows):
        row = dict(original)
        if idx < len(candidates):
            c = candidates[idx]
            row["source_class"] = c.source_class
            if c.source_class == "broadcast_live":
                row["broadcast_audio_authorized"] = "true"
            if c.source_class == "official_mv":
                row["mv_selection_authorized"] = "true"
        out.append(row)
    return out


def annotate_skip_diagnostics(rows: list[dict[str, Any]], client: ZephyMusicClient | None = None) -> list[dict[str, Any]]:
    if not rows:
        return rows
    client = client or ZephyMusicClient()
    out: list[dict[str, Any]] = []
    for original in rows:
        row = dict(original)
        for kind in ("mp3", "mp4"):
            if str(row.get(f"{kind}_status") or "").lower() != "skipped":
                continue
            if str(row.get(f"want_{kind}") or "").lower() != "true":
                continue
            if clean_text(str(row.get("error") or "")) or clean_text(str(row.get(f"{kind}_yt_dlp_reason") or "")):
                continue
            query = str(row.get(f"{kind}_query") or "").replace("\x00", "").strip()
            if not query:
                continue
            trusted_broadcast = kind == "mp3" and (
                str(row.get("source_class") or "") == "broadcast_live"
                or str(row.get("broadcast_audio_authorized") or "").lower() == "true"
                or trusted_broadcast_source(f"{row.get('artist') or ''} {row.get('title') or ''} {row.get('request') or ''} {query}")
            )
            try:
                diag = client.diagnose_download_query(kind, query, trusted_broadcast=trusted_broadcast)
            except Exception as exc:
                diag = {"reason": sanitize_diagnostic(str(exc), limit=220)}
            reason = sanitize_diagnostic(diag.get("reason"), limit=240)
            if reason:
                row[f"{kind}_yt_dlp_reason"] = reason
        out.append(row)
    return out


def annotate_rows_with_runner_failure(rows: list[dict[str, Any]], runner_result: dict[str, Any] | None) -> list[dict[str, Any]]:
    reason = runner_failure_reason(runner_result)
    if not reason:
        return rows
    out: list[dict[str, Any]] = []
    for original in rows:
        row = dict(original)
        for kind in ("mp3", "mp4"):
            if str(row.get(f"{kind}_status") or "").lower() != "skipped":
                continue
            if str(row.get(f"want_{kind}") or "").lower() != "true":
                continue
            current = row.get(f"{kind}_yt_dlp_reason")
            if is_generic_ytdlp_reason(current):
                row[f"{kind}_yt_dlp_reason"] = reason
        out.append(row)
    return out


def row_retry_block_reason(row: dict[str, Any]) -> str:
    reason = row_skip_reason(row)
    if "runner policy rejects" in reason or "MP3 extraction from MV is blocked" in reason or "missing query/url" in reason:
        return reason
    return ""


def row_has_pending_work(row: dict[str, Any]) -> bool:
    for kind in ("mp3", "mp4"):
        if str(row.get(f"{kind}_status") or "").lower() in {"pending", "running"}:
            return True
    return False


def row_has_completed_file(row: dict[str, Any]) -> bool:
    for kind in ("mp3", "mp4"):
        if str(row.get(f"{kind}_status") or "").lower() == "done" and str(row.get(f"{kind}_path") or ""):
            return True
    return False


def no_completed_terminal(export: dict[str, Any], *, text: str, runner_started: bool = True) -> dict[str, Any]:
    reason = {
        "no_batch": "no last queued batch is recorded",
        "no_active_target": "no fresh active queued batch is recorded",
        "no_queue_ids": "no queue row IDs are recorded for the active batch",
        "no_completed": "no completed rows for the last queued batch",
        "old_batch_already_exported": "the historical last batch is already exported and no fresh active target is recorded",
    }.get(str(export.get("status") or ""), "export path missing or attribution unknown")
    row_note = ""
    if export.get("rows"):
        row_note = " Row status: " + format_queue_row_statuses(export.get("rows") or [])
    terminal = response(
        "answered",
        "no_completed_files",
        ("Music safe runner completed, but nothing was exported yet: " if runner_started else "Music safe runner was not started because the active row has no retryable pending work: ")
        + f"{reason}.{row_note}",
        export=export,
        terminal_status="no_completed_files",
    )
    return persist_terminal_result(terminal, text=text, terminal_status="no_completed_files")


def mv_audio_blocked_terminal(rows: list[dict[str, Any]], *, text: str, batch: dict[str, Any] | None = None) -> dict[str, Any]:
    export = {
        "status": "mv_audio_blocked",
        "batch_id": batch.get("batch_id") if isinstance(batch, dict) else None,
        "export_dir": str(Path(load_config()["dropoff_music_dir"]) / safe_slug(str((batch or {}).get("export_slug") or "music"), "music")),
        "exported": [],
        "already_exported": [],
        "failed": [],
        "rows": rows,
    }
    if isinstance(batch, dict):
        persist_batch({**batch, "export": export})
    row_note = " Row status: " + format_queue_row_statuses(rows) if rows else ""
    terminal = response(
        "clarification_needed",
        "mv_audio_blocked",
        "This official MV is allowed for selection, but MP3 extraction from MV is blocked by runner policy. No file exported." + row_note,
        export=export,
        terminal_status="no_completed_files",
    )
    return persist_terminal_result(terminal, text=text, terminal_status="no_completed_files")


def queue_id_from_retry_arg(arg: str) -> str:
    value = clean_text(arg)
    if value.lower() == "last":
        terminal = load_json(LAST_TERMINAL_RESULT, {})
        ids = terminal.get("queue_ids") if isinstance(terminal, dict) else []
        if isinstance(ids, list) and ids:
            return clean_text(str(ids[0]))
        active = load_active_batch()
        ids = active.get("queue_ids") if isinstance(active, dict) else []
        if isinstance(ids, list) and ids:
            return clean_text(str(ids[0]))
        return ""
    return value


def batch_from_queue_row(row: dict[str, Any], *, text: str) -> dict[str, Any]:
    candidate = MusicCandidate(
        artist=clean_text(str(row.get("artist") or "")),
        title=clean_text(str(row.get("title") or "")),
        request=clean_text(str(row.get("request") or text)),
        want_mp3=str(row.get("want_mp3") or "").lower() == "true",
        want_mp4=str(row.get("want_mp4") or "").lower() == "true",
        mp3_query=str(row.get("mp3_query") or ""),
        mp4_query=str(row.get("mp4_query") or ""),
        source="queue_retry",
    )
    return save_last_batch(
        [candidate],
        text=text,
        slug=export_slug_for_request(str(row.get("request") or text), [candidate]),
        queue_rows=[row],
    )


def retry_queue_row(queue_id: str, *, text: str, client: ZephyMusicClient) -> dict[str, Any]:
    rows = client.rows_by_queue_ids([queue_id])
    if not rows:
        audit("retry", text=text, result="row_not_found", details={"queue_id": queue_id})
        return response("unavailable", "retry_row_not_found", f"I could not find queue_id={queue_id}; no retry was started.")
    row = rows[0]
    block_reason = row_retry_block_reason(row)
    if block_reason:
        batch_from_queue_row(row, text=text)
        audit("retry", text=text, result="blocked_policy_or_query", details={"queue_id": queue_id, "reason": block_reason})
        return response(
            "clarification_needed",
            "retry_blocked",
            f"I did not retry queue_id={queue_id}: {block_reason}. Choose another candidate/source instead.",
            queue_id=queue_id,
            row=row,
        )
    result = client.retry_queue_id(queue_id)
    if not result.get("ok"):
        reason = clean_text(str(result.get("reason") or "retry_failed"))
        audit("retry", text=text, result=reason, details={"queue_id": queue_id})
        return response("unavailable", "retry_failed", f"I could not reset queue_id={queue_id} for retry: {reason}.", queue_id=queue_id, retry=result)
    reset_row = result.get("row") if isinstance(result.get("row"), dict) else row
    batch = batch_from_queue_row(reset_row, text=text)
    audit("retry", text=text, result="reset", details={"queue_id": queue_id, "batch_id": batch.get("batch_id")})
    return response(
        "answered",
        "retry_queued",
        f"Reset queue_id={queue_id} for the next `music run`. Not downloaded/exported yet.",
        queue_id=queue_id,
        batch_id=batch.get("batch_id"),
        queue_ids=batch.get("queue_ids"),
    )


def safe_slug(value: str, fallback: str = "music") -> str:
    s = value.lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s or fallback)[:80].strip("-") or fallback


def queue_id_suffix(queue_id: str) -> str:
    parts = [p for p in str(queue_id or "").split("-") if p]
    return parts[-1] if parts else sha256_text(str(queue_id or "music"))[:8]


def clean_export_piece(value: str) -> str:
    text = str(value or "")
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = re.sub(r"[\\/:*?\"<>|]", "", text)
    text = re.sub(r"\?{2,}", "", text)
    text = re.sub(r"\(\s*\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -_[]()")
    return text[:120].strip()


def strip_export_clutter(value: str, *, title: bool) -> str:
    text = str(value or "")
    text = re.sub(r"^\s*\[[^\]]*(?:official\s+audio|official\s+mv|official\s+video|lyrics?|color\s*coded)[^\]]*\]\s*", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*(?:\d{6}|\d{8}|\d{4}[-_.]\d{1,2}[-_.]\d{1,2})\s+", " ", text)
    text = re.sub(r"\[[^\]]*(?:1080p|720p|4k|8k|hd|uhd|official\s+audio|official\s+mv|official\s+video|performance|stage|live|lyrics?|color\s*coded)[^\]]*\]", " ", text, flags=re.IGNORECASE)
    if title:
        text = re.sub(r"\([^)]*(?:ot\d+|official\s+audio|official\s+mv|official\s+video|performance\s*ver\.?|stage|live|lyrics?|color\s*coded|1080p|720p|4k|hd)[^)]*\)", " ", text, flags=re.IGNORECASE)
    else:
        text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\b(?:at\s+)?(?:SBS\s*INKIGAYO|INKIGAYO|SBS\s*GAYO\s*DAEJEON|GAYO\s*DAEJEON|SBS|MBC|KBS|STUDIO\s*CHOOM|SHOW!?\s*MUSIC\s*CORE|MUSICCORE|MUSIC\s*BANK)\b.*$", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:방송|인기가요|뮤직뱅크|쇼!\s*음악중심).*$", " ", text)
    text = re.sub(r"\b(?:official\s+audio|official\s+mv|official\s+m/v|official\s+video|music\s+video|performance\s*ver\.?|performance|broadcast|source|stage|live|lyrics?|color\s*coded|1080p|720p|4k|8k|hd|uhd)\b", " ", text, flags=re.IGNORECASE)
    if title:
        text = re.sub(r"\b(?:19|20)\d{2}\s*$", " ", text)
    text = re.sub(r"\s+", " ", text)
    return clean_export_piece(text)


def prefer_latin_artist_if_mixed(value: str) -> str:
    text = clean_export_piece(value)
    has_cjk = bool(re.search(r"[\u3400-\u9fff\uac00-\ud7af]", text))
    if not has_cjk:
        return text
    latin_chunks = re.findall(r"[A-Za-z][A-Za-z0-9.'&-]*(?:\s+[A-Za-z][A-Za-z0-9.'&-]*)+", text)
    if latin_chunks:
        return clean_export_piece(latin_chunks[-1])
    return text


def split_leading_export_artist(title: str, row: dict[str, Any]) -> tuple[str, str] | None:
    text = clean_export_piece(title)
    m = re.match(r"^([A-Z0-9][A-Z0-9.'&]*(?:\s+[A-Z0-9][A-Z0-9.'&]*){0,2})\s+(.+)$", text)
    if not m:
        return None
    artist = clean_export_piece(m.group(1))
    rest = clean_export_piece(m.group(2))
    if not artist or not rest:
        return None
    context = clean_export_piece(f"{row.get('request') or ''} {row.get('title') or ''}").lower()
    if re.search(rf"\b{re.escape(artist.lower())}\b", context):
        return artist, rest
    return None


def normalized_export_filename(row: dict[str, Any], kind: str, remote_path: str) -> str:
    suffix = ".mp4" if kind == "mp4" else ".mp3"
    stem = PureWindowsPath(str(remote_path or "")).stem
    stem = re.sub(r"\s+", " ", stem).strip()
    stem = re.sub(r"^\s*\[[^\]]*(?:official\s+audio|official\s+mv|official\s+video|lyrics?|color\s*coded)[^\]]*\]\s*", " ", stem, flags=re.IGNORECASE)
    stem = re.sub(r"^\s*(?:\d{6}|\d{8}|\d{4}[-_.]\d{1,2}[-_.]\d{1,2})\s+", " ", stem).strip()
    artist = title = ""
    if " - " in stem:
        artist_part, title_part = stem.split(" - ", 1)
        artist = prefer_latin_artist_if_mixed(strip_export_clutter(artist_part, title=False))
        title = strip_export_clutter(title_part, title=True)
        override = split_leading_export_artist(title, row)
        if override:
            artist, title = override
    if not artist:
        artist = prefer_latin_artist_if_mixed(strip_export_clutter(str(row.get("artist") or ""), title=False))
    if not title:
        title = strip_export_clutter(str(row.get("title") or ""), title=True)
        override = split_leading_export_artist(title, row)
        if override:
            artist, title = override
    if artist and title:
        filename = clean_export_piece(f"{artist} - {title}") + suffix
    else:
        fallback = strip_export_clutter(stem or str(row.get("title") or ""), title=True)
        filename = clean_export_piece(fallback or f"music-{queue_id_suffix(str(row.get('queue_id') or ''))}") + suffix
    return filename


def export_base_dir(batch: dict[str, Any], queue_ids: list[str]) -> Path:
    root = Path(load_config()["dropoff_music_dir"])
    candidates = batch.get("candidates") if isinstance(batch, dict) else []
    candidate_count = len(candidates) if isinstance(candidates, list) else 0
    if len(queue_ids) <= 1 and candidate_count <= 1:
        return root
    slug = safe_slug(str(batch.get("export_slug") or "music"), "music")
    return root / slug


def collision_safe_export_dest(base: Path, filename: str, *, remote_size: int, queue_id: str) -> tuple[Path, bool]:
    dest = base / filename
    if not dest.exists():
        return dest, False
    if remote_size > 0 and dest.stat().st_size == remote_size:
        return dest, True
    suffix = queue_id_suffix(queue_id)
    suffixed = dest.with_name(f"{dest.stem} - {suffix}{dest.suffix}")
    if suffixed.exists() and remote_size > 0 and suffixed.stat().st_size == remote_size:
        return suffixed, True
    return suffixed, False


def export_slug_for_request(text: str, candidates: list[MusicCandidate], *, source: str = "") -> str:
    date = time.strftime("%Y-%m-%d")
    low = text.lower()
    if "kpop" in low or "k-pop" in low:
        return f"kpop-hits-{date}"
    if source == "playlist" or "playlist" in low:
        return f"playlist-{date}"
    if len(candidates) == 1:
        return safe_slug(f"{candidates[0].artist}-{candidates[0].title}", f"music-{date}")
    return f"{safe_slug(clean_text(text), 'music')}-{date}"


def format_preview(preview: dict[str, Any]) -> str:
    accepted = [MusicCandidate(**c) for c in preview.get("accepted", [])]
    skipped = list(preview.get("skipped") or [])
    default_limit = int(preview.get("default_limit") or 0)
    source_label = "playlist" if preview.get("source") == "playlist" else "music"
    safety_label = "approved" if (preview.get("allow_mv") or preview.get("allow_broadcast")) else "clean-audio"
    lines = [
        f"I found {len(accepted)} {safety_label} {source_label} candidate(s) and skipped {len(skipped)} by source policy.",
        f"Default max: {default_limit or len(accepted)} track(s). Reply `10`, `30`, `all`, `confirm`, `MV ok`, `broadcast ok`, or `cancel`.",
    ]
    if preview.get("allow_mv"):
        lines.append("Warning: MV sources can be selected for review, but MP3 extraction from MV is blocked by runner policy. No file will be exported from an audio-only MV pick.")
    if preview.get("allow_broadcast"):
        lines.append("Warning: trusted broadcast/live/stage sources are last-resort for MP3 and often skip on title or duration filters.")
    if accepted:
        lines.append("Accepted:")
        for i, c in enumerate(accepted[:MAX_PREVIEW_LINES], 1):
            label = c.source_class.replace("_", " ") or "music"
            lines.append(f"{i}. {c.artist} - {c.title} ({label})")
        if len(accepted) > MAX_PREVIEW_LINES:
            lines.append(f"...plus {len(accepted) - MAX_PREVIEW_LINES} more accepted.")
    if skipped:
        lines.append("Skipped examples:")
        for item in skipped[:5]:
            title = clean_text(str(item.get("title") or "?"))
            reason = clean_text(str(item.get("reason") or item.get("source_class") or "skipped"))
            lines.append(f"- {title}: {reason}")
    return "\n".join(lines)


def update_preview_permissions(preview: dict[str, Any], *, allow_mv: bool = False, allow_broadcast: bool = False) -> dict[str, Any]:
    accepted = [MusicCandidate(**c) for c in preview.get("accepted", [])]
    skipped = list(preview.get("skipped") or [])
    changed: list[dict[str, Any]] = []
    keep_skipped: list[dict[str, Any]] = []
    for item in skipped:
        cls = str(item.get("source_class") or "")
        if (allow_mv and cls == "official_mv") or (allow_broadcast and cls == "broadcast_live"):
            changed.append(item)
        else:
            keep_skipped.append(item)
    for item in changed:
        title = clean_text(str(item.get("title") or ""))
        uploader = clean_text(str(item.get("uploader") or ""))
        source_class = str(item.get("source_class") or "")
        artist, parsed_title = parse_result_title(title, uploader)
        url = str(item.get("url") or "")
        accepted.append(MusicCandidate(
            artist=artist,
            title=parsed_title,
            request=str(preview.get("request") or ""),
            want_mp3=True,
            want_mp4=False,
            mp3_query=url or clean_text(f"{artist} {parsed_title}"),
            mp4_query="",
            confidence=0.45,
            source=str(preview.get("source") or "preview"),
            url=url,
            source_class=source_class,
            uploader=uploader,
            duration=normalize_duration(item.get("duration")),
        ))
    preview["accepted"] = [asdict(c) for c in sort_candidates(accepted)]
    preview["skipped"] = keep_skipped
    preview["allow_mv"] = bool(preview.get("allow_mv")) or allow_mv
    preview["allow_broadcast"] = bool(preview.get("allow_broadcast")) or allow_broadcast
    preview["default_limit"] = int(preview.get("default_limit") or len(accepted))
    preview["expires_at"] = int(time.time()) + TTL_SECONDS
    return preview


def new_batch_id(text: str) -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{sha256_text(text)[:8]}"


def batch_path(batch_id: str) -> Path:
    return BATCH_DIR / f"{safe_slug(batch_id, 'batch')}.json"


def set_active_run_target(batch: dict[str, Any]) -> None:
    write_json(ACTIVE_RUN_TARGET, {
        "active_batch_id": batch.get("batch_id"),
        "updated_at": now_iso(),
        "queue_ids": batch.get("queue_ids") or [],
        "request_sha256": batch.get("request_sha256") or "",
    })


def clear_active_run_target(batch: dict[str, Any] | None = None) -> None:
    try:
        ACTIVE_RUN_TARGET.unlink()
    except FileNotFoundError:
        pass
    if isinstance(batch, dict):
        batch["active_run_target_cleared_at"] = now_iso()
        persist_batch(batch, update_last_pointer=False)


def save_last_batch(candidates: list[MusicCandidate], *, text: str, slug: str, queue_rows: list[dict[str, Any]] | None = None, activate_run_target: bool = True) -> dict[str, Any]:
    queue_rows = annotate_queue_rows_for_candidates(queue_rows or [], candidates)
    queue_ids = [str(r.get("queue_id") or "") for r in queue_rows if r.get("queue_id")]
    batch = {
        "batch_id": new_batch_id(text),
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "state": "queued",
        "request_sha256": sha256_text(text),
        "export_slug": slug,
        "candidates": [asdict(c) for c in candidates],
        "queue_ids": queue_ids,
        "queue_rows": queue_rows,
        "transitions": [{"state": "queued", "at": now_iso(), "queue_ids": queue_ids}],
    }
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    write_json(batch_path(batch["batch_id"]), batch)
    write_json(LAST_BATCH, {"active_batch_id": batch["batch_id"], **batch})
    if activate_run_target:
        set_active_run_target(batch)
    return batch


def load_active_batch() -> dict[str, Any] | None:
    pointer = load_json(ACTIVE_RUN_TARGET, None)
    if not isinstance(pointer, dict):
        return None
    batch_id = str(pointer.get("active_batch_id") or pointer.get("batch_id") or "")
    if batch_id:
        batch = load_json(batch_path(batch_id), None)
        if isinstance(batch, dict):
            return batch
    return pointer


def load_historical_last_batch() -> dict[str, Any] | None:
    pointer = load_json(LAST_BATCH, None)
    if not isinstance(pointer, dict):
        return None
    batch_id = str(pointer.get("active_batch_id") or pointer.get("batch_id") or "")
    if batch_id:
        batch = load_json(batch_path(batch_id), None)
        if isinstance(batch, dict):
            return batch
    return pointer


def persist_batch(batch: dict[str, Any], *, update_last_pointer: bool = True) -> dict[str, Any]:
    batch["updated_at"] = now_iso()
    batch_id = str(batch.get("batch_id") or new_batch_id(str(batch.get("request_sha256") or "music")))
    batch["batch_id"] = batch_id
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    write_json(batch_path(batch_id), batch)
    if update_last_pointer:
        write_json(LAST_BATCH, {"active_batch_id": batch_id, **batch})
    return batch


def record_transition(batch: dict[str, Any], state: str, **details: Any) -> dict[str, Any]:
    batch["state"] = state
    transition = {"state": state, "at": now_iso(), **details}
    batch.setdefault("transitions", []).append(transition)
    return persist_batch(batch)


def collect_queue_rows(client: ZephyMusicClient, candidates: list[MusicCandidate], *, text: str) -> list[dict[str, Any]]:
    rows = client.latest_rows(candidates, request=clean_text(text))
    return [r for r in rows if r.get("queue_id")]


def collect_queue_rows_with_fallback(client: ZephyMusicClient, candidates: list[MusicCandidate], *, text: str) -> list[dict[str, Any]]:
    rows = collect_queue_rows(client, candidates, text=text)
    if len(rows) >= len(candidates):
        return rows
    any_request_rows = collect_queue_rows(client, candidates, text="")
    by_id = {str(r.get("queue_id")): r for r in rows if r.get("queue_id")}
    for row in any_request_rows:
        if row.get("queue_id"):
            by_id.setdefault(str(row.get("queue_id")), row)
    return list(by_id.values())


def candidates_from_skipped_items(skipped: list[dict[str, Any]], request: str) -> list[MusicCandidate]:
    candidates: list[MusicCandidate] = []
    for item in skipped[:10]:
        title = clean_text(str(item.get("title") or ""))
        if not title:
            continue
        uploader = clean_text(str(item.get("uploader") or ""))
        artist, parsed_title = parse_result_title(title, uploader)
        url = str(item.get("url") or "")
        candidates.append(MusicCandidate(
            artist=artist,
            title=parsed_title,
            request=clean_text(request),
            mp3_query=url or clean_text(f"{artist} {parsed_title}"),
            mp4_query="",
            source="existing_lookup",
            url=url,
            source_class=str(item.get("source_class") or ""),
            uploader=uploader,
            duration=normalize_duration(item.get("duration")),
        ))
    return candidates


def existing_export_for_candidates(client: ZephyMusicClient, candidates: list[MusicCandidate], *, text: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    for candidate in candidates:
        try:
            rows = collect_queue_rows_with_fallback(client, [candidate], text=text)
        except Exception:
            continue
        item, row = verified_export_for_rows(rows)
        if item:
            return item, row
    return None, None


def format_export_items(items: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in items:
        filename = str(item.get("filename") or item.get("file") or "")
        if not filename and item.get("path"):
            path_text = str(item.get("path") or "")
            filename = PureWindowsPath(path_text).name if "\\" in path_text else Path(path_text).name
        filename = filename or "?"
        size = item.get("bytes")
        queue_id = str(item.get("queue_id") or "?")
        status = str(item.get("export_status") or "already_exported")
        size_text = f"{size} bytes" if isinstance(size, int) else "unknown bytes"
        parts.append(f"{filename} ({size_text}, queue_id={queue_id}, {status})")
    return "; ".join(parts)


def verified_export_item(item: dict[str, Any]) -> dict[str, Any] | None:
    path_text = str(item.get("path") or "")
    if not path_text:
        return None
    path = Path(path_text)
    if not path.exists() or path.stat().st_size <= 0:
        return None
    expected = item.get("bytes")
    if isinstance(expected, int) and expected > 0 and path.stat().st_size != expected:
        return None
    out = dict(item)
    out["path"] = str(path)
    out["bytes"] = path.stat().st_size
    out["export_status"] = "already_exported"
    return out


def verified_export_for_queue_id(queue_id: str) -> dict[str, Any] | None:
    qid = str(queue_id or "")
    if not qid:
        return None
    payloads: list[dict[str, Any]] = []
    for path in (LAST_TERMINAL_RESULT, LAST_BATCH):
        payload = load_json(path, None)
        if isinstance(payload, dict):
            payloads.append(payload)
    if BATCH_DIR.exists():
        for path in sorted(BATCH_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            payload = load_json(path, None)
            if isinstance(payload, dict):
                payloads.append(payload)
    for payload in payloads:
        export = payload.get("export") if isinstance(payload, dict) else None
        if not isinstance(export, dict):
            continue
        for item in (export.get("exported") or []) + (export.get("already_exported") or []):
            if str(item.get("queue_id") or "") != qid:
                continue
            verified = verified_export_item(item)
            if verified:
                return verified
    return None


def verified_export_for_rows(rows: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    for row in rows:
        item = verified_export_for_queue_id(str(row.get("queue_id") or ""))
        if item:
            return item, row
    return None, None


def already_exported_response(item: dict[str, Any], *, text: str, row: dict[str, Any] | None = None, persist: bool = False) -> dict[str, Any]:
    queue_id = str(item.get("queue_id") or (row or {}).get("queue_id") or "")
    export = {
        "status": "already_exported",
        "export_dir": str(Path(str(item.get("path") or "")).parent) if item.get("path") else "",
        "exported": [],
        "already_exported": [item],
        "failed": [],
        "rows": [row] if row else [],
    }
    result = response(
        "answered",
        "already_exported",
        f"Already exported: {format_export_items([item])}. Dropoff path: {item.get('path')}. I will not queue or run it again.",
        export=export,
        queue_ids=[queue_id] if queue_id else [],
        terminal_status="already_exported",
    )
    if persist:
        return persist_terminal_result(result, text=text, terminal_status="already_exported")
    return result


def format_queue_row_statuses(rows: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for row in rows:
        queue_id = str(row.get("queue_id") or "?")
        artist = clean_text(str(row.get("artist") or ""))
        title = clean_text(str(row.get("title") or ""))
        mp3_status = str(row.get("mp3_status") or "?")
        mp4_status = str(row.get("mp4_status") or "?")
        reason = row_skip_reason(row)
        reason_text = f", reason={reason}" if reason else ""
        parts.append(f"{artist} - {title} (queue_id={queue_id}, mp3={mp3_status}, mp4={mp4_status}{reason_text})")
    return "; ".join(parts)


def export_completed_batch(client: ZephyMusicClient | None = None, *, runner_result: dict[str, Any] | None = None) -> dict[str, Any]:
    batch = load_active_batch()
    if not isinstance(batch, dict):
        historical = load_historical_last_batch()
        if isinstance(historical, dict) and (historical.get("export") or {}).get("exported"):
            return {
                "status": "old_batch_already_exported",
                "batch_id": historical.get("batch_id"),
                "exported": [],
                "already_exported": historical.get("export", {}).get("exported") or [],
                "failed": [],
                "message": "No fresh active music run target is set; last_batch points to an old already-exported batch.",
            }
        return {"status": "no_active_target", "exported": [], "already_exported": [], "failed": []}
    queue_ids = [str(q) for q in batch.get("queue_ids", []) if str(q)]
    if not queue_ids:
        return {"status": "no_queue_ids", "exported": [], "already_exported": [], "failed": [], "batch_id": batch.get("batch_id")}
    client = client or ZephyMusicClient()
    rows = client.rows_by_queue_ids(queue_ids)
    rows = annotate_rows_with_candidate_policy(rows, batch)
    rows = annotate_skip_diagnostics(rows, client)
    rows = annotate_rows_with_runner_failure(rows, runner_result)
    record_transition(batch, "file_found", row_count=len(rows))
    base = export_base_dir(batch, queue_ids)
    base.mkdir(parents=True, exist_ok=True)
    exported: list[dict[str, Any]] = []
    already_exported: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for row in rows:
        for kind in ("mp3", "mp4"):
            if str(row.get(f"{kind}_status") or "").lower() != "done":
                continue
            remote_path = str(row.get(f"{kind}_path") or "")
            if not remote_path:
                continue
            remote_size = client.remote_file_size(remote_path)
            queue_id = str(row.get("queue_id") or "")
            if remote_size <= 0 and queue_id and hasattr(client, "remote_queue_file_size"):
                remote_size = client.remote_queue_file_size(queue_id, kind)
            name = normalized_export_filename(row, kind, remote_path)
            dest, already_present = collision_safe_export_dest(base, name, remote_size=remote_size, queue_id=queue_id)
            name = dest.name
            if already_present:
                item = {
                    "kind": kind,
                    "filename": name,
                    "path": str(dest),
                    "bytes": dest.stat().st_size,
                    "queue_id": row.get("queue_id"),
                    "export_status": "already_exported",
                }
                already_exported.append(item)
                record_transition(batch, "already_exported", **item)
                continue
            if queue_id and hasattr(client, "copy_remote_queue_file"):
                proc = client.copy_remote_queue_file(queue_id, kind, dest)
                if int(proc.get("returncode", 1)) != 0:
                    proc = client.copy_remote_file(remote_path, dest)
            else:
                proc = client.copy_remote_file(remote_path, dest)
            if int(proc.get("returncode", 1)) == 0:
                record_transition(batch, "export_copied", kind=kind, file=name)
            if int(proc.get("returncode", 1)) == 0 and dest.exists() and dest.stat().st_size > 0:
                item = {
                    "kind": kind,
                    "filename": name,
                    "path": str(dest),
                    "bytes": dest.stat().st_size,
                    "queue_id": row.get("queue_id"),
                    "export_status": "new",
                }
                exported.append(item)
                record_transition(batch, "export_verified", **item)
            else:
                failed.append({"kind": kind, "file": name, "queue_id": row.get("queue_id"), "reason": clean_text(str(proc.get("stderr") or "copy failed")[-200:])})
    if exported and not failed:
        status = "ok"
    elif exported:
        status = "partial"
    elif already_exported and not failed:
        status = "already_exported"
    elif already_exported:
        status = "already_exported_partial"
    elif failed:
        status = "failed"
    else:
        status = "no_completed"
    export_state = {"status": status, "export_dir": str(base), "exported": exported, "already_exported": already_exported, "failed": failed, "rows": rows}
    updated = persist_batch({**batch, "export": export_state})
    if status in {"ok", "already_exported"}:
        clear_active_run_target(updated)
    return {"status": status, "batch_id": batch.get("batch_id"), "export_dir": str(base), "exported": exported, "already_exported": already_exported, "failed": failed, "rows": rows}


def enqueue_candidate(c: MusicCandidate, *, text: str, client: ZephyMusicClient | None = None, dry_run: bool = False) -> dict[str, Any]:
    client = client or ZephyMusicClient()
    mv_block_reason = candidate_mv_audio_block_reason(c)
    if mv_block_reason:
        audit("enqueue", text=text, result="mv_audio_blocked", details=c.compact())
        return response(
            "clarification_needed",
            "mv_audio_blocked",
            mv_block_reason,
            candidate=c.compact(),
        )
    if dry_run:
        audit("enqueue_dry_run", text=text, result="dry_run", details=c.compact())
        return response("answered", "queued_dry_run", f"Would queue: {c.artist} - {c.title}. Not downloaded/exported yet.", candidate=c.compact())
    result = client.enqueue(c)
    ok = int(result.get("returncode", 1)) == 0
    audit("enqueue", text=text, result="ok" if ok else "failed", details={
        "artist": c.artist, "title": c.title, "want_mp3": c.want_mp3, "want_mp4": c.want_mp4,
        "stdout": clean_text(str(result.get("stdout") or ""))[:120],
    })
    if ok:
        stdout = str(result.get("stdout") or "")
        if "SKIP existing" in stdout:
            queue_rows = collect_queue_rows_with_fallback(client, [c], text=c.request or text)
            if not queue_rows:
                return response(
                    "unavailable",
                    "queue_verification_failed",
                    f"That track already exists in the music queue, but I could not resolve its queue row: {c.artist} - {c.title}. I will not mark it as runnable/exportable.",
                    candidate=c.compact(),
                )
            export_item, export_row = verified_export_for_rows(queue_rows)
            if export_item:
                audit("enqueue", text=text, result="already_exported", details={"queue_id": export_item.get("queue_id")})
                return already_exported_response(export_item, text=text, row=export_row)
            batch = save_last_batch([c], text=text, slug=export_slug_for_request(text, [c]), queue_rows=queue_rows)
            return response(
                "answered",
                "already_in_queue",
                f"That track already exists in the music queue: {c.artist} - {c.title}. Selected existing queue_id={batch['queue_ids'][0]} for the next `music run`. Not downloaded/exported yet.",
                candidate=c.compact(),
                batch_id=batch["batch_id"],
                queue_ids=batch["queue_ids"],
            )
        queue_rows = collect_queue_rows_with_fallback(client, [c], text=c.request or text)
        if not queue_rows:
            return response(
                "unavailable",
                "queue_verification_failed",
                "Music row may have been written, but I could not verify its queue ID. I will not claim it as a runnable/exportable batch.",
                candidate=c.compact(),
            )
        batch = save_last_batch([c], text=text, slug=export_slug_for_request(text, [c]), queue_rows=queue_rows)
        return response(
            "answered",
            "queued",
            f"Queued music: {c.artist} - {c.title}. mp3={str(c.want_mp3).lower()} mp4={str(c.want_mp4).lower()}. Not downloaded/exported yet. Say `music run` to process.",
            candidate=c.compact(),
            batch_id=batch["batch_id"],
            queue_ids=batch["queue_ids"],
        )
    return response("unavailable", "deterministic_unavailable", "I could not add that to the music queue safely.", remote_tail=clean_text(str(result.get("stderr") or result.get("stdout") or ""))[:200])


def enqueue_many(candidates: list[MusicCandidate], *, text: str, slug: str, client: ZephyMusicClient | None = None, dry_run: bool = False) -> dict[str, Any]:
    client = client or ZephyMusicClient()
    blocked = [c for c in candidates if candidate_mv_audio_block_reason(c)]
    selected = [c for c in candidates if not candidate_mv_audio_block_reason(c)]
    if blocked and not selected:
        audit("enqueue_many", text=text, result="mv_audio_blocked", details={"blocked": len(blocked)})
        return response(
            "clarification_needed",
            "mv_audio_blocked",
            candidate_mv_audio_block_reason(blocked[0]),
            candidates=[c.compact() for c in blocked[:5]],
        )
    if dry_run:
        return response(
            "answered",
            "queued_dry_run",
            f"Would queue {len(selected)} clean-audio track(s). Not downloaded/exported yet.",
            queued_count=len(selected),
            candidates=[c.compact() for c in selected],
            export_path_example=f"/mnt/dropoff/music/{slug}/",
        )
    ok: list[MusicCandidate] = []
    failed: list[str] = []
    skipped: list[str] = []
    skipped_candidates: list[MusicCandidate] = []
    for c in selected:
        result = client.enqueue(c)
        stdout = str(result.get("stdout") or "")
        if int(result.get("returncode", 1)) == 0 and "SKIP existing" not in stdout:
            ok.append(c)
        elif int(result.get("returncode", 1)) == 0:
            skipped.append(f"{c.artist} - {c.title}")
            skipped_candidates.append(c)
        else:
            failed.append(f"{c.artist} - {c.title}")
    audit("enqueue_many", text=text, result="ok" if ok and not failed else "partial" if ok else "failed", details={"ok": len(ok), "failed": len(failed), "skipped_existing": len(skipped)})
    active_candidates = ok + skipped_candidates
    if active_candidates:
        queue_rows = collect_queue_rows_with_fallback(client, active_candidates, text=active_candidates[0].request if active_candidates else text)
        if not queue_rows:
            return response(
                "unavailable",
                "queue_verification_failed",
                "Music rows may exist, but I could not verify their queue IDs. I will not claim them as a runnable/exportable batch.",
                queued_count=len(ok),
                failed=failed,
                skipped_existing=skipped,
            )
        export_item, export_row = verified_export_for_rows(queue_rows)
        if export_item and not ok:
            audit("enqueue_many", text=text, result="already_exported", details={"queue_id": export_item.get("queue_id")})
            return already_exported_response(export_item, text=text, row=export_row)
        batch = save_last_batch(active_candidates, text=text, slug=slug, queue_rows=queue_rows)
        fail_note = f" {len(failed)} failed to queue safely." if failed else ""
        skip_note = f" {len(skipped)} already existed and were not re-queued." if skipped else ""
        if not ok and skipped_candidates:
            return response(
                "answered",
                "already_in_queue",
                f"{len(skipped_candidates)} selected track(s) already exist in the music queue. Selected their queue row(s) for the next `music run`. Not downloaded/exported yet.{fail_note}",
                queued_count=0,
                failed=failed,
                skipped_existing=skipped,
                batch_id=batch["batch_id"],
                queue_ids=batch["queue_ids"],
                export_path_example=f"/mnt/dropoff/music/{slug}/",
            )
        return response(
            "answered",
            "queued",
            f"Queued {len(ok)} track(s). Not downloaded/exported yet. Say `music run` to process.{skip_note}{fail_note}",
            queued_count=len(ok),
            failed=failed,
            skipped_existing=skipped,
            batch_id=batch["batch_id"],
            queue_ids=batch["queue_ids"],
            export_path_example=f"/mnt/dropoff/music/{slug}/",
        )
    return response("unavailable", "deterministic_unavailable", "I could not add those tracks to the music queue safely.", failed=failed)


def handle_pending_followup(text: str, pending: dict[str, Any], *, client: ZephyMusicClient, dry_run: bool) -> dict[str, Any] | None:
    action, value = parse_followup_selection(text, pending)
    if not action:
        return None
    if action == "cancel":
        clear_pending()
        audit("cancel", text=text, result="ok")
        return response("answered", "cancelled", "Cancelled the pending music choice.")
    if pending.get("type") == "choices" and action in {"pick", "limit"}:
        idx = int(value or 0) - 1
        candidates = pending.get("candidates") or []
        if idx < 0 or idx >= len(candidates):
            audit("pick", text=text, result="bad_number")
            return response("clarification_needed", "clarification_needed", f"Pick a number from 1 to {len(candidates)}.")
        c = MusicCandidate(**candidates[idx])
        clear_pending()
        return enqueue_candidate(c, text=text, client=client, dry_run=dry_run)
    if pending.get("type") != "preview":
        return None
    preview = dict(pending)
    if action in {"allow_mv", "allow_broadcast"}:
        preview = update_preview_permissions(
            preview,
            allow_mv=action == "allow_mv",
            allow_broadcast=action == "allow_broadcast",
        )
        if not dry_run:
            save_preview(preview)
        audit("preview_update", text=text, result=action, details={"accepted": len(preview.get("accepted") or []), "skipped": len(preview.get("skipped") or [])})
        return response(
            "clarification_needed",
            "preview_ready",
            format_preview(preview),
            pending_expires_at=preview["expires_at"],
            accepted_count=len(preview.get("accepted") or []),
            skipped_count=len(preview.get("skipped") or []),
        )
    accepted = [MusicCandidate(**c) for c in preview.get("accepted", [])]
    if not accepted:
        return response("clarification_needed", "preview_empty", "I do not have safe clean-audio candidates queued in the preview. Try `MV ok`, `broadcast ok`, or send specific songs.")
    if action == "all":
        count = len(accepted)
    elif action == "limit":
        count = min(int(value or 0), len(accepted))
    else:
        count = min(int(preview.get("default_limit") or len(accepted)), len(accepted))
    if count <= 0:
        return response("clarification_needed", "clarification_needed", f"Pick a number from 1 to {len(accepted)}, or reply `all`.")
    selected = accepted[:count]
    if not dry_run:
        clear_pending()
    return enqueue_many(
        selected,
        text=str(preview.get("request") or text),
        slug=safe_slug(str(preview.get("export_slug") or export_slug_for_request(str(preview.get("request") or text), selected))),
        client=client,
        dry_run=dry_run,
    )


def handle_text(text: str, *, signal: bool = False, dry_run: bool = False, client: ZephyMusicClient | None = None) -> dict[str, Any]:
    ks = kill_state()
    if not ks["enabled"]:
        audit("blocked", text=text, result="disabled")
        return response("blocked", "blocked", "Music downloader is disabled.")
    if signal and not ks["allow_signal"]:
        audit("blocked", text=text, result="signal_disabled")
        return response("blocked", "blocked", "Music downloader Signal access is disabled.")

    client = client or ZephyMusicClient()
    cmd, arg = strip_music_prefix(text)
    pending = load_pending()

    if pending:
        followup = handle_pending_followup(text, pending, client=client, dry_run=dry_run)
        if followup:
            return followup
    elif is_authorization_followup_text(text):
        audit("authorization", text=text, result="no_pending")
        return response(
            "clarification_needed",
            "no_pending_music_authorization",
            "No pending music authorization is waiting. Send the music request again first, then reply `MV ok` or `broadcast ok` from that prompt.",
        )

    if cmd == "unknown" and not looks_like_music_request(text):
        return response("unavailable", "not_music", "That does not look like a music downloader request.")

    try:
        if cmd == "status":
            data = client.status()
            audit("status", text=text, result="ok")
            return response("answered", "deterministic_answered", format_status(data) + format_last_status_suffix(), status_data=data)
        if cmd == "last":
            payload = load_json(LAST_TERMINAL_RESULT, None)
            audit("last", text=text, result="ok" if isinstance(payload, dict) else "missing")
            return response("answered", "deterministic_answered", format_last_terminal_result(payload), last_terminal_result=payload)
        if cmd == "retry":
            queue_id = queue_id_from_retry_arg(arg)
            if not queue_id:
                audit("retry", text=text, result="missing_queue_id")
                return response("clarification_needed", "retry_needs_queue_id", "Tell me which music row to retry, like `music retry <queue_id>` or `music retry last`.")
            return retry_queue_row(queue_id, text=text, client=client)
        if cmd in {"recent", "failures", "partials"}:
            rows = client.rows(cmd)
            audit(cmd, text=text, result="ok", details={"count": len(rows)})
            return response("answered", "deterministic_answered", format_rows(cmd, rows), rows=rows)
        if cmd == "alternatives":
            query = arg
            if not query and isinstance(pending, dict):
                query = str(pending.get("request") or "")
            if not query:
                audit("alternatives", text=text, result="missing_query")
                return response("clarification_needed", "alternatives_need_query", "Tell me what to search, like `music alternatives ILLIT it's me`.")
            candidates, skipped = audio_safe_candidates_for_query(query, client, limit=10)
            if not candidates:
                audit("alternatives", text=text, result="no_audio_safe", details={"skipped": len(skipped)})
                return response("clarification_needed", "no_audio_safe_candidates", format_no_audio_safe(query, skipped), skipped=skipped[:10])
            pending_data = {"expires_at": int(time.time()) + TTL_SECONDS}
            if not dry_run:
                pending_data = save_pending(candidates, text=query)
            audit("alternatives", text=text, result="pending_choices_dry_run" if dry_run else "pending_choices", details={"count": len(candidates), "skipped": len(skipped)})
            return response(
                "clarification_needed",
                "audio_alternatives_ready",
                format_choice_lines(candidates, intro="I found audio-safe alternatives. Reply `music pick <number>`:"),
                pending_expires_at=pending_data["expires_at"],
                candidates=[c.compact() for c in candidates[:5]],
                skipped=skipped[:10],
            )
        if cmd == "cancel":
            clear_pending()
            audit("cancel", text=text, result="ok")
            return response("answered", "cancelled", "Cancelled the pending music choice.")
        if cmd == "pick":
            pending = load_pending()
            if not pending:
                audit("pick", text=text, result="no_pending")
                return response("clarification_needed", "clarification_needed", "No pending music choices. Send `music add <artist/title/link>` first.")
            try:
                idx = int(arg) - 1
            except ValueError:
                idx = -1
            candidates = pending.get("candidates") or []
            if idx < 0 or idx >= len(candidates):
                audit("pick", text=text, result="bad_number")
                return response("clarification_needed", "clarification_needed", f"Pick a number from 1 to {len(candidates)}.")
            c = MusicCandidate(**candidates[idx])
            clear_pending()
            return enqueue_candidate(c, text=text, client=client, dry_run=dry_run)
        if cmd == "run":
            if not ks["allow_run"]:
                audit("run", text=text, result="run_disabled")
                return response("blocked", "blocked", "Music queue run access is disabled.")
            if dry_run:
                audit("run_dry_run", text=text, result="dry_run")
                return response("answered", "run_dry_run", "Would run the music queue through safe-run-download-queue.ps1.")
            batch = load_active_batch()
            if not isinstance(batch, dict):
                historical = load_historical_last_batch()
                export = (historical.get("export") if isinstance(historical, dict) else {}) or {}
                if export.get("exported") or export.get("already_exported"):
                    items = (export.get("exported") or []) + (export.get("already_exported") or [])
                    return response(
                        "answered",
                        "old_batch_already_exported",
                        "No fresh music run target is recorded. The historical last batch is already exported; I will not run or claim a new export from it. "
                        + format_export_items(items),
                        export={
                            "status": "old_batch_already_exported",
                            "batch_id": historical.get("batch_id") if isinstance(historical, dict) else None,
                            "exported": [],
                            "already_exported": items,
                            "failed": [],
                        },
                    )
                return response(
                    "clarification_needed",
                    "no_active_music_target",
                    "No active queued music selection is recorded. Pick or queue a track first; I will not run against stale music history.",
                )
            queue_ids = [str(q) for q in batch.get("queue_ids", []) if str(q)]
            pre_rows = client.rows_by_queue_ids(queue_ids) if queue_ids else []
            pre_rows = annotate_rows_with_candidate_policy(pre_rows, batch)
            pre_rows = annotate_skip_diagnostics(pre_rows, client)
            export_item, export_row = verified_export_for_rows(pre_rows)
            if export_item and not any(row_has_pending_work(r) for r in pre_rows):
                clear_active_run_target(batch)
                audit("run", text=text, result="already_exported", details={"queue_ids": queue_ids})
                return already_exported_response(export_item, text=text, row=export_row, persist=True)
            mv_blocked_rows = [r for r in pre_rows if row_mv_audio_block_reason(r)]
            if pre_rows and len(mv_blocked_rows) == len(pre_rows) and not any(row_has_completed_file(r) for r in pre_rows):
                audit("run", text=text, result="mv_audio_blocked", details={"queue_ids": queue_ids})
                return mv_audio_blocked_terminal(pre_rows, text=text, batch=batch)
            if pre_rows and not any(row_has_pending_work(r) or row_has_completed_file(r) for r in pre_rows):
                export = {
                    "status": "no_completed",
                    "batch_id": batch.get("batch_id"),
                    "export_dir": str(Path(load_config()["dropoff_music_dir"]) / safe_slug(str(batch.get("export_slug") or "music"), "music")),
                    "exported": [],
                    "already_exported": [],
                    "failed": [],
                    "rows": pre_rows,
                }
                persist_batch({**batch, "export": export})
                audit("run", text=text, result="no_retryable_pending_work", details={"queue_ids": queue_ids})
                return no_completed_terminal(export, text=text, runner_started=False)
            if isinstance(batch, dict):
                record_transition(batch, "runner_started")
            try:
                result = client.run_safe()
            except UnicodeDecodeError as exc:
                current = load_active_batch() or batch
                if isinstance(current, dict):
                    record_transition(current, "runner_decode_warning", error=sanitize_diagnostic(str(exc), limit=300))
                    record_transition(load_active_batch() or current, "runner_failed", returncode=None)
                audit("run", text=text, result="runner_decode_warning", details={"error": sanitize_diagnostic(str(exc), limit=300)})
                terminal = response(
                    "unavailable",
                    "runner_decode_warning",
                    "Music safe runner produced undecodable output, but I caught it and did not rerun. No export was claimed; say `music last` for this terminal result.",
                    terminal_status="runner_decode_warning",
                )
                return persist_terminal_result(terminal, text=text, terminal_status="runner_decode_warning")
            ok = int(result.get("returncode", 1)) == 0
            decode_warning = bool(result.get("decode_warning"))
            failure_reason = runner_failure_reason(result)
            audit("run", text=text, result="decode_warning" if decode_warning else "ok" if ok else "failed", details={
                "returncode": result.get("returncode"),
                "decode_warning": decode_warning,
                "runner_failure_reason": failure_reason,
                "stdout_tail": sanitize_diagnostic(result.get("stdout_tail"), limit=500),
                "stderr_tail": sanitize_diagnostic(result.get("stderr_tail"), limit=500),
            })
            if isinstance(batch, dict):
                current = load_active_batch() or batch
                if decode_warning:
                    current = record_transition(current, "runner_decode_warning", returncode=result.get("returncode"))
                details = {"returncode": result.get("returncode")}
                if failure_reason:
                    details["runner_failure_reason"] = failure_reason
                record_transition(current, "runner_done" if ok else "runner_failed", **details)
            if ok:
                export = export_completed_batch(client, runner_result=result)
                if export.get("status") in {"ok", "partial"}:
                    exported = export.get("exported") or []
                    fail_note = " Some exports failed, but Zephy’s copy is intact." if export.get("failed") else ""
                    terminal = response(
                        "answered",
                        "safe_runner_completed_exported",
                        f"Music safe runner completed. Exported {len(exported)} new file(s) to {export.get('export_dir')}: {format_export_items(exported)}.{fail_note}",
                        export=export,
                        terminal_status="exported_new",
                    )
                    return persist_terminal_result(terminal, text=text, terminal_status="exported_new")
                if export.get("status") in {"already_exported", "already_exported_partial"}:
                    already = export.get("already_exported") or []
                    fail_note = " Some exports failed, but Zephy’s copy is intact." if export.get("failed") else ""
                    terminal = response(
                        "answered",
                        "safe_runner_completed_already_exported",
                        f"Music safe runner completed. The completed file(s) were already present in Dropoff with matching size: {format_export_items(already)}.{fail_note}",
                        export=export,
                        terminal_status="already_exported",
                    )
                    return persist_terminal_result(terminal, text=text, terminal_status="already_exported")
                if export.get("status") == "failed":
                    terminal = response(
                        "unavailable",
                        "export_failed",
                        "Music safe runner completed, but export to Dropoff failed: copy failed or exported file was zero bytes. Zephy's copy is still intact.",
                        export=export,
                        terminal_status="runner_done",
                    )
                    return persist_terminal_result(terminal, text=text, terminal_status="runner_done")
                return no_completed_terminal(export, text=text)
            if int(result.get("returncode", 1)) == 2:
                terminal = response("unavailable", "already_running", "Music queue is already running.", terminal_status="runner_failed")
                return persist_terminal_result(terminal, text=text, terminal_status="runner_failed")
            terminal = response("unavailable", "deterministic_unavailable", "Music safe runner failed or was unavailable.", terminal_status="runner_failed")
            return persist_terminal_result(terminal, text=text, terminal_status="runner_failed")

        if cmd == "add" and is_playlist_request(text):
            preview, reason = build_playlist_preview(text, client)
            if not preview:
                audit("clarification", text=text, result="playlist_unavailable", details={"reason": reason})
                return response("clarification_needed", "needs_clarification", reason)
            if not dry_run:
                save_preview(preview)
            audit("preview", text=text, result="playlist_preview", details={"accepted": len(preview.get("accepted") or []), "skipped": len(preview.get("skipped") or [])})
            return response(
                "clarification_needed",
                "preview_ready",
                format_preview(preview),
                pending_expires_at=preview["expires_at"],
                accepted_count=len(preview.get("accepted") or []),
                skipped_count=len(preview.get("skipped") or []),
                preview=preview,
            )

        if cmd == "add" and wants_broad_playlist(text):
            preview = build_broad_preview(text, client)
            if not dry_run:
                save_preview(preview)
            audit("preview", text=text, result="broad_preview", details={"accepted": len(preview.get("accepted") or []), "skipped": len(preview.get("skipped") or [])})
            return response(
                "clarification_needed",
                "preview_ready",
                format_preview(preview),
                pending_expires_at=preview["expires_at"],
                accepted_count=len(preview.get("accepted") or []),
                skipped_count=len(preview.get("skipped") or []),
                preview=preview,
            )

        mode, candidate, candidates, reason = resolve_add_request(arg or text, client)
        if mode == "candidate" and candidate:
            return enqueue_candidate(candidate, text=text, client=client, dry_run=dry_run)
        if mode == "ambiguous" and candidates:
            pending = {"expires_at": int(time.time()) + TTL_SECONDS}
            if not dry_run:
                pending = save_pending(candidates, text=text)
            audit("clarify", text=text, result="pending_choices_dry_run" if dry_run else "pending_choices", details={"count": len(candidates)})
            return response(
                "clarification_needed",
                "clarification_needed",
                format_choice_lines(candidates, intro="I found a few audio-safe music matches. Reply `music pick <number>`:"),
                pending_expires_at=pending["expires_at"],
                candidates=[c.compact() for c in candidates[:5]],
            )
        if mode == "no_audio_safe":
            audit("clarify", text=text, result="no_audio_safe")
            details: dict[str, Any] = {"answer": reason, "skipped": []}
            try:
                parsed = json.loads(reason)
                if isinstance(parsed, dict):
                    details = parsed
            except json.JSONDecodeError:
                pass
            skipped = list(details.get("skipped") or [])
            existing_candidates = candidates_from_skipped_items(skipped, arg or text)
            export_item, export_row = existing_export_for_candidates(client, existing_candidates, text=arg or text)
            if export_item:
                audit("clarify", text=text, result="already_exported", details={"queue_id": export_item.get("queue_id")})
                return already_exported_response(export_item, text=text, row=export_row)
            pending_auth = {"expires_at": int(time.time()) + TTL_SECONDS}
            if skipped and not dry_run:
                pending_auth = save_preview(preview_from_skipped(arg or text, skipped))
            return response(
                "clarification_needed",
                "no_audio_safe_candidates",
                str(details.get("answer") or reason),
                pending_expires_at=pending_auth["expires_at"],
                skipped=skipped[:10],
            )
        if mode == "rejected_source":
            audit("rejected_source", text=text, result="source_policy", details={"reason": reason})
            return response("clarification_needed", "source_rejected", f"I won't queue that direct video as a download output: {reason} Send individual clean audio tracks or a playlist link I can inspect.")
        audit("clarify", text=text, result="too_vague", details={"reason": reason})
        return response("clarification_needed", "clarification_needed", "I need an artist/title, a link, or a more specific lyrics fragment for that music request.")
    except Exception as exc:
        audit("error", text=text, result=type(exc).__name__)
        return response("unavailable", "deterministic_unavailable", "Music downloader is unavailable right now.")


def run_selftest() -> dict[str, Any]:
    class FakeClient(ZephyMusicClient):
        def __init__(self) -> None:
            pass
        def metadata(self, url: str) -> dict[str, Any]:
            return {"title": "Artist - Linked Song", "uploader": "Artist"}
        def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
            return [
                {"title": "Some Artist - Some Title", "uploader": "Some Artist - Topic", "webpage_url": "https://youtu.be/abc", "duration": 200},
                {"title": "Other Artist - Some Title live", "uploader": "Other Artist", "webpage_url": "https://youtu.be/def", "duration": 210},
            ]
        def enqueue(self, c: MusicCandidate, *, priority: int = 50) -> dict[str, Any]:
            return {"returncode": 0, "stdout": f"ADDED: {c.artist} - {c.title}", "stderr": ""}
        def latest_rows(self, candidates: list[MusicCandidate], *, request: str = "") -> list[dict[str, Any]]:
            return [
                {
                    "queue_id": f"selftest-{i}",
                    "created_at": now_iso(),
                    "request": request,
                    "artist": c.artist,
                    "title": c.title,
                    "want_mp4": str(c.want_mp4).lower(),
                    "want_mp3": str(c.want_mp3).lower(),
                    "mp4_status": "pending" if c.want_mp4 else "skipped",
                    "mp3_status": "pending" if c.want_mp3 else "skipped",
                    "mp4_path": "",
                    "mp3_path": "",
                    "error": "",
                }
                for i, c in enumerate(candidates, 1)
            ]
        def status(self) -> dict[str, Any]:
            return {"exists": True, "total": 1, "pending": 1, "failed": 0, "running": 0, "lock": False, "counts": {"pending/pending": 1}}
        def rows(self, mode: str, limit: int = 10) -> list[dict[str, Any]]:
            return [{"artist": "IU", "title": "Good Day", "mp4_status": "done", "mp3_status": "done", "error": ""}]
        def run_safe(self) -> dict[str, Any]:
            return {"returncode": 0, "stdout": "OK", "stderr": ""}
        def rows_by_queue_ids(self, queue_ids: list[str]) -> list[dict[str, Any]]:
            return []

    fc = FakeClient()
    tests = [
        ("get IU good day", "queued"),
        ("add BigBang Lies", "queued"),
        ("download cannon d piano version", "queued"),
        ("music add some title", "clarification_needed"),
        ("music status", "deterministic_answered"),
        ("music recent", "deterministic_answered"),
        ("music run", "no_completed_files"),
    ]
    rows = []
    global PENDING, AUDIT, LAST_BATCH, ACTIVE_RUN_TARGET, LAST_TERMINAL_RESULT, BATCH_DIR
    old_pending, old_audit, old_last_batch, old_active_run_target, old_last_terminal_result, old_batch_dir = (
        PENDING, AUDIT, LAST_BATCH, ACTIVE_RUN_TARGET, LAST_TERMINAL_RESULT, BATCH_DIR
    )
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        PENDING = base / "pending.json"
        AUDIT = base / "audit.jsonl"
        LAST_BATCH = base / "last_batch.json"
        ACTIVE_RUN_TARGET = base / "active_run_target.json"
        LAST_TERMINAL_RESULT = base / "last_terminal_result.json"
        BATCH_DIR = base / "batches"
        try:
            for text, expected in tests:
                result = handle_text(text, signal=True, client=fc, dry_run=False)
                rows.append({"text": text, "expected": expected, "observed": result.get("route_result"), "pass": result.get("route_result") == expected})
        finally:
            PENDING, AUDIT, LAST_BATCH, ACTIVE_RUN_TARGET, LAST_TERMINAL_RESULT, BATCH_DIR = (
                old_pending, old_audit, old_last_batch, old_active_run_target, old_last_terminal_result, old_batch_dir
            )
    return {"overall_status": "pass" if all(r["pass"] for r in rows) else "fail", "results": rows}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scoped Zephy1 music downloader adapter")
    sub = parser.add_subparsers(dest="cmd")
    h = sub.add_parser("handle")
    h.add_argument("--text", required=True)
    h.add_argument("--signal", action="store_true")
    h.add_argument("--dry-run", action="store_true")
    h.add_argument("--json", action="store_true")
    for name in ("status", "recent", "failures", "partials", "run", "last"):
        p = sub.add_parser(name)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--json", action="store_true")
    a = sub.add_parser("alternatives")
    a.add_argument("query", nargs="*")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--json", action="store_true")
    r = sub.add_parser("retry")
    r.add_argument("queue_id")
    r.add_argument("--json", action="store_true")
    p = sub.add_parser("selftest")
    p.add_argument("--json", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.cmd == "selftest":
        result = run_selftest()
    elif args.cmd in {"status", "recent", "failures", "partials", "run", "last"}:
        result = handle_text(f"music {args.cmd}", dry_run=getattr(args, "dry_run", False))
    elif args.cmd == "alternatives":
        result = handle_text(f"music alternatives {' '.join(args.query)}", dry_run=getattr(args, "dry_run", False))
    elif args.cmd == "retry":
        result = handle_text(f"music retry {args.queue_id}")
    elif args.cmd == "handle":
        result = handle_text(args.text, signal=args.signal, dry_run=args.dry_run)
    else:
        raise SystemExit("command required")
    if args.json or getattr(args, "json", False):
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(result.get("answer_text") or result.get("overall_status") or result)
    if result.get("overall_status"):
        return 0 if result["overall_status"] == "pass" else 1
    return 0 if result.get("status") in {"answered", "blocked", "clarification_needed", "unavailable"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
