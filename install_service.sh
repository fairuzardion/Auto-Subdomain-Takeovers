#!/usr/bin/env bash
#
# install_service.sh
#
# Wires this bot up as a systemd service: auto-start on boot, auto-restart
# on crash, keeps running after the SSH session closes.
#
# Run with sudo:
#   sudo ./install_service.sh
#
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "This needs root/sudo (writes a unit file under /etc/systemd/system)."
    echo "Run: sudo ./install_service.sh"
    exit 1
fi

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="subdomain-monitor"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

# user the service runs as (never root) - default to whoever called sudo
RUN_USER="${SUDO_USER:-$(stat -c '%U' "$BASE_DIR")}"
if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
    read -rp "Run the service as which user? (not root): " RUN_USER
fi

chmod +x "$BASE_DIR/run.sh" "$BASE_DIR/monitor.sh" 2>/dev/null || true
chmod +x "$BASE_DIR/scripts/"*.py 2>/dev/null || true

if [ ! -f "$BASE_DIR/config/config.env" ]; then
    echo "!! config/config.env missing. Run ./setup.sh first and fill in a webhook."
    exit 1
fi
if [ ! -s "$BASE_DIR/config/domains.txt" ] || ! grep -qv '^\s*#\|^\s*$' "$BASE_DIR/config/domains.txt"; then
    echo "!! config/domains.txt is empty. Add target domains before continuing."
    exit 1
fi

echo "[*] Writing service file to $SERVICE_FILE"
echo "    WorkingDirectory : $BASE_DIR"
echo "    User             : $RUN_USER"

cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=Subdomain Takeover Monitoring Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${BASE_DIR}
ExecStart=/bin/bash ${BASE_DIR}/run.sh
Restart=always
RestartSec=10
StartLimitIntervalSec=0
User=${RUN_USER}

[Install]
WantedBy=multi-user.target
EOF

echo "[*] Reloading systemd daemon..."
systemctl daemon-reload

echo "[*] Enabling service (auto-start on boot)..."
systemctl enable "${SERVICE_NAME}.service"

echo "[*] Starting service now..."
systemctl restart "${SERVICE_NAME}.service"

sleep 2
echo ""
echo "=============================================="
systemctl status "${SERVICE_NAME}.service" --no-pager -l || true
echo "=============================================="
echo ""
echo "Service '${SERVICE_NAME}' installed and running 24/7."
echo "It restarts itself on crash and comes back up after a reboot."
echo ""
echo "Useful commands:"
echo "  sudo systemctl status  ${SERVICE_NAME}     # check status"
echo "  sudo systemctl stop    ${SERVICE_NAME}     # stop the bot"
echo "  sudo systemctl start   ${SERVICE_NAME}     # start the bot"
echo "  sudo systemctl restart ${SERVICE_NAME}     # manual restart"
echo "  sudo systemctl disable ${SERVICE_NAME}     # turn off auto-start on boot"
echo "  journalctl -u ${SERVICE_NAME} -f           # live logs"
echo "=============================================="
