#!/usr/bin/env python3
from __future__ import annotations

from pending_signal_alerts import STATE_PATH, latest_sentinel_review, load_json, write_json


def main() -> int:
    state = load_json(STATE_PATH, {'notices': {}})
    msg = latest_sentinel_review(state, mark=True)
    if msg:
        write_json(STATE_PATH, state)
        print(msg)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
