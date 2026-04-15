#!/usr/bin/env python3
import json, re, subprocess, hashlib, argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATE_PATH = Path('/home/tori/.openclaw/workspace/memory/usage-anomaly-state.json')
GUARD_STATE = Path('/home/tori/.openclaw/workspace/memory/exec-usage-state.json')
SIGNAL_TARGET = '+17577530396'
ALERT_COOLDOWN_HOURS = 6


def sh(cmd):
    p = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    return p.returncode, p.stdout, p.stderr


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except Exception:
        return default


def save_json(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding='utf-8')


def parse_iso_prefix(line):
    m = re.match(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))\s+', line)
    if not m:
        return None
    s = m.group(1).replace('Z', '+00:00')
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def check_token_jump(alerts):
    rc, out, err = sh('openclaw cron runs --limit 50')
    if rc != 0:
        return
    try:
        data = json.loads(out)
        entries = data.get('entries', [])
    except Exception:
        return
    toks = [e.get('usage', {}).get('total_tokens') for e in entries if e.get('usage', {}).get('total_tokens')]
    if len(toks) < 6:
        return
    latest = toks[0]
    baseline = toks[1:21]
    baseline.sort()
    med = baseline[len(baseline)//2]
    if med > 0 and latest >= 10 * med and latest >= 8000:
        alerts.append(f"⚠️ Usage anomaly: tokens/request jumped ~{latest/med:.1f}x (latest {latest}, baseline median {med}).")


def check_log_anomalies(alerts):
    rc, out, err = sh('openclaw logs --plain --local-time --limit 1200 --max-bytes 800000')
    if rc != 0:
        return
    now = datetime.now().astimezone()
    lines = out.splitlines()

    recent15 = []
    recent10 = []
    for ln in lines:
        ts = parse_iso_prefix(ln)
        if not ts:
            continue
        age = now - ts.astimezone(now.tzinfo)
        if age <= timedelta(minutes=15):
            recent15.append(ln)
        if age <= timedelta(minutes=10):
            recent10.append(ln)

    retry_count = sum(1 for ln in recent15 if re.search(r'\bretry\b|429|timed out|Slow listener', ln, re.I))
    if retry_count >= 8:
        alerts.append(f"⚠️ Retry storm detected: {retry_count} retry/timeout signals in last 15m.")

    # tool loop: repeated same tool in same run too many times
    counts = {}
    for ln in recent10:
        m = re.search(r'embedded run tool start: runId=([^\s]+).* tool=([^\s]+)', ln)
        if not m:
            continue
        key = (m.group(1), m.group(2))
        counts[key] = counts.get(key, 0) + 1
    loops = [(k, v) for k, v in counts.items() if v >= 12]
    if loops:
        k, v = sorted(loops, key=lambda x: x[1], reverse=True)[0]
        alerts.append(f"⚠️ Tool loop detected: tool '{k[1]}' repeated {v} times in one run within 10m.")


def check_exec_burst(alerts):
    st = load_json(GUARD_STATE, {})
    recent = st.get('recentExecTs', [])
    now = int(datetime.now(tz=timezone.utc).timestamp())
    last5 = sum(1 for t in recent if now - int(t) <= 300)
    if last5 >= 5:
        alerts.append(f"⚠️ Exec burst near/at cap: {last5} exec calls in last 5m.")


def should_send(state, body):
    sig = hashlib.sha256(body.encode('utf-8')).hexdigest()
    now = int(datetime.now(tz=timezone.utc).timestamp())
    last = state.get('lastAlerts', {}).get(sig)
    if last and now - int(last) < ALERT_COOLDOWN_HOURS * 3600:
        return False, sig
    return True, sig


def send_signal(msg):
    esc = msg.replace('"', '\\"')
    rc, out, err = sh(f'openclaw message send --channel signal --target {SIGNAL_TARGET} --message "{esc}"')
    return rc == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--synthetic-alert', default='')
    args = ap.parse_args()

    alerts = []
    if args.synthetic_alert:
        alerts.append(args.synthetic_alert)
    else:
        check_token_jump(alerts)
        check_log_anomalies(alerts)
        check_exec_burst(alerts)

    state = load_json(STATE_PATH, {'lastAlerts': {}})

    if not alerts:
        # ensure state file exists for observability
        save_json(STATE_PATH, state)
        return

    body = 'Usage monitor alert(s):\n' + '\n'.join(f'- {a}' for a in alerts)
    ok, sig = should_send(state, body)
    if not ok:
        save_json(STATE_PATH, state)
        print('DEDUPED')
        return

    if args.dry_run:
        state.setdefault('lastAlerts', {})[sig] = int(datetime.now(tz=timezone.utc).timestamp())
        save_json(STATE_PATH, state)
        print('DRY_RUN_RECORDED')
        return

    if send_signal(body):
        state.setdefault('lastAlerts', {})[sig] = int(datetime.now(tz=timezone.utc).timestamp())
        save_json(STATE_PATH, state)
        print('SENT')
    else:
        save_json(STATE_PATH, state)
        print('SEND_FAILED')


if __name__ == '__main__':
    main()
