#!/usr/bin/env python3
import argparse, json, os, time, fcntl
from pathlib import Path
from datetime import datetime, timezone


def load_json(path, default):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def with_state_lock(state_path, fn):
    lock_path = str(state_path) + ".lock"
    lock_file = Path(lock_path)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            state = load_json(state_path, {"hour": {}, "day": {}, "recentExecTs": [], "active": []})
            result = fn(state)
            save_json(state_path, state)
            return result
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def now_ts():
    return int(time.time())


def hour_key(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H")


def day_key(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def get_counter(state, bucket, key):
    c = state.get(bucket, {}).get(key, {"exec_calls": 0, "input_chars": 0, "output_chars": 0})
    # backward compatibility
    if "exec" in c and "exec_calls" not in c:
        c["exec_calls"] = c.get("exec", 0)
    if "in" in c and "input_chars" not in c:
        c["input_chars"] = c.get("in", 0)
    if "out" in c and "output_chars" not in c:
        c["output_chars"] = c.get("out", 0)
    return {"exec_calls": int(c.get("exec_calls", 0)), "input_chars": int(c.get("input_chars", 0)), "output_chars": int(c.get("output_chars", 0))}


def set_counter(state, bucket, key, val):
    state.setdefault(bucket, {})[key] = val


def prune_recent(state, now=None):
    if now is None:
        now = now_ts()
    recent = state.get("recentExecTs", [])
    # keep last 24h for debug, burst check uses 5m window
    state["recentExecTs"] = [t for t in recent if (now - int(t)) <= 86400]


def prune_active(state, ttl_s=900, now=None):
    if now is None:
        now = now_ts()
    active = state.get("active", [])
    state["active"] = [a for a in active if (now - int(a.get("ts", now))) <= ttl_s]


def burst_count_5m(state, now=None):
    if now is None:
        now = now_ts()
    return sum(1 for t in state.get("recentExecTs", []) if (now - int(t)) <= 300)


def current_provider():
    p = Path(os.environ.get('OPENCLAW_SESSIONS_PATH','') or '/home/node/.openclaw/agents/main/sessions/sessions.json')
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        s = data.get('agent:main:main', {}) if isinstance(data, dict) else {}
        return (s.get('modelProvider') or '').lower()
    except Exception:
        return ''


def effective_limits(cfg):
    limits = dict(cfg.get('limits', {}))
    fb = cfg.get('fallbackClamps') or {}
    providers = [str(x).lower() for x in fb.get('providers', [])]
    prov = current_provider()
    if prov and any(prov.startswith(p) for p in providers):
        for k, v in (fb.get('limits') or {}).items():
            limits[k] = v
    return limits


def decide(cfg, state, cmd_chars, timeout_s):
    limits = effective_limits(cfg)
    msgs = cfg["messages"]
    ts = now_ts()
    hk = hour_key(ts)
    dk = day_key(ts)

    prune_recent(state, ts)
    prune_active(state, now=ts)

    h = get_counter(state, "hour", hk)
    d = get_counter(state, "day", dk)

    if cmd_chars > limits["maxSingleCommandChars"]:
        return False, f"Command too large ({cmd_chars} chars > {limits['maxSingleCommandChars']})."
    if timeout_s > limits["maxTimeoutSeconds"]:
        return False, f"Timeout too high ({timeout_s}s > {limits['maxTimeoutSeconds']}s)."

    if len(state.get("active", [])) >= limits.get("maxConcurrentExec", 1):
        return False, msgs.get("limitReached", "Usage limit has been reached, try again in a few hours or tomorrow.")

    if burst_count_5m(state, ts) >= limits.get("maxExecPer5Min", 5):
        return False, msgs.get("hourlyReached", msgs["limitReached"])

    if h["exec_calls"] >= limits["maxExecPerHour"] or h["input_chars"] >= limits["maxInputCharsPerHour"] or h["output_chars"] >= limits["maxOutputCharsPerHour"]:
        return False, msgs.get("hourlyReached", msgs["limitReached"])
    if d["exec_calls"] >= limits["maxExecPerDay"] or d["input_chars"] >= limits["maxInputCharsPerDay"] or d["output_chars"] >= limits["maxOutputCharsPerDay"]:
        return False, msgs.get("dailyReached", msgs["limitReached"])

    return True, "OK"


def begin(state, run_id):
    ts = now_ts()
    prune_active(state, now=ts)
    active = state.setdefault("active", [])
    active.append({"id": run_id, "ts": ts})


def end(state, run_id):
    active = state.get("active", [])
    state["active"] = [a for a in active if a.get("id") != run_id]


def record(state, cmd_chars, out_chars):
    ts = now_ts()
    hk = hour_key(ts)
    dk = day_key(ts)

    h = get_counter(state, "hour", hk)
    d = get_counter(state, "day", dk)

    h["exec_calls"] += 1
    h["input_chars"] += int(cmd_chars)
    h["output_chars"] += int(out_chars)

    d["exec_calls"] += 1
    d["input_chars"] += int(cmd_chars)
    d["output_chars"] += int(out_chars)

    set_counter(state, "hour", hk, h)
    set_counter(state, "day", dk, d)

    recent = state.setdefault("recentExecTs", [])
    recent.append(ts)
    prune_recent(state, ts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["check", "begin", "end", "record", "status"])
    ap.add_argument("--config", default=os.environ.get('OPENCLAW_EXEC_GUARD_CONFIG','') or "/home/node/.openclaw/workspace/config/exec-guardrails.json")
    ap.add_argument("--cmd-chars", type=int, default=0)
    ap.add_argument("--out-chars", type=int, default=0)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--run-id", default=f"run-{os.getpid()}-{int(time.time())}")
    args = ap.parse_args()

    cfg = load_json(args.config, None)
    if not cfg:
        print("DENY: missing config")
        raise SystemExit(2)

    state_path = cfg.get("statePath")

    if args.action == "status":
        def _status(state):
            ts = now_ts()
            hk = hour_key(ts)
            dk = day_key(ts)
            prune_recent(state, ts)
            prune_active(state, now=ts)
            prov = current_provider()
            return {
                "hourKey": hk,
                "dayKey": dk,
                "provider": prov,
                "fallbackClampActive": prov.startswith('google') or prov.startswith('xai'),
                "hour": get_counter(state, "hour", hk),
                "day": get_counter(state, "day", dk),
                "burst5m": burst_count_5m(state, ts),
                "activeExec": len(state.get("active", [])),
                "limits": effective_limits(cfg),
            }
        out = with_state_lock(state_path, _status)
        print(json.dumps(out, indent=2))
        return

    if args.action == "check":
        def _check(state):
            return decide(cfg, state, args.cmd_chars, args.timeout)
        ok, msg = with_state_lock(state_path, _check)
        print(("ALLOW: " if ok else "DENY: ") + msg)
        raise SystemExit(0 if ok else 3)

    if args.action == "begin":
        def _begin(state):
            begin(state, args.run_id)
            return None
        with_state_lock(state_path, _begin)
        print(f"BEGIN {args.run_id}")
        return

    if args.action == "end":
        def _end(state):
            end(state, args.run_id)
            return None
        with_state_lock(state_path, _end)
        print(f"END {args.run_id}")
        return

    if args.action == "record":
        def _record(state):
            record(state, args.cmd_chars, args.out_chars)
            return None
        with_state_lock(state_path, _record)
        print("RECORDED")


if __name__ == "__main__":
    main()
