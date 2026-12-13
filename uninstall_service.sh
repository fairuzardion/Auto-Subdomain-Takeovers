#!/usr/bin/env bash
#
# uninstall_service.sh - stops, disables, and removes the systemd unit.
#
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Needs sudo. Run: sudo ./uninstall_service.sh"
    exit 1
fi

SERVICE_NAME="subdomain-monitor"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

if [ ! -f "$SERVICE_FILE" ]; then
    echo "Service ${SERVICE_NAME} not found, probably never installed."
    exit 0
fi

echo "[*] Stopping service..."
systemctl stop "${SERVICE_NAME}.service" || true

echo "[*] Disabling auto-start..."
systemctl disable "${SERVICE_NAME}.service" || true

echo "[*] Removing unit file..."
rm -f "$SERVICE_FILE"

systemctl daemon-reload

echo "Service ${SERVICE_NAME} removed. (no longer auto-starts or auto-restarts via systemd)"
