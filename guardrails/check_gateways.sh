#!/usr/bin/env bash
set -euo pipefail

# Guardrail: keep WebUI gateway functional AND prevent Telegram 409 conflicts.
# Policy:
# - Docker/WebUI gateway MUST NOT have Telegram configured.
# - Systemd gateway MAY own Telegram (single poller).
# - WebUI container must be running.

WORKDIR="/home/tori/openclaw"
ENV_FILE="$WORKDIR/.env"
DOCKER_CFG="/home/tori/.openclaw-docker/openclaw.json"
SYSTEM_CFG="/home/tori/.openclaw/openclaw.json"
SERVICE_NAME="openclaw-gateway"

err() { echo "[FAIL] $*" >&2; }
warn() { echo "[WARN] $*" >&2; }
ok() { echo "[OK] $*"; }

fail=0

# 1) WebUI docker compose stack present and container running
if ! command -v docker >/dev/null 2>&1; then
  err "docker not found"
  exit 2
fi

if [[ ! -d "$WORKDIR" ]]; then
  err "expected compose dir not found: $WORKDIR"
  exit 2
fi

if ! docker compose -f "$WORKDIR/docker-compose.yml" ps >/dev/null 2>&1; then
  err "docker compose project not reachable in $WORKDIR"
  exit 2
fi

status=$(cd "$WORKDIR" && docker compose ps --status running --services | tr -d '\r' || true)
if ! grep -qx "$SERVICE_NAME" <<<"$status"; then
  err "WebUI gateway container is not running (service: $SERVICE_NAME). Web UI chat may be down."
  fail=1
else
  ok "WebUI gateway container running (docker compose service: $SERVICE_NAME)"
fi

# 2) Compose env invariant: docker gateway must use isolated config dir
if [[ ! -f "$ENV_FILE" ]]; then
  err "missing $ENV_FILE"
  fail=1
else
  cfg_dir=$(grep -E '^OPENCLAW_CONFIG_DIR=' "$ENV_FILE" | head -n1 | cut -d= -f2- || true)
  if [[ "$cfg_dir" != "/home/tori/.openclaw-docker" ]]; then
    err "OPENCLAW_CONFIG_DIR is '$cfg_dir' (expected /home/tori/.openclaw-docker). This can reintroduce 409 conflicts."
    fail=1
  else
    ok "Compose config dir isolated: OPENCLAW_CONFIG_DIR=/home/tori/.openclaw-docker"
  fi
fi

# 3) Docker gateway config must NOT include Telegram
if [[ ! -f "$DOCKER_CFG" ]]; then
  err "docker gateway config missing: $DOCKER_CFG"
  fail=1
else
  if grep -q '"telegram"' "$DOCKER_CFG"; then
    err "Telegram appears in Docker gateway config ($DOCKER_CFG). Telegram must NEVER touch WebUI gateway."
    echo "      Matches:" >&2
    grep -n '"telegram"' "$DOCKER_CFG" | head -n 40 >&2 || true
    fail=1
  else
    ok "Docker gateway config has no telegram keys"
  fi
fi

# 4) Systemd gateway health (HARD REQUIREMENT: systemd owns Telegram)
if command -v systemctl >/dev/null 2>&1; then
  # Some environments can run `systemctl --user status` interactively but fail in non-login shells
  # due to missing user bus. Capture a diagnostic string either way.
  active_state=$(systemctl --user show -p ActiveState --value openclaw-gateway.service 2>/dev/null || true)
  if [[ "$active_state" == "active" ]]; then
    ok "systemd gateway is running (ActiveState=active)"
  else
    err "systemd gateway is not active (required: systemd owns Telegram). ActiveState='${active_state:-<unknown>}'"
    # Provide extra hint if bus is the issue
    if systemctl --user is-active openclaw-gateway.service >/dev/null 2>&1; then :; else
      bus_err=$(systemctl --user is-active openclaw-gateway.service 2>&1 || true)
      if grep -qi "Failed to connect" <<<"$bus_err"; then
        warn "systemctl user bus error detected. Try running guardrail from an interactive login shell, or enable lingering for user tori. Raw: $bus_err"
      fi
    fi
    fail=1
  fi
else
  err "systemctl not found; cannot verify systemd gateway (required)"
  fail=1
fi

if [[ -f "$SYSTEM_CFG" ]]; then
  if grep -q '"telegram"' "$SYSTEM_CFG"; then
    ok "system config contains telegram (expected if systemd owns Telegram)"
  else
    warn "system config does not mention telegram; if Telegram should work, it may be misconfigured"
  fi
fi

# 5) Current symptom check: recent 409 conflicts (best-effort)
log="/tmp/openclaw/openclaw-$(date +%Y-%m-%d).log"
if [[ -f "$log" ]]; then
  if tail -n 400 "$log" | grep -qi "getUpdates conflict"; then
    err "Found recent Telegram getUpdates conflict in $log"
    tail -n 400 "$log" | grep -i "getUpdates conflict" | tail -n 5 >&2
    fail=1
  else
    ok "No recent getUpdates conflict in today's log (tail 400)"
  fi
else
  warn "log not found: $log (skipping 409 scan)"
fi

if [[ $fail -ne 0 ]]; then
  echo >&2
  err "Guardrail check failed. Do NOT proceed with changes until this is clean."
  exit 1
fi

ok "Guardrail check passed."
