#!/usr/bin/env bash
# Keeps a Cloudflare tunnel alive, restarting cloudflared with exponential backoff.
# Usage: scripts/tunnel.sh quick [port]        temporary random trycloudflare.com URL (testing only)
#        scripts/tunnel.sh <tunnel-name>       named tunnel from ~/.cloudflared/config.yml
set -u
set -o pipefail
MODE="${1:-quick}"
PORT="${2:-8080}"
[[ "$PORT" =~ ^[0-9]{1,5}$ ]] || { echo "Invalid port: $PORT" >&2; exit 1; }
[[ "$MODE" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "Invalid tunnel name: $MODE" >&2; exit 1; }
command -v cloudflared >/dev/null 2>&1 || { echo "cloudflared not found. See https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/" >&2; exit 1; }

delay=2
while true; do
  start=$(date +%s)
  if [ "$MODE" = "quick" ]; then
    cloudflared tunnel --url "http://127.0.0.1:$PORT"
  else
    cloudflared tunnel run "$MODE"
  fi
  ran=$(( $(date +%s) - start ))
  [ "$ran" -gt 60 ] && delay=2   # it ran for a while: reset the backoff
  echo "cloudflared exited after ${ran}s; restarting in ${delay}s (Ctrl+C to stop)" >&2
  sleep "$delay"
  delay=$(( delay * 2 > 120 ? 120 : delay * 2 ))
done
