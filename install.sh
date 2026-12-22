#!/bin/bash
# FMS Monitor Install/Update Script
# Usage:
#   curl -sSL https://raw.githubusercontent.com/OWNER/fms-monitor/main/install.sh | sudo bash
#   curl -sSL https://raw.githubusercontent.com/OWNER/fms-monitor/main/install.sh | sudo bash -s v1.0.0
set -e

REPO="${FMS_MONITOR_REPO:-weeve-digital/fms-monitor}"
INSTALL_DIR="/opt/fms-monitor"
CONFIG_DIR="/etc/fms-monitor"
VERSION="${1:-latest}"

echo ""
echo "=================================="
echo "  FMS Monitor Installer"
echo "=================================="
echo ""

# Determine download URL
if [ "$VERSION" = "latest" ]; then
    DOWNLOAD_URL="https://github.com/$REPO/releases/latest/download"
    echo "Installing latest version..."
else
    DOWNLOAD_URL="https://github.com/$REPO/releases/download/$VERSION"
    echo "Installing version $VERSION..."
fi

# Show current version if upgrading
if [ -f "$INSTALL_DIR/VERSION" ]; then
    CURRENT=$(cat "$INSTALL_DIR/VERSION")
    echo "Current version: $CURRENT"
fi

# Check for root
if [ "$EUID" -ne 0 ]; then
    echo "Error: Please run as root (sudo)"
    exit 1
fi

# Install Python dependencies
echo ""
echo "Checking Python dependencies..."
if ! python3 -c "import psutil" 2>/dev/null; then
    echo "Installing psutil..."
    pip3 install --break-system-packages psutil 2>/dev/null || pip3 install psutil
fi
if ! python3 -c "import requests" 2>/dev/null; then
    echo "Installing requests..."
    pip3 install --break-system-packages requests 2>/dev/null || pip3 install requests
fi
if ! python3 -c "import dotenv" 2>/dev/null; then
    echo "Installing python-dotenv..."
    pip3 install --break-system-packages python-dotenv 2>/dev/null || pip3 install python-dotenv
fi

# Create directories
mkdir -p "$INSTALL_DIR"
mkdir -p "$CONFIG_DIR"

# Download files
echo ""
echo "Downloading files..."
curl -fsSL "$DOWNLOAD_URL/fms-monitor.py" -o "$INSTALL_DIR/fms-monitor.py" || {
    echo "Error: Failed to download fms-monitor.py"
    echo "Check that the release exists at: $DOWNLOAD_URL"
    exit 1
}
curl -fsSL "$DOWNLOAD_URL/VERSION" -o "$INSTALL_DIR/VERSION" || echo "unknown" > "$INSTALL_DIR/VERSION"
curl -fsSL "$DOWNLOAD_URL/fms-monitor.service" -o /etc/systemd/system/fms-monitor.service

chmod +x "$INSTALL_DIR/fms-monitor.py"

# Create .env template if it doesn't exist
if [ ! -f "$CONFIG_DIR/.env" ]; then
    echo ""
    echo "Creating config template..."
    cat > "$CONFIG_DIR/.env" << 'ENVEOF'
# FMS Monitor Configuration
# Edit these values for your environment

# Server identifier (used in API payloads)
SERVER_ID=fms-server-01

# Monitoring API endpoint (your Supabase Edge Function URL)
MONITOR_API_URL=https://your-project.supabase.co/functions/v1/server-metrics
MONITOR_API_KEY=your-supabase-anon-key

# Log stream to Weeve Billing: from the client's page, Servers > Set up.
# With these set, MONITOR_API_URL and MONITOR_API_KEY can be removed.
# LOG_STREAM_URL=https://your-billing-app/api/monitoring/v1/logs
# LOG_STREAM_KEY=wbmk_...

# FileMaker Server admin credentials
FMS_ADMIN_USER=admin
FMS_ADMIN_PASS=your-filemaker-admin-password

# Optional overrides (defaults shown)
# FMS_LOGS_PATH=/opt/FileMaker/FileMaker Server/Logs
# METRICS_INTERVAL=300
# THRESHOLD_CHECK_INTERVAL=30
# LOG_STREAM_FILES=Event.log,Access.log
ENVEOF
    chmod 600 "$CONFIG_DIR/.env"

    echo ""
    echo "========================================"
    echo "  ACTION REQUIRED"
    echo "========================================"
    echo "Edit the config file with your settings:"
    echo ""
    echo "  sudo nano $CONFIG_DIR/.env"
    echo ""
    echo "Then start the service:"
    echo ""
    echo "  sudo systemctl start fms-monitor"
    echo "========================================"
else
    echo ""
    echo "Config file exists - preserving: $CONFIG_DIR/.env"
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
echo "Commands:"
echo "  sudo nano $CONFIG_DIR/.env           # Edit config"
echo "  sudo $INSTALL_DIR/fms-monitor.py --test  # Test config"
echo "  sudo systemctl start fms-monitor     # Start service"
echo "  sudo systemctl status fms-monitor    # Check status"
echo "  journalctl -u fms-monitor -f         # View logs"
echo ""
