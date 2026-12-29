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
curl -sSL https://raw.githubusercontent.com/weeve-digital/fms-monitor/main/install.sh | sudo bash

# Install specific version
curl -sSL https://raw.githubusercontent.com/weeve-digital/fms-monitor/main/install.sh | sudo bash -s v1.0.0
```

## Configuration

Edit `/etc/fms-monitor/.env`:

```bash
SERVER_ID=fms-production-01
LOG_STREAM_URL=https://weeve-billing.netlify.app/api/monitoring/v1/logs
LOG_STREAM_KEY=wbmk_...
FMS_ADMIN_USER=admin
FMS_ADMIN_PASS=your-password
```

### Log stream to Weeve Billing

Sends every line of these logs to Weeve Billing, where they show on the client's page. Add the server there first (Servers › Add server), make its key, and put it in `LOG_STREAM_KEY`. Each server needs its own key. Check it with `--test`. To send a different set, list them in `LOG_STREAM_FILES`.

| Log | Holds |
|-----|-------|
| `Event.log` | Server events, schedules |
| `Access.log` | Clients connecting and opening files |
| `scriptEvent.log` | Errors in scripts run on the server |
| `FMSEScriptErrors.log` | Errors from scripts that use Set Error Logging |
| `fmdapi.log` | Data API calls |
| `fmodata.log` | OData calls |
| `wpe0.log` | WebDirect |

A log the server doesn't have is skipped until it appears. After updating from 1.1, the added logs are sent from the time of the update; what's already in them isn't.

Metrics and alerts are separate and optional: they're sent only if `MONITOR_API_URL` and `MONITOR_API_KEY` are set, to an API of your own. Weeve Billing doesn't take them. Without them, the service never signs in to FileMaker Server except for `--test`, so it adds nothing to the logs it sends.

It starts from the end of the logs the first time. After that it keeps its place in `/var/lib/fms-monitor/log-stream.json`, so lines written while the network or the service is down are sent once it's back. Access.log and the API and WebDirect logs name the people and devices that connect.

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
