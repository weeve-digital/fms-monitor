#!/bin/bash
# FMS Monitor Install/Update Script
# Usage:
#   curl -sSL https://raw.githubusercontent.com/weeve-digital/fms-monitor/main/install.sh | sudo bash
#   curl -sSL https://raw.githubusercontent.com/weeve-digital/fms-monitor/main/install.sh | sudo bash -s v1.0.0
set -e

REPO="weeve-digital/fms-monitor"
INSTALL_DIR="/opt/fms-monitor"
CONFIG_DIR="/etc/fms-monitor"
VERSION="${1:-main}"

echo ""
echo "=================================="
echo "  FMS Monitor Installer"
echo "=================================="
echo ""

# Determine download URL (use raw GitHub, works for branches and tags)
DOWNLOAD_URL="https://raw.githubusercontent.com/$REPO/$VERSION"
echo "Installing from: $VERSION"

# Check for root
if [ "$EUID" -ne 0 ]; then
    echo "Error: Please run as root (sudo)"
    exit 1
fi

# Install Python dependencies
echo ""
echo "Checking Python dependencies..."
# The service runs /usr/bin/python3, so that's the one that needs them.
has_deps() { /usr/bin/python3 -c "import psutil, requests, dotenv" 2>/dev/null; }

# Ubuntu's own packages first: a new server often has no pip.
if ! has_deps && command -v apt-get >/dev/null; then
    echo "Installing python3-psutil, python3-requests and python3-dotenv..."
    # stdin is this script when it's piped to bash, so keep apt off it.
    # needrestart only lists services: it must never restart FileMaker Server.
    export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
    apt-get update -qq </dev/null || true
    apt-get install -y -qq python3-psutil python3-requests python3-dotenv </dev/null || true
fi
if ! has_deps && /usr/bin/python3 -m pip --version >/dev/null 2>&1; then
    /usr/bin/python3 -m pip install --quiet --break-system-packages psutil requests python-dotenv 2>/dev/null || \
    /usr/bin/python3 -m pip install --quiet psutil requests python-dotenv || true
fi
if ! has_deps; then
    echo "Error: Couldn't install the Python packages psutil, requests and python-dotenv."
    echo "On Ubuntu, try: sudo add-apt-repository universe && sudo apt install python3-psutil python3-requests python3-dotenv"
    exit 1
fi

# Create directories
mkdir -p "$INSTALL_DIR"
mkdir -p "$CONFIG_DIR"

# Download files
echo "Downloading files..."
curl -fsSL "$DOWNLOAD_URL/fms-monitor.py" -o "$INSTALL_DIR/fms-monitor.py" || {
    echo "Error: Failed to download. Check the version/branch exists."
    exit 1
}
curl -fsSL "$DOWNLOAD_URL/VERSION" -o "$INSTALL_DIR/VERSION" 2>/dev/null || echo "$VERSION" > "$INSTALL_DIR/VERSION"
curl -fsSL "$DOWNLOAD_URL/fms-monitor.service" -o /etc/systemd/system/fms-monitor.service

chmod +x "$INSTALL_DIR/fms-monitor.py"

# Create .env template if missing
if [ ! -f "$CONFIG_DIR/.env" ]; then
    echo ""
    echo "Creating config template..."
    cat > "$CONFIG_DIR/.env" << 'ENVEOF'
# FMS Monitor Configuration

SERVER_ID=fms-server-01
MONITOR_API_URL=https://your-project.supabase.co/functions/v1/server-metrics
MONITOR_API_KEY=your-supabase-anon-key
FMS_ADMIN_USER=admin
FMS_ADMIN_PASS=your-filemaker-admin-password

# Log stream to Weeve Billing: from the client's page, Servers > Set up.
# With these set, MONITOR_API_URL and MONITOR_API_KEY can be removed.
# LOG_STREAM_URL=https://your-billing-app/api/monitoring/v1/logs
# LOG_STREAM_KEY=wbmk_...
ENVEOF
    chmod 600 "$CONFIG_DIR/.env"
    
    echo ""
    echo "========================================"
    echo "  Edit config before starting:"
    echo "  sudo nano $CONFIG_DIR/.env"
    echo "========================================"
else
    echo "Config exists: $CONFIG_DIR/.env"
fi

# Reload systemd
systemctl daemon-reload
systemctl enable fms-monitor 2>/dev/null || true

# Show result
NEW_VERSION=$(cat "$INSTALL_DIR/VERSION" 2>/dev/null || echo "unknown")
echo ""
echo "=================================="
echo "  FMS Monitor $NEW_VERSION installed"
echo "=================================="
echo ""
echo "  sudo nano $CONFIG_DIR/.env        # Edit config"
echo "  sudo fms-monitor.py --test        # Test"
echo "  sudo systemctl start fms-monitor  # Start"
echo ""
