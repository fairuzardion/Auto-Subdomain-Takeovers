#!/usr/bin/env bash
#
# monitor.sh <domain>
#
# Runs one scan cycle for a single domain. subfinder output is teed into
# two independent branches so neither one waits for subfinder to finish:
#   A) httpx -cname | check_takeover.py   -> dangling CNAME + HTTP fingerprint proof
#   B) httpx (live only) | nuclei takeovers -> independent second opinion
#
set -uo pipefail

DOMAIN="$1"
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DIR="$BASE_DIR/scripts"
DATA_DIR="$BASE_DIR/data"
LOG_FILE="$DATA_DIR/monitor.log"

CONCURRENCY="${CHECK_CONCURRENCY:-15}"
HTTPX_THREADS="${HTTPX_THREADS:-100}"
HTTPX_TIMEOUT="${HTTPX_TIMEOUT:-8}"

mkdir -p "$DATA_DIR"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [$DOMAIN] $*" | tee -a "$LOG_FILE"
}

START_TS=$(date +%s)
log "Scan cycle starting..."

LIVE_HOSTS_FILE=$(mktemp)
trap 'rm -f "$LIVE_HOSTS_FILE"' EXIT

subfinder -d "$DOMAIN" -silent -all 2>>"$LOG_FILE" \
  | tee >(
        httpx -silent -json -cname -sc -td -timeout "$HTTPX_TIMEOUT" -threads "$HTTPX_THREADS" 2>>"$LOG_FILE" \
          | python3 "$SCRIPTS_DIR/check_takeover.py" --domain "$DOMAIN" --concurrency "$CONCURRENCY"
    ) \
  | httpx -silent -timeout "$HTTPX_TIMEOUT" -threads "$HTTPX_THREADS" 2>>"$LOG_FILE" \
  | tee "$LIVE_HOSTS_FILE" \
  | nuclei -t http/takeovers/ -silent -json -timeout "$HTTPX_TIMEOUT" -c 25 2>>"$LOG_FILE" \
  | python3 "$SCRIPTS_DIR/nuclei_relay.py" --domain "$DOMAIN"

LIVE_COUNT=$(wc -l < "$LIVE_HOSTS_FILE" 2>/dev/null || echo 0)
ELAPSED=$(( $(date +%s) - START_TS ))
log "Cycle done in ${ELAPSED}s. Live hosts: $LIVE_COUNT"
