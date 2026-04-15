#!/usr/bin/env python3
import json, re, subprocess, time
from pathlib import Path
from datetime import datetime, timezone

STATE = Path('/home/tori/.openclaw/workspace/memory/exec-guard-monitor-state.json')
GUARD_CFG = Path('/home/tori/.openclaw/workspace/config/exec-guardrails.json')
WRAPPER = Path('/home/tori/.openclaw/workspace/scripts/guarded_exec.sh')
OWNER = '+17577530396'
WINDOW_HOURS = 48
ALERT_COOLDOWN_SEC = 2 * 3600


def sh(cmd):
    p = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    return p.returncode, p.stdout, p.stderr


def load(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding='utf-8')


def now():
    return int(time.time())


def send_signal(msg):
    safe = msg.replace('"', '\\"')
    rc, out, err = sh(f'openclaw message send --channel signal --target {OWNER} --message "{safe}"')
    return rc == 0


def ensure_baseline_fixes(applied):
    # Fix accidental bypass default
    txt = WRAPPER.read_text(encoding='utf-8')
    if 'OPENCLAW_GUARD_BYPASS:-1' in txt:
        WRAPPER.write_text(txt.replace('OPENCLAW_GUARD_BYPASS:-1', 'OPENCLAW_GUARD_BYPASS:-0'), encoding='utf-8')
        applied.append('Fixed guarded_exec bypass default back to 0')


def detect_log_issues(lines):
    issues = []
    joined = '\n'.join(lines[-500:])
    if 'missing tool result in session history' in joined:
        issues.append('Gateway reported missing tool result repair event')
    if len(re.findall(r'exec blocked: timeout too high', joined)) >= 3:
        issues.append('Repeated timeout false-block pattern detected')
    if len(re.findall(r'exec blocked: wrapper required', joined)) >= 8:
        issues.append('High volume wrapper-required blocks detected')
    if len(re.findall(r'Usage limit has been reached', joined)) >= 8:
        issues.append('Frequent usage-limit denials detected')
    return issues


def main():
    st = load(STATE, {})
    ts = now()
    started = st.get('startedAt') or ts
    st['startedAt'] = started
    st['endsAt'] = started + WINDOW_HOURS * 3600

    if ts > st['endsAt']:
        st['status'] = 'completed'
        save(STATE, st)
        return

    applied = []
    ensure_baseline_fixes(applied)

    rc, out, err = sh('openclaw logs --plain --local-time --limit 1200 --max-bytes 1000000')
    lines = out.splitlines() if rc == 0 else []
    issues = detect_log_issues(lines)

    if applied or issues:
        st.setdefault('events', []).append({
            'ts': datetime.now(timezone.utc).isoformat(),
            'issues': issues,
            'fixes': applied,
        })

    should_alert = False
    last_alert = int(st.get('lastAlertTs') or 0)
    if (applied or issues) and (ts - last_alert >= ALERT_COOLDOWN_SEC):
        should_alert = True

    if should_alert:
        msg = 'Exec-guard monitor alert:\n'
        if issues:
            msg += '\n'.join([f'- Issue: {x}' for x in issues]) + '\n'
        if applied:
            msg += '\n'.join([f'- Auto-fix: {x}' for x in applied]) + '\n'
        msg += '- Window: active (48h monitoring)'
        if send_signal(msg):
            st['lastAlertTs'] = ts

    st['status'] = 'active'
    st['lastRunTs'] = ts
    save(STATE, st)


if __name__ == '__main__':
    main()
