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
from typing import Any
from urllib.parse import urlparse


WORKSPACE = Path("/home/tori/.openclaw/workspace")
CONFIG = WORKSPACE / "config/music_downloader.json"
STATE_DIR = WORKSPACE / "runtime/local/music-downloader"
PENDING = STATE_DIR / "pending.json"
AUDIT = STATE_DIR / "audit.jsonl"
DISABLE = STATE_DIR / "DISABLE"
DISABLE_SIGNAL = STATE_DIR / "DISABLE_SIGNAL"
DISABLE_RUN = STATE_DIR / "DISABLE_RUN"

REMOTE_ROOT = r"Z:\music"
REMOTE_QUEUE = rf"{REMOTE_ROOT}\manifests\download_queue.csv"
REMOTE_ADD = rf"{REMOTE_ROOT}\tools\add-download-queue.ps1"
REMOTE_SAFE_RUN = rf"{REMOTE_ROOT}\tools\safe-run-download-queue.ps1"
REMOTE_LOCK = rf"{REMOTE_ROOT}\manifests\download_queue.lock"

OWNER_SOURCE = "+15714430537"
OWNER_TARGET = "+17577530396"

TTL_SECONDS = 20 * 60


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

MUSIC_COMMAND_RE = re.compile(
    r"^\s*(music\s+)?(?P<cmd>add|download|get|status|run|pick|cancel|recent|failures|partials)\b",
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
    return {
        "enabled": bool(data.get("enabled", True)),
        "allow_signal": bool(data.get("allow_signal", True)),
        "allow_run": bool(data.get("allow_run", True)),
        "ssh_host": str(data.get("ssh_host") or "zephyrus"),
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


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def encode_pwsh(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def run_ssh_pwsh(script: str, *, timeout: int = 45, ssh_host: str | None = None) -> subprocess.CompletedProcess[str]:
    host = ssh_host or load_config()["ssh_host"]
    return subprocess.run(
        ["ssh", host, "pwsh", "-NoLogo", "-NoProfile", "-EncodedCommand", encode_pwsh(script)],
        cwd=WORKSPACE,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


@dataclass
class MusicCandidate:
    artist: str
    title: str
    request: str
    want_mp3: bool = True
    want_mp4: bool = True
    mp3_query: str = ""
    mp4_query: str = ""
    confidence: float = 0.0
    source: str = "deterministic"
    url: str = ""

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
$rows | Select-Object queue_id,created_at,request,artist,title,year,want_mp4,want_mp3,mp4_status,mp3_status,error | ConvertTo-Json -Depth 6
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

    def run_safe(self) -> dict[str, Any]:
        script = rf"& {ps_quote(REMOTE_SAFE_RUN)}"
        proc = run_ssh_pwsh(script, timeout=900, ssh_host=self.ssh_host)
        return {"returncode": proc.returncode, "stdout": (proc.stdout or "").strip()[-1000:], "stderr": (proc.stderr or "").strip()[-1000:]}

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        query = clean_text(query)
        if not query:
            return []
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

    def metadata(self, url: str) -> dict[str, Any]:
        script = rf"yt-dlp --dump-single-json --no-playlist {ps_quote(url)}"
        proc = run_ssh_pwsh(script, timeout=40, ssh_host=self.ssh_host)
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            return {}
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            return {}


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
        m = re.match(r"^(status|run|cancel|recent|failures|partials)\b\s*(.*)$", rest, re.IGNORECASE)
        if m:
            return m.group(1).lower(), m.group(2).strip()
        m = re.match(r"^pick\s+(\d+)\b", rest, re.IGNORECASE)
        if m:
            return "pick", m.group(1)
        return "add", rest
    m = re.match(r"^(download|get|add)\b\s*(.*)$", raw, re.IGNORECASE)
    if m:
        return "add", m.group(2).strip()
    return "unknown", raw


def looks_like_music_request(text: str) -> bool:
    raw = text.strip()
    if not raw:
        return False
    if raw.lower().startswith("music "):
        return True
    m = re.match(r"^(download|get|add)\b\s+(.+)$", raw, re.IGNORECASE)
    if not m:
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
    want_mp4 = True
    if re.search(r"\b(mp3 only|audio only|song only|no video|without video)\b", low):
        want_mp4 = False
        want_mp3 = True
    if re.search(r"\b(mp4 only|video only|mv only|music video only|no audio|no mp3)\b", low):
        want_mp3 = False
        want_mp4 = True
    return want_mp3, want_mp4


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
            mp4_query=query,
            confidence=0.86,
            source="known_title",
        )
    return None


def candidate_from_metadata(url: str, meta: dict[str, Any], request: str) -> MusicCandidate:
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
        mp4_query=safe_url,
        confidence=0.92 if meta else 0.82,
        source="direct_link",
        url=safe_url,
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
    out: list[MusicCandidate] = []
    want_mp3, want_mp4 = parse_wants(request)
    for item in items[:5]:
        raw_title = clean_text(str(item.get("title") or ""))
        if not raw_title:
            continue
        url = scrub_url(str(item.get("webpage_url") or item.get("url") or ""))
        artist, title = parse_result_title(raw_title, str(item.get("uploader") or item.get("channel") or ""))
        out.append(MusicCandidate(
            artist=artist,
            title=title,
            request=clean_text(request),
            want_mp3=want_mp3,
            want_mp4=want_mp4,
            mp3_query=url or clean_text(query),
            mp4_query=url or clean_text(query),
            confidence=score_candidate(query, raw_title),
            source="ytsearch",
            url=url,
        ))
    return out


def resolve_add_request(text: str, client: ZephyMusicClient | None = None) -> tuple[str, MusicCandidate | None, list[MusicCandidate], str]:
    request = clean_text(text)
    cleaned = trim_noise(text)
    urls = URL_RE.findall(text)
    client = client or ZephyMusicClient()
    if urls:
        url = scrub_url(urls[0])
        meta = client.metadata(url)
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

    items = client.search(cleaned)
    candidates = candidates_from_search(cleaned, items, request)
    if candidates:
        # Title-only or lyric-fragment search is intentionally confirmation-gated.
        return "ambiguous", None, candidates, "search candidates need confirmation"
    return "too_vague", None, [], "no resolvable artist/title/link"


def save_pending(candidates: list[MusicCandidate], *, text: str) -> dict[str, Any]:
    pending_candidates = []
    for c in candidates[:5]:
        data = asdict(c)
        data["request"] = clean_text(f"{c.artist} {c.title}") or "Signal music request"
        pending_candidates.append(data)
    pending = {
        "created_at": now_iso(),
        "expires_at": int(time.time()) + TTL_SECONDS,
        "request_sha256": sha256_text(text),
        "candidates": pending_candidates,
    }
    write_json(PENDING, pending)
    return pending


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
        suffix = f" ({err[:80]})" if err and label == "failures" else ""
        lines.append(f"{i}. {artist} - {title}: mp4={mp4}, mp3={mp3}{suffix}")
    return "\n".join(lines)


def enqueue_candidate(c: MusicCandidate, *, text: str, client: ZephyMusicClient | None = None, dry_run: bool = False) -> dict[str, Any]:
    client = client or ZephyMusicClient()
    if dry_run:
        audit("enqueue_dry_run", text=text, result="dry_run", details=c.compact())
        return response("answered", "queued_dry_run", f"Would queue: {c.artist} - {c.title}", candidate=c.compact())
    result = client.enqueue(c)
    ok = int(result.get("returncode", 1)) == 0
    audit("enqueue", text=text, result="ok" if ok else "failed", details={
        "artist": c.artist, "title": c.title, "want_mp3": c.want_mp3, "want_mp4": c.want_mp4,
        "stdout": clean_text(str(result.get("stdout") or ""))[:120],
    })
    if ok:
        return response(
            "answered",
            "queued",
            f"Queued music: {c.artist} - {c.title}. mp3={str(c.want_mp3).lower()} mp4={str(c.want_mp4).lower()}",
            candidate=c.compact(),
        )
    return response("unavailable", "deterministic_unavailable", "I could not add that to the music queue safely.", remote_tail=clean_text(str(result.get("stderr") or result.get("stdout") or ""))[:200])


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

    if cmd == "unknown" and not looks_like_music_request(text):
        return response("unavailable", "not_music", "That does not look like a music downloader request.")

    try:
        if cmd == "status":
            data = client.status()
            audit("status", text=text, result="ok")
            return response("answered", "deterministic_answered", format_status(data), status_data=data)
        if cmd in {"recent", "failures", "partials"}:
            rows = client.rows(cmd)
            audit(cmd, text=text, result="ok", details={"count": len(rows)})
            return response("answered", "deterministic_answered", format_rows(cmd, rows), rows=rows)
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
            result = client.run_safe()
            ok = int(result.get("returncode", 1)) == 0
            audit("run", text=text, result="ok" if ok else "failed", details={"returncode": result.get("returncode")})
            if ok:
                return response("answered", "safe_runner_started", "Music safe runner completed. Check `music status` or `music recent` for results.")
            if int(result.get("returncode", 1)) == 2:
                return response("unavailable", "already_running", "Music queue is already running.")
            return response("unavailable", "deterministic_unavailable", "Music safe runner failed or was unavailable.")

        mode, candidate, candidates, reason = resolve_add_request(arg or text, client)
        if mode == "candidate" and candidate:
            return enqueue_candidate(candidate, text=text, client=client, dry_run=dry_run)
        if mode == "ambiguous" and candidates:
            pending = {"expires_at": int(time.time()) + TTL_SECONDS}
            if not dry_run:
                pending = save_pending(candidates, text=text)
            audit("clarify", text=text, result="pending_choices_dry_run" if dry_run else "pending_choices", details={"count": len(candidates)})
            lines = ["I found a few possible music matches. Reply `music pick <number>`:"]
            for i, c in enumerate(candidates[:5], 1):
                lines.append(f"{i}. {c.artist} - {c.title}")
            lines.append("Or reply `music cancel`.")
            return response("clarification_needed", "clarification_needed", "\n".join(lines), pending_expires_at=pending["expires_at"], candidates=[c.compact() for c in candidates[:5]])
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
                {"title": "Some Artist - Some Title", "uploader": "Some Artist", "webpage_url": "https://youtu.be/abc"},
                {"title": "Other Artist - Some Title live", "uploader": "Other Artist", "webpage_url": "https://youtu.be/def"},
            ]
        def enqueue(self, c: MusicCandidate, *, priority: int = 50) -> dict[str, Any]:
            return {"returncode": 0, "stdout": f"ADDED: {c.artist} - {c.title}", "stderr": ""}
        def status(self) -> dict[str, Any]:
            return {"exists": True, "total": 1, "pending": 1, "failed": 0, "running": 0, "lock": False, "counts": {"pending/pending": 1}}
        def rows(self, mode: str, limit: int = 10) -> list[dict[str, Any]]:
            return [{"artist": "IU", "title": "Good Day", "mp4_status": "done", "mp3_status": "done", "error": ""}]
        def run_safe(self) -> dict[str, Any]:
            return {"returncode": 0, "stdout": "OK", "stderr": ""}

    fc = FakeClient()
    tests = [
        ("get IU good day", "queued"),
        ("add BigBang Lies", "queued"),
        ("download cannon d piano version", "queued"),
        ("music add some title", "clarification_needed"),
        ("music status", "deterministic_answered"),
        ("music recent", "deterministic_answered"),
        ("music run", "safe_runner_started"),
    ]
    rows = []
    global PENDING, AUDIT
    old_pending, old_audit = PENDING, AUDIT
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        PENDING = base / "pending.json"
        AUDIT = base / "audit.jsonl"
        try:
            for text, expected in tests:
                result = handle_text(text, signal=True, client=fc, dry_run=False)
                rows.append({"text": text, "expected": expected, "observed": result.get("route_result"), "pass": result.get("route_result") == expected})
        finally:
            PENDING, AUDIT = old_pending, old_audit
    return {"overall_status": "pass" if all(r["pass"] for r in rows) else "fail", "results": rows}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scoped Zephy1 music downloader adapter")
    sub = parser.add_subparsers(dest="cmd")
    h = sub.add_parser("handle")
    h.add_argument("--text", required=True)
    h.add_argument("--signal", action="store_true")
    h.add_argument("--dry-run", action="store_true")
    h.add_argument("--json", action="store_true")
    for name in ("status", "recent", "failures", "partials", "run"):
        p = sub.add_parser(name)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--json", action="store_true")
    p = sub.add_parser("selftest")
    p.add_argument("--json", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.cmd == "selftest":
        result = run_selftest()
    elif args.cmd in {"status", "recent", "failures", "partials", "run"}:
        result = handle_text(f"music {args.cmd}", dry_run=getattr(args, "dry_run", False))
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
