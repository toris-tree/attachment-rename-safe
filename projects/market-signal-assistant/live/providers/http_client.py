from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
import csv
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.request


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class FetchResult:
    ok: bool
    status: str
    source: str
    fetched_at: str | None
    cached: bool
    stale: bool
    data: Any = None
    error: str | None = None
    provider: str | None = None
    data_type: str | None = None
    age_seconds: float | None = None
    confidence: str = "none"

    @property
    def available(self) -> bool:
        return bool(self.ok and not self.stale)

    @property
    def source_url(self) -> str:
        return self.source

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


ProviderResult = FetchResult


class ProviderConfig:
    def __init__(self, path: str | Path = "config/data_providers.json"):
        self.path = Path(path)
        if not self.path.exists():
            alt = Path(__file__).resolve().parents[2] / "config" / "data_providers.json"
            self.path = alt if alt.exists() else self.path
        self.raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.external_calls_enabled = bool(self.raw.get("external_calls_enabled", False))
        self.fail_closed = bool(self.raw.get("fail_closed", True))
        self.timeout_seconds = float(self.raw.get("timeout_seconds", self.raw.get("default_timeout_seconds", 10)))
        self.retries = int(self.raw.get("retries", 1))
        self.retry_backoff_seconds = float(self.raw.get("retry_backoff_seconds", 0.25))
        self.default_cache_ttl_seconds = int(self.raw.get("default_cache_ttl_seconds", 900))
        self.stale_after_seconds = self.raw.get("stale_after_seconds", {})
        self.providers = self.raw.get("providers", {})
        self.cache_dir = Path(self.raw.get("cache_dir", "state/provider_cache"))
        if not self.cache_dir.is_absolute():
            self.cache_dir = self.path.parent.parent / self.cache_dir

    def provider(self, name: str) -> dict[str, Any]:
        return dict(self.providers.get(name, {}))

    def provider_enabled(self, name: str) -> bool:
        p = self.provider(name)
        if not bool(p.get("enabled", False)):
            return False
        key_env = p.get("api_key_env")
        ua_env = p.get("user_agent_env")
        if key_env and not self.api_key(name):
            return False
        if ua_env and not (os.environ.get(ua_env) or p.get("user_agent")):
            return False
        return True

    def _env_file_value(self, name: str, env_name: str) -> str | None:
        p = self.provider(name)
        env_file = p.get("env_file")
        if not env_file:
            return None
        raw_path = Path(str(env_file)).expanduser()
        candidates = [raw_path] if raw_path.is_absolute() else []
        if not raw_path.is_absolute():
            project_root = self.path.parent.parent
            candidates.extend([
                project_root / raw_path,
                project_root.parent.parent / raw_path,
                Path.cwd() / raw_path,
            ])
        for path in candidates:
            if not path.exists():
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if "=" in s:
                    key, value = s.split("=", 1)
                    if key.strip() == env_name:
                        return value.strip().strip('"').strip("'") or None
                if env_name == "MASSIVE_API_KEY" and s.lower().startswith("authorization:"):
                    value = s.split(":", 1)[1].strip()
                    if value.lower().startswith("bearer "):
                        return value.split(None, 1)[1].strip() or None
        return None

    def ttl(self, name: str) -> int:
        p = self.provider(name)
        return int(p.get("cache_ttl_seconds", p.get("ttl_seconds", self.default_cache_ttl_seconds)))

    def data_type(self, name: str) -> str | None:
        return self.provider(name).get("data_type")

    def stale_after(self, name: str) -> int:
        dt = self.data_type(name)
        return int(self.stale_after_seconds.get(dt, self.ttl(name))) if dt else self.ttl(name)

    def user_agent(self, name: str) -> str:
        p = self.provider(name)
        env_name = p.get("user_agent_env")
        return os.environ.get(env_name or "") or str(p.get("user_agent") or "MarketSignalAssistant/0.1 observe-only contact=unset")

    def api_key(self, name: str) -> str | None:
        env_name = self.provider(name).get("api_key_env")
        if not env_name:
            return None
        return os.environ.get(env_name or "") or self._env_file_value(name, str(env_name)) or None


class HttpClient:
    def __init__(self, config: ProviderConfig | None = None, provider_name: str = "http"):
        self.config = config or ProviderConfig()
        self.provider_name = provider_name
        self.cache_dir = self.config.cache_dir / provider_name
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def cache_key(self, url: str, params: dict[str, Any] | None = None) -> str:
        query = urlencode(sorted((params or {}).items()), doseq=True)
        material = f"{url}?{query}" if query else url
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def cache_path(self, url: str, params: dict[str, Any] | None = None) -> Path:
        return self.cache_dir / f"{self.cache_key(url, params)}.json"

    def build_url(self, url: str, params: dict[str, Any] | None = None) -> str:
        if not params:
            return url
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}{urlencode(params, doseq=True)}"

    def _rate_limit_interval(self) -> float:
        p = self.config.provider(self.provider_name)
        return float(p.get("rate_limit_min_interval_seconds", 0) or 0)

    def _rate_limit_path(self) -> Path:
        return self.config.cache_dir / ".rate_limits" / f"{self.provider_name}.last"

    def _respect_rate_limit(self) -> None:
        interval = self._rate_limit_interval()
        if interval <= 0:
            return
        path = self._rate_limit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            last = float(path.read_text(encoding="utf-8").strip()) if path.exists() else 0.0
        except (OSError, ValueError):
            last = 0.0
        now = time.time()
        wait = interval - (now - last)
        if wait > 0:
            time.sleep(wait)
        try:
            path.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass

    def _read_cache(self, url: str, params: dict[str, Any] | None = None) -> tuple[Any | None, str | None, bool, float | None]:
        path = self.cache_path(url, params)
        if not path.exists():
            return None, None, True, None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return None, None, True, None
        fetched_at = payload.get("fetched_at")
        dt = parse_iso(fetched_at)
        age = (utc_now() - dt).total_seconds() if dt else None
        stale = age is None or age > self.config.stale_after(self.provider_name)
        return payload.get("data"), fetched_at, stale, age

    def _write_cache(self, url: str, params: dict[str, Any] | None, data: Any) -> str:
        fetched_at = utc_now_iso()
        payload = {"fetched_at": fetched_at, "source": self.build_url(url, params), "provider": self.provider_name, "data": data}
        self.cache_path(url, params).write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return fetched_at

    def _blocked_or_cache(self, url: str, params: dict[str, Any] | None, reason: str) -> FetchResult:
        data, fetched_at, stale, age = self._read_cache(url, params)
        source = self.build_url(url, params)
        if data is not None and not stale:
            return FetchResult(True, "cache_hit", source, fetched_at, True, False, data, provider=self.provider_name, data_type=self.config.data_type(self.provider_name), age_seconds=age, confidence="medium")
        err = "external_calls_disabled_no_cache" if reason == "external_calls_disabled" and data is None else ("external_calls_disabled_cache_stale" if reason == "external_calls_disabled" else reason)
        return FetchResult(False, reason, source, fetched_at or utc_now_iso(), data is not None, True, data, err, self.provider_name, self.config.data_type(self.provider_name), age, "none")

    def fetch_text(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> FetchResult:
        if not self.config.provider_enabled(self.provider_name):
            return self._blocked_or_cache(url, params, "provider_disabled")
        data, fetched_at, stale, age = self._read_cache(url, params)
        source = self.build_url(url, params)
        if data is not None and not stale:
            return FetchResult(True, "cache_hit", source, fetched_at, True, False, data, provider=self.provider_name, data_type=self.config.data_type(self.provider_name), age_seconds=age, confidence="medium")
        if not self.config.external_calls_enabled:
            return self._blocked_or_cache(url, params, "external_calls_disabled")

        final_headers = {"User-Agent": "MarketSignalAssistant/0.1 observe-only"}
        final_headers.update(headers or {})
        last_error = None
        self._respect_rate_limit()
        for attempt in range(max(1, self.config.retries + 1)):
            try:
                req = urllib.request.Request(source, headers=final_headers, method="GET")
                with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
                new_at = self._write_cache(url, params, text)
                return FetchResult(True, "fetched", source, new_at, False, False, text, provider=self.provider_name, data_type=self.config.data_type(self.provider_name), age_seconds=0, confidence="high")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.config.retries:
                    time.sleep(self.config.retry_backoff_seconds * (attempt + 1))
        if data is not None and not stale:
            return FetchResult(True, "cache_hit_after_fetch_error", source, fetched_at, True, False, data, last_error, self.provider_name, self.config.data_type(self.provider_name), age, "medium")
        return FetchResult(False, "fetch_failed", source, fetched_at or utc_now_iso(), data is not None, True, data, last_error, self.provider_name, self.config.data_type(self.provider_name), age, "none")

    def fetch_json(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> FetchResult:
        result = self.fetch_text(url, params, headers)
        if not result.ok:
            return result
        if not isinstance(result.data, str):
            return result
        try:
            result.data = json.loads(result.data)
            return result
        except json.JSONDecodeError as exc:
            result.ok = False
            result.status = "json_parse_failed"
            result.stale = True
            result.error = f"JSONDecodeError: {exc}"
            result.confidence = "none"
            return result

    def fetch_csv(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> FetchResult:
        result = self.fetch_text(url, params, headers)
        if not result.ok:
            return result
        if not isinstance(result.data, str):
            return result
        try:
            result.data = list(csv.DictReader(io.StringIO(result.data)))
            return result
        except csv.Error as exc:
            result.ok = False
            result.status = "csv_parse_failed"
            result.stale = True
            result.error = f"CSVError: {exc}"
            result.confidence = "none"
            return result


class CachedHttpProvider:
    provider_name = "base"

    def __init__(self, config: ProviderConfig | None = None):
        self.config = config or ProviderConfig()
        self.http = HttpClient(self.config, self.provider_name)

    def get_json(self, url: str, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None) -> FetchResult:
        return self.http.fetch_json(url, params=params, headers=headers)

    def get_text(self, url: str, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None) -> FetchResult:
        return self.http.fetch_text(url, params=params, headers=headers)

    def get_csv(self, url: str, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None) -> FetchResult:
        return self.http.fetch_csv(url, params=params, headers=headers)
