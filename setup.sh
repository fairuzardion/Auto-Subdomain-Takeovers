#!/usr/bin/env bash
#
# setup.sh - installs everything the bot needs:
#   - Go (if missing, needed to build the ProjectDiscovery tools)
#   - subfinder, httpx, nuclei + templates
#   - python3 deps: requests, dnspython
#
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=============================================="
echo " Subdomain Takeover Monitoring Bot - Setup"
echo "=============================================="

# --- 1. Go ---
if ! command -v go >/dev/null 2>&1; then
    echo "[*] Go not found, installing..."
    GO_VERSION="1.22.4"
    ARCH=$(uname -m)
    case "$ARCH" in
        x86_64) GOARCH="amd64" ;;
        aarch64|arm64) GOARCH="arm64" ;;
        *) echo "Unsupported architecture $ARCH, install Go manually." && exit 1 ;;
    esac
    curl -sL "https://go.dev/dl/go${GO_VERSION}.linux-${GOARCH}.tar.gz" -o /tmp/go.tar.gz
    sudo rm -rf /usr/local/go
    sudo tar -C /usr/local -xzf /tmp/go.tar.gz
    rm -f /tmp/go.tar.gz
    export PATH="$PATH:/usr/local/go/bin:$HOME/go/bin"

    if ! grep -q "/usr/local/go/bin" "$HOME/.bashrc" 2>/dev/null; then
        echo 'export PATH="$PATH:/usr/local/go/bin:$HOME/go/bin"' >> "$HOME/.bashrc"
    fi
else
    echo "[*] Go already installed: $(go version)"
    export PATH="$PATH:$HOME/go/bin"
fi

GOBIN="$HOME/go/bin"
mkdir -p "$GOBIN"
export PATH="$PATH:$GOBIN"

# --- 2. ProjectDiscovery tools ---
install_pd_tool() {
    local name="$1" pkg="$2"
    if command -v "$name" >/dev/null 2>&1; then
        echo "[*] $name already installed, skipping."
    else
        echo "[*] Installing $name..."
        go install -v "$pkg" 2>&1 | tail -5
    fi
}

install_pd_tool "subfinder" "github.com/projectdiscovery/subfinder/v2/cmd/subfinder@latest"
install_pd_tool "httpx"     "github.com/projectdiscovery/httpx/cmd/httpx@latest"
install_pd_tool "nuclei"    "github.com/projectdiscovery/nuclei/v3/cmd/nuclei@latest"

# --- 3. Nuclei templates (includes http/takeovers/) ---
echo "[*] Updating nuclei templates..."
"$GOBIN/nuclei" -update-templates -silent || true

# --- 4. Python deps ---
echo "[*] Installing Python dependencies..."
if command -v pip3 >/dev/null 2>&1; then
    pip3 install --break-system-packages -q requests dnspython 2>/dev/null \
      || pip3 install -q requests dnspython
else
    echo "python3/pip3 not found. Install it first: sudo apt install python3 python3-pip" >&2
    exit 1
fi

# --- 5. Config scaffolding ---
if [ ! -f "$BASE_DIR/config/config.env" ]; then
    cp "$BASE_DIR/config/config.env.example" "$BASE_DIR/config/config.env"
    echo "[*] config/config.env created from template. You MUST fill in at least one notification channel."
fi
if [ ! -f "$BASE_DIR/config/domains.txt" ]; then
    cp "$BASE_DIR/config/domains.txt.example" "$BASE_DIR/config/domains.txt"
    echo "[*] config/domains.txt created from template. Fill in your target domains before running."
fi

mkdir -p "$BASE_DIR/data"

# --- 6. Permissions ---
chmod +x "$BASE_DIR/run.sh" "$BASE_DIR/monitor.sh" "$BASE_DIR/install_service.sh" "$BASE_DIR/uninstall_service.sh" 2>/dev/null || true
chmod +x "$BASE_DIR/scripts/"*.py

echo "=============================================="
echo " Setup complete!"
echo ""
echo " Next steps:"
echo "   1. Edit config/config.env  -> set at least one webhook (Discord/Slack/Telegram)"
echo "   2. Edit config/domains.txt -> list domains you're authorized to scan"
echo "   3. Start the bot:"
echo ""
echo "      a) Quick test run (dies if the terminal closes):"
echo "           nohup ./run.sh >> data/nohup.log 2>&1 &"
echo ""
echo "      b) RECOMMENDED - auto-restart forever + auto-start on reboot:"
echo "           sudo ./install_service.sh"
echo "         (runs via systemd, restarts on crash, comes back up after a reboot)"
echo "=============================================="
