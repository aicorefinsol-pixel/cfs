#!/bin/sh
set -eu

: "${TS_AUTHKEY:?Set TS_AUTHKEY in the Render environment}"

PORT="${PORT:-10000}"
TAILSCALE_TARGET_IP="${TAILSCALE_TARGET_IP:-100.107.107.22}"
TS_SOCKET="/tmp/tailscaled.sock"

TAILSCALED_PID=""
BRIDGE_PID=""
APP_PID=""

cleanup() {
  [ -z "$APP_PID" ] || kill "$APP_PID" 2>/dev/null || true
  [ -z "$BRIDGE_PID" ] || kill "$BRIDGE_PID" 2>/dev/null || true
  [ -z "$TAILSCALED_PID" ] || kill "$TAILSCALED_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Render containers generally do not have /dev/net/tun, so use Tailscale's
# userspace networking mode and a loopback-only SOCKS5 proxy.
tailscaled \
  --tun=userspace-networking \
  --socks5-server=127.0.0.1:1055 \
  --state=mem: \
  --socket="$TS_SOCKET" \
  --verbose=1 &
TAILSCALED_PID=$!

attempt=0
until [ -S "$TS_SOCKET" ]; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 30 ]; then
    echo "ERROR: tailscaled did not create its local API socket."
    exit 1
  fi
  sleep 1
done

tailscale --socket="$TS_SOCKET" up \
  --auth-key="$TS_AUTHKEY" \
  --hostname="${TS_HOSTNAME:-cfs-render}" \
  --accept-dns=false

tailscale --socket="$TS_SOCKET" status

# Bridge ordinary local TCP sockets to the Tailscale SOCKS5 proxy.
# Django connects only to loopback ports inside this container.
python /app/socks_tcp_forward.py \
  --socks-host 127.0.0.1 \
  --socks-port 1055 \
  --target-host "$TAILSCALE_TARGET_IP" \
  --pg-listen-port 15432 \
  --pg-target-port 5433 \
  --redis-listen-port 16379 \
  --redis-target-port 6379 &
BRIDGE_PID=$!

# Give the bridge a moment to bind its two loopback ports before Django starts.
sleep 1
if ! kill -0 "$BRIDGE_PID" 2>/dev/null; then
  echo "ERROR: TCP-to-SOCKS bridge stopped unexpectedly."
  exit 1
fi

# Temporary Redis connectivity diagnostics
python - <<'PY'
import time
import redis

checks = [
    ("Celery Redis DB 2", "redis://127.0.0.1:16379/2"),
    ("Channels Redis DB 3", "redis://127.0.0.1:16379/3"),
]

for name, url in checks:
    client = redis.Redis.from_url(
        url,
        socket_connect_timeout=5,
        socket_timeout=5,
    )
    success = False

    for attempt in range(1, 4):
        try:
            result = client.ping()
            print(f"{name}: {'PONG' if result else 'FAILED'}", flush=True)
            success = bool(result)
            break
        except Exception as exc:
            print(
                f"{name}: attempt {attempt} failed ({type(exc).__name__})",
                flush=True,
            )
            time.sleep(2)

    client.close()
    if not success:
        print(f"{name}: CONNECTION FAILED", flush=True)
PY

daphne -b 0.0.0.0 -p "$PORT" config.asgi:application &
APP_PID=$!
wait "$APP_PID"
