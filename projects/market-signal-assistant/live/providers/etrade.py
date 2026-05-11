from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = ROOT.parents[1]
DEFAULT_ENV = WORKSPACE / ".secrets" / "etrade.env"
RUNTIME_DIR = WORKSPACE / "runtime" / "local" / "market-signal-assistant" / "etrade"
REQUEST_TOKEN_PATH = RUNTIME_DIR / "request_token.json"
ACCESS_TOKEN_PATH = RUNTIME_DIR / "access_token.json"
STATUS_PATH = RUNTIME_DIR / "status.json"

PROD_BASE = "https://api.etrade.com"
SANDBOX_BASE = "https://apisb.etrade.com"
AUTHORIZE_URL = "https://us.etrade.com/e/t/etws/authorize"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_status(status: str, **extra: Any) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"status": status, "updated_at": now_iso()}
    payload.update(extra)
    STATUS_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def load_env(path: Path = DEFAULT_ENV) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def credentials(env: str = "prod") -> tuple[str, str, str]:
    data = load_env()
    if env == "sandbox":
        key = data.get("SANDBOX_API_KEY") or os.environ.get("ETRADE_SANDBOX_API_KEY")
        secret = data.get("SANDBOX_SECRET") or os.environ.get("ETRADE_SANDBOX_SECRET")
        base = SANDBOX_BASE
    else:
        key = data.get("PROD_API_KEY") or os.environ.get("ETRADE_PROD_API_KEY")
        secret = data.get("PROD_SECRET") or os.environ.get("ETRADE_PROD_SECRET")
        base = PROD_BASE
    if not key or not secret:
        raise RuntimeError(f"missing E*TRADE {env} key/secret")
    return key, secret, base


def pct(value: str) -> str:
    return urllib.parse.quote(str(value), safe="~")


def oauth_params(consumer_key: str, token: str | None = None, callback: str | None = None, verifier: str | None = None) -> dict[str, str]:
    params = {
        "oauth_consumer_key": consumer_key,
        "oauth_nonce": hashlib.sha256(f"{time.time_ns()}".encode()).hexdigest()[:32],
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_version": "1.0",
    }
    if callback is not None:
        params["oauth_callback"] = callback
    if token:
        params["oauth_token"] = token
    if verifier:
        params["oauth_verifier"] = verifier
    return params


def sign(method: str, url: str, params: dict[str, Any], consumer_secret: str, token_secret: str = "") -> str:
    encoded = "&".join(f"{pct(k)}={pct(v)}" for k, v in sorted(params.items()))
    base = "&".join([method.upper(), pct(url), pct(encoded)])
    key = f"{pct(consumer_secret)}&{pct(token_secret)}".encode()
    return base64.b64encode(hmac.new(key, base.encode(), hashlib.sha1).digest()).decode()


def auth_header(params: dict[str, Any]) -> str:
    parts = [f'{pct(k)}="{pct(v)}"' for k, v in sorted(params.items()) if str(k).startswith("oauth_")]
    return "OAuth " + ", ".join(parts)


def request(method: str, url: str, *, consumer_key: str, consumer_secret: str, token: str | None = None, token_secret: str = "", oauth_extra: dict[str, str] | None = None, query: dict[str, Any] | None = None) -> tuple[int, str, dict[str, str]]:
    query = query or {}
    params = oauth_params(consumer_key, token=token)
    if oauth_extra:
        params.update(oauth_extra)
    signing_params = dict(params)
    signing_params.update(query)
    params["oauth_signature"] = sign(method, url, signing_params, consumer_secret, token_secret)
    full_url = url
    if query:
        full_url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(full_url, headers={"Authorization": auth_header(params), "Accept": "application/json", "User-Agent": "Mozilla/5.0"}, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body, dict(exc.headers)


def parse_qs(body: str) -> dict[str, str]:
    return {k: v[-1] for k, v in urllib.parse.parse_qs(body, keep_blank_values=True).items()}


def start_oauth(env: str = "prod") -> dict[str, str]:
    consumer_key, consumer_secret, base = credentials(env)
    url = f"{base}/oauth/request_token"
    status, body, _ = request("GET", url, consumer_key=consumer_key, consumer_secret=consumer_secret, oauth_extra={"oauth_callback": "oob"})
    if status >= 400:
        raise RuntimeError(f"request_token failed HTTP {status}: {body[:300]}")
    data = parse_qs(body)
    token = data.get("oauth_token")
    token_secret = data.get("oauth_token_secret")
    if not token or not token_secret:
        raise RuntimeError("request_token response missing token")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    REQUEST_TOKEN_PATH.write_text(json.dumps({"env": env, "oauth_token": token, "oauth_token_secret": token_secret, "created_at": int(time.time())}, indent=2), encoding="utf-8")
    write_status("reauth_required", reason="request_token_created", env=env, request_token_created_at=now_iso())
    return {"env": env, "authorize_url": f"{AUTHORIZE_URL}?key={urllib.parse.quote(consumer_key)}&token={urllib.parse.quote(token)}"}


def finish_oauth(verifier: str) -> dict[str, str]:
    state = json.loads(REQUEST_TOKEN_PATH.read_text(encoding="utf-8"))
    env = state.get("env", "prod")
    consumer_key, consumer_secret, base = credentials(env)
    token = state["oauth_token"]
    token_secret = state["oauth_token_secret"]
    url = f"{base}/oauth/access_token"
    status, body, _ = request("GET", url, consumer_key=consumer_key, consumer_secret=consumer_secret, token=token, token_secret=token_secret, oauth_extra={"oauth_verifier": verifier.strip()})
    if status >= 400:
        raise RuntimeError(f"access_token failed HTTP {status}: {body[:300]}")
    data = parse_qs(body)
    access = data.get("oauth_token")
    access_secret = data.get("oauth_token_secret")
    if not access or not access_secret:
        raise RuntimeError("access_token response missing token")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    ACCESS_TOKEN_PATH.write_text(json.dumps({"env": env, "oauth_token": access, "oauth_token_secret": access_secret, "created_at": int(time.time())}, indent=2), encoding="utf-8")
    write_status("ok", env=env, authorized_at=now_iso(), last_ok_at=now_iso())
    return {"env": env, "status": "authorized"}


def quote(symbols: list[str], env: str = "prod") -> tuple[int, str]:
    if not ACCESS_TOKEN_PATH.exists():
        write_status("missing", reason="access_token_missing", env=env)
        raise RuntimeError("E*TRADE access token missing; run OAuth start/finish first")
    state = json.loads(ACCESS_TOKEN_PATH.read_text(encoding="utf-8"))
    env = state.get("env", env)
    consumer_key, consumer_secret, base = credentials(env)
    url = f"{base}/v1/market/quote/{','.join(s.upper() for s in symbols)}.json"
    status, body, _ = request("GET", url, consumer_key=consumer_key, consumer_secret=consumer_secret, token=state["oauth_token"], token_secret=state["oauth_token_secret"], query={"detailFlag": "ALL"})
    if status == 401 and "token_expired" in body:
        write_status(
            "expired",
            env=env,
            reason="token_expired",
            detected_at=now_iso(),
            symbols=[s.upper() for s in symbols],
            error=body[:300],
        )
    elif status >= 400:
        write_status(
            "error",
            env=env,
            reason=f"http_{status}",
            detected_at=now_iso(),
            symbols=[s.upper() for s in symbols],
            error=body[:300],
        )
    else:
        write_status("ok", env=env, last_ok_at=now_iso(), symbols=[s.upper() for s in symbols])
    return status, body


def parse_bid_ask(payload: str) -> dict[str, dict[str, Any]]:
    data = json.loads(payload)
    out: dict[str, dict[str, Any]] = {}
    quote_data = data.get("QuoteResponse", {}).get("QuoteData", [])
    for item in quote_data:
        product = item.get("Product", {}) if isinstance(item, dict) else {}
        symbol = product.get("symbol") or item.get("symbol")
        all_info = item.get("All") if isinstance(item.get("All"), dict) else {}
        if symbol:
            out[str(symbol).upper()] = {
                "bid": all_info.get("bid"),
                "ask": all_info.get("ask"),
                "bid_size": all_info.get("bidSize"),
                "ask_size": all_info.get("askSize"),
                "quote_status": item.get("quoteStatus"),
            }
    return out
