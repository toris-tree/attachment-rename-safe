#!/usr/bin/env bash
set -euo pipefail
cd /home/tori/.openclaw/workspace
exec /usr/bin/env python3 /home/tori/.openclaw/workspace/scripts/daily_9am_no_model_report.py --send
