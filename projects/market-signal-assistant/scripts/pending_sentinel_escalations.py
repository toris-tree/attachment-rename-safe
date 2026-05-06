#!/usr/bin/env python3
from __future__ import annotations

import sys
from datetime import datetime, timezone

from pending_signal_alerts import STATE_PATH, load_json, parse_iso, write_json

sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1]))
from sentinel.v2_review import build_review, format_escalation, write_packet  # noqa: E402


def should_notify(state: dict, key: str, cooldown_minutes: int) -> bool:
    notices = state.setdefault('notices', {})
    prior = notices.get(key, {})
    last = parse_iso(prior.get('notified_at'))
    if last:
        age = (datetime.now(timezone.utc) - last).total_seconds() / 60
        if age < cooldown_minutes:
            return False
    return True


def mark_notified(state: dict, key: str) -> None:
    state.setdefault('notices', {})[key] = {
        'observed_at': key,
        'notified_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
        'state_key': key,
    }


def main() -> int:
    packet = build_review()
    if not packet.get('action_required'):
        return 0
    source = str(packet.get('latest_report') or 'unknown')
    item_key = '|'.join(str(item.get('normalized')) for item in packet.get('items', []) if item.get('action_required'))
    key = f"sentinel-v2:{source}:{item_key}"
    state = load_json(STATE_PATH, {'notices': {}})
    cooldown = 180
    if not should_notify(state, key, cooldown):
        return 0
    packet_path = write_packet(packet)
    msg = format_escalation(packet, packet_path)
    if msg:
        print(msg)
        mark_notified(state, key)
        write_json(STATE_PATH, state)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
