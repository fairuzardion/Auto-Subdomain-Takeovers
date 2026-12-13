#!/usr/bin/env bash
#
# run.sh - runs the monitoring loop forever.
#
# - scans every domain in config/domains.txt each cycle
# - sleeps SLEEP_INTERVAL seconds between full cycles
# - one domain crashing does not kill the bot, it just moves on
# - a lock file stops two instances from stepping on each other
# - set MAX_PARALLEL_DOMAINS > 1 in config.env to scan domains concurrently
#
set -uo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DIR="$BASE_DIR/scripts"
CONFIG_DIR="$BASE_DIR/config"
DATA_DIR="$BASE_DIR/data"
LOG_FILE="$DATA_DIR/run.log"
LOCK_FILE="$DATA_DIR/run.lock"

mkdir -p "$DATA_DIR"

if [ -f "$CONFIG_DIR/config.env" ]; then
    set -a
    source "$CONFIG_DIR/config.env"
    set +a
else
    echo "[run.sh] config/config.env not found. Copy it from config.env.example first." >&2
    exit 1
fi

DOMAINS_FILE="$CONFIG_DIR/domains.txt"
SLEEP_INTERVAL="${SLEEP_INTERVAL:-1800}"
MAX_PARALLEL_DOMAINS="${MAX_PARALLEL_DOMAINS:-1}"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

notify_text() {
    python3 "$SCRIPTS_DIR/notify.py" --text "$1" 2>>"$LOG_FILE"
}

# refuse to start a second instance against the same data dir
if [ -f "$LOCK_FILE" ] && kill -0 "$(cat "$LOCK_FILE" 2>/dev/null)" 2>/dev/null; then
    echo "[run.sh] already running (pid $(cat "$LOCK_FILE")). Exiting." >&2
    exit 1
fi
echo $$ > "$LOCK_FILE"

on_exit() {
    log "Bot stopped (signal received)."
    notify_text "**Subdomain Takeover Bot STOPPED** on \`$(hostname)\` at $(date '+%Y-%m-%d %H:%M:%S')."
    rm -f "$LOCK_FILE"
    exit 0
}
trap on_exit SIGINT SIGTERM

if [ ! -s "$DOMAINS_FILE" ]; then
    echo "[run.sh] config/domains.txt is empty. Fill it in with target domains (one per line)." >&2
    rm -f "$LOCK_FILE"
    exit 1
fi

DOMAIN_COUNT=$(grep -vc '^\s*#\|^\s*$' "$DOMAINS_FILE")

log "Bot starting. Watching $DOMAIN_COUNT domain(s), cycle interval: ${SLEEP_INTERVAL}s, parallelism: ${MAX_PARALLEL_DOMAINS}"
notify_text "**Subdomain Takeover Bot STARTED** on \`$(hostname)\`. Watching **$DOMAIN_COUNT** domain(s), cycle every ${SLEEP_INTERVAL}s."

run_one() {
    local domain="$1"
    if ! bash "$BASE_DIR/monitor.sh" "$domain"; then
        log "WARNING: monitor.sh for '$domain' exited non-zero, moving on."
        notify_text "Scan for \`$domain\` failed/crashed, bot keeps running and continues with the next domain."
    fi
}
export -f run_one log notify_text
export BASE_DIR SCRIPTS_DIR LOG_FILE

CYCLE=0
while true; do
    CYCLE=$((CYCLE + 1))
    log "=== Cycle #$CYCLE starting ==="

    if [ "$MAX_PARALLEL_DOMAINS" -gt 1 ]; then
        grep -v '^\s*#\|^\s*$' "$DOMAINS_FILE" | xargs -I{} -P "$MAX_PARALLEL_DOMAINS" bash -c 'run_one "$@"' _ {} \
            || true
    else
        while IFS= read -r domain; do
            [[ -z "$domain" || "$domain" =~ ^# ]] && continue
            run_one "$domain"
        done < "$DOMAINS_FILE"
    fi

    log "=== Cycle #$CYCLE done, sleeping ${SLEEP_INTERVAL}s ==="
    sleep "$SLEEP_INTERVAL"
done
