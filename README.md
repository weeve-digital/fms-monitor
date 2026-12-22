# FMS Monitor

Lightweight monitoring service for FileMaker Server on Ubuntu. Tracks system metrics (CPU, memory, disk) and FileMaker-specific stats (clients, databases, server status), posting to a custom API.

## Features

- **System metrics**: CPU, memory, disk usage, load average
- **FileMaker metrics**: Connected clients, open databases, server status
- **Threshold alerts**: Immediate notifications when limits are breached
- **Log watching**: Real-time monitoring of Event.log and Access.log
- **Supabase-ready**: Designed to post to Supabase Edge Functions

## Quick Install

```bash
# Install latest version
curl -sSL https://raw.githubusercontent.com/yourusername/fms-monitor/main/install.sh | sudo bash

# Install specific version
curl -sSL https://raw.githubusercontent.com/yourusername/fms-monitor/main/install.sh | sudo bash -s v1.0.0
```

## Configuration

Edit `/etc/fms-monitor/.env`:

```bash
SERVER_ID=fms-production-01
MONITOR_API_URL=https://your-project.supabase.co/functions/v1/server-metrics
MONITOR_API_KEY=your-supabase-anon-key
FMS_ADMIN_USER=admin
FMS_ADMIN_PASS=your-password
```

## Usage

```bash
# Test configuration
sudo /opt/fms-monitor/fms-monitor.py --test

# Start service
sudo systemctl start fms-monitor

# Check status
sudo systemctl status fms-monitor

# View logs
journalctl -u fms-monitor -f
```

## Default Thresholds

| Metric | Threshold |
|--------|-----------|
| Disk   | 85%       |
| CPU    | 90%       |
| Memory | 90%       |

## API Payloads

### Metrics (every 5 minutes)
```json
{
  "system": {
    "server_id": "fms-production-01",
    "cpu_percent": 45.2,
    "memory_percent": 68.5,
    "disk_usage": {"/": {"percent": 72.1}}
  },
  "filemaker": {
    "fms_running": true,
    "connected_clients": 12,
    "open_databases": ["CRM", "Inventory"]
  }
}
```

### Alerts (immediate)
```json
{
  "server_id": "fms-production-01",
  "alert_type": "disk_high_/",
  "severity": "warning",
  "message": "Disk usage on / at 87%",
  "value": 87.0,
  "threshold": 85.0
}
```

## Uninstall

```bash
sudo systemctl stop fms-monitor
sudo systemctl disable fms-monitor
sudo rm /etc/systemd/system/fms-monitor.service
sudo rm -rf /opt/fms-monitor
# Optionally remove config: sudo rm -rf /etc/fms-monitor
sudo systemctl daemon-reload
```

## License

MIT
