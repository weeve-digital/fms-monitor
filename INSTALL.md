# FileMaker Server Monitor - Installation Guide

A monitoring service for Ubuntu-based FileMaker Servers that tracks system resources, FileMaker Server status, and log file events, sending data to a Supabase-backed API.

## Features

- **Scheduled Metrics** (every 5 minutes): CPU, RAM, disk usage, FileMaker client count, open databases
- **Threshold Alerts** (immediate): Triggers when CPU, RAM, or disk exceed configured thresholds
- **Log File Monitoring** (real-time): Watches FileMaker logs for errors, warnings, and key events
- **FileMaker Integration**: Connected clients, hosted databases, server status, recent errors

---

## Prerequisites

- Ubuntu 20.04+ (or similar Debian-based system)
- Python 3.8+
- FileMaker Server 19+ installed
- Supabase project with API endpoint configured
- Root or sudo access

---

## Quick Install

```bash
# 1. Install Python dependencies
sudo apt update
sudo apt install -y python3 python3-pip
sudo pip3 install psutil requests python-dotenv

# 2. Create installation directory
sudo mkdir -p /opt/fms-monitor
sudo mkdir -p /etc/fms-monitor

# 3. Copy the monitor script
sudo cp fms-monitor.py /opt/fms-monitor/
sudo chmod +x /opt/fms-monitor/fms-monitor.py

# 4. Create environment file (edit with your values)
sudo tee /etc/fms-monitor/.env << 'EOF'
SERVER_ID=fms-production-01
LOG_STREAM_URL=https://weeve-billing.netlify.app/api/monitoring/v1/logs
LOG_STREAM_KEY=wbmk_...
FMS_ADMIN_USER=admin
FMS_ADMIN_PASS=your-filemaker-admin-password
EOF

# 5. Secure the environment file
sudo chmod 600 /etc/fms-monitor/.env
sudo chown root:root /etc/fms-monitor/.env

# 6. Create log file with correct permissions
sudo touch /var/log/fms-monitor.log
sudo chmod 644 /var/log/fms-monitor.log

# 7. Install systemd service
sudo cp fms-monitor.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable fms-monitor
sudo systemctl start fms-monitor

# 8. Verify it's running
sudo systemctl status fms-monitor
```

---

## Detailed Installation

### Step 1: Install Dependencies

```bash
sudo apt update
sudo apt install -y python3 python3-pip

# Install Python packages system-wide
sudo pip3 install psutil requests python-dotenv

# Verify installation
python3 -c "import psutil, requests, dotenv; print('Dependencies OK')"
```

### Step 2: Create Directory Structure

```bash
# Application directory
sudo mkdir -p /opt/fms-monitor

# Configuration directory
sudo mkdir -p /etc/fms-monitor

# Set ownership
sudo chown root:root /opt/fms-monitor
sudo chown root:root /etc/fms-monitor
```

### Step 3: Install the Monitor Script

```bash
# Copy script to installation directory
sudo cp fms-monitor.py /opt/fms-monitor/

# Make executable
sudo chmod +x /opt/fms-monitor/fms-monitor.py

# Verify
ls -la /opt/fms-monitor/
```

### Step 4: Configure Environment Variables

Create the environment file with your specific values:

```bash
sudo nano /etc/fms-monitor/.env
```

Add the following content (edit values as needed):

```bash
# Server identification - unique name for this server
SERVER_ID=fms-production-01

# Weeve Billing: the client's page, Servers > Add server > Make a key
LOG_STREAM_URL=https://weeve-billing.netlify.app/api/monitoring/v1/logs
LOG_STREAM_KEY=wbmk_...

# FileMaker Server admin credentials
FMS_ADMIN_USER=admin
FMS_ADMIN_PASS=your-filemaker-admin-password

# Optional: Override FileMaker paths if non-standard
# FMS_LOGS_PATH=/opt/FileMaker/FileMaker Server/Logs

# Optional: Adjust timing (in seconds)
# METRICS_INTERVAL=300
# THRESHOLD_CHECK_INTERVAL=30
```

Secure the file:

```bash
sudo chmod 600 /etc/fms-monitor/.env
sudo chown root:root /etc/fms-monitor/.env
```

### Step 5: Create the Systemd Service

Create the service file:

```bash
sudo nano /etc/systemd/system/fms-monitor.service
```

Add the following content:

```ini
[Unit]
Description=FileMaker Server Monitor
Documentation=https://github.com/your-repo/fms-monitor
After=network.target fmshelper.service
Wants=fmshelper.service

[Service]
Type=simple
User=root
Group=root

# Working directory
WorkingDirectory=/opt/fms-monitor

# Load environment variables (optional - script auto-loads .env)
EnvironmentFile=/etc/fms-monitor/.env

# Run the monitor
ExecStart=/usr/bin/python3 /opt/fms-monitor/fms-monitor.py

# Restart on failure
Restart=always
RestartSec=30

# Logging
StandardOutput=journal
StandardError=journal
SyslogIdentifier=fms-monitor

[Install]
WantedBy=multi-user.target
```

### Step 6: Enable and Start the Service

```bash
# Reload systemd to pick up new service
sudo systemctl daemon-reload

# Enable service to start on boot
sudo systemctl enable fms-monitor

# Start the service
sudo systemctl start fms-monitor

# Check status
sudo systemctl status fms-monitor
```

---

## Configuration Reference

### Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SERVER_ID` | Yes | `fms-server-01` | Unique identifier for this server |
| `LOG_STREAM_URL` | Yes* | - | Weeve Billing's log endpoint |
| `LOG_STREAM_KEY` | Yes* | - | This server's own key, from Weeve Billing |
| `LOG_STREAM_FILES` | No | `Event.log,Access.log,scriptEvent.log,FMSEScriptErrors.log,fmdapi.log,fmodata.log,wpe0.log` | Logs to send, separated by commas |
| `MONITOR_API_URL` | No* | - | Your own API for metrics and alerts |
| `MONITOR_API_KEY` | No* | - | Its key |
| `FMS_ADMIN_USER` | Yes | `admin` | FileMaker Server admin username |
| `FMS_ADMIN_PASS` | Yes | - | FileMaker Server admin password |
| `FMS_LOGS_PATH` | No | `/opt/FileMaker/FileMaker Server/Logs` | Path to FMS logs |
| `METRICS_INTERVAL` | No | `300` | Seconds between full metrics collection |
| `THRESHOLD_CHECK_INTERVAL` | No | `30` | Seconds between threshold checks |

\* Set the `LOG_STREAM_` pair, the `MONITOR_API_` pair, or both.

### Default Thresholds

These are configured in the script and trigger immediate alerts:

| Metric | Threshold | Description |
|--------|-----------|-------------|
| Disk Usage | 85% | Alert when any monitored disk exceeds 85% |
| CPU Usage | 90% | Alert when CPU load exceeds 90% |
| RAM Usage | 90% | Alert when memory usage exceeds 90% |

### Monitored Disk Paths

By default, the monitor watches:
- `/` (root filesystem)
- `/opt` (where FileMaker is typically installed)

To modify, edit the `monitored_disks` list in the script.

---

## Testing

### Test Mode

Run a single metrics collection to verify everything is working:

```bash
# Simply run with --test flag (auto-loads /etc/fms-monitor/.env)
sudo python3 /opt/fms-monitor/fms-monitor.py --test
```

This will:
1. Auto-load settings from `/etc/fms-monitor/.env`
2. Collect all metrics once
3. Display them in the console
4. Attempt to send to the API
5. Report success/failure

You can also specify a custom .env file:

```bash
python3 /opt/fms-monitor/fms-monitor.py --test --env /path/to/custom/.env
```

### Debug Mode

Run with verbose logging:

```bash
sudo python3 /opt/fms-monitor/fms-monitor.py --debug
```

### Manual Run (Foreground)

```bash
# Stop the service first
sudo systemctl stop fms-monitor

# Run manually (auto-loads .env)
sudo python3 /opt/fms-monitor/fms-monitor.py

# Press Ctrl+C to stop, then restart service
sudo systemctl start fms-monitor
```

---

## Managing the Service

### Common Commands

```bash
# Check status
sudo systemctl status fms-monitor

# View logs (live)
sudo journalctl -u fms-monitor -f

# View last 100 log lines
sudo journalctl -u fms-monitor -n 100

# Restart service
sudo systemctl restart fms-monitor

# Stop service
sudo systemctl stop fms-monitor

# Start service
sudo systemctl start fms-monitor

# Disable service (won't start on boot)
sudo systemctl disable fms-monitor
```

### Log Files

- **Systemd journal**: `journalctl -u fms-monitor`
- **Application log**: `/var/log/fms-monitor.log`

### Log Rotation

Create a logrotate configuration:

```bash
sudo nano /etc/logrotate.d/fms-monitor
```

Add:

```
/var/log/fms-monitor.log {
    daily
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    create 644 root root
}
```

---

## Troubleshooting

### Service Won't Start

1. Check the logs:
   ```bash
   sudo journalctl -u fms-monitor -n 50
   ```

2. Verify environment file exists and is readable:
   ```bash
   sudo cat /etc/fms-monitor/.env
   ```

3. Test Python dependencies:
   ```bash
   python3 -c "import psutil, requests, dotenv; print('OK')"
   ```

4. Run manually to see errors:
   ```bash
   sudo python3 /opt/fms-monitor/fms-monitor.py --debug
   ```

### Can't Connect to FileMaker Server

1. Verify FileMaker Server is running:
   ```bash
   sudo systemctl status fmshelper
   ```

2. Test fmsadmin manually:
   ```bash
   /opt/FileMaker/FileMaker\ Server/Database\ Server/bin/fmsadmin list files -u admin -p yourpassword
   ```

3. Check credentials in `/etc/fms-monitor/.env`

### API Connection Errors

1. Test API connectivity:
   ```bash
   curl -X POST https://your-project.supabase.co/functions/v1/server-metrics \
     -H "Authorization: Bearer your-api-key" \
     -H "Content-Type: application/json" \
     -d '{"test": true}'
   ```

2. Verify the API URL and key are correct

3. Check firewall allows outbound HTTPS (port 443)

### High Memory/CPU Usage

The monitor is designed to be lightweight, but if you see issues:

1. Increase the check intervals in `/etc/fms-monitor/env`:
   ```bash
   METRICS_INTERVAL=600
   THRESHOLD_CHECK_INTERVAL=60
   ```

2. Restart the service:
   ```bash
   sudo systemctl restart fms-monitor
   ```

---

## Updating

To update the monitor script:

```bash
# Stop service
sudo systemctl stop fms-monitor

# Backup current version
sudo cp /opt/fms-monitor/fms-monitor.py /opt/fms-monitor/fms-monitor.py.bak

# Copy new version
sudo cp fms-monitor.py /opt/fms-monitor/

# Start service
sudo systemctl start fms-monitor

# Verify
sudo systemctl status fms-monitor
```

---

## Uninstalling

```bash
# Stop and disable service
sudo systemctl stop fms-monitor
sudo systemctl disable fms-monitor

# Remove service file
sudo rm /etc/systemd/system/fms-monitor.service
sudo systemctl daemon-reload

# Remove application files
sudo rm -rf /opt/fms-monitor
sudo rm -rf /etc/fms-monitor
sudo rm /var/log/fms-monitor.log

# Optionally remove logrotate config
sudo rm /etc/logrotate.d/fms-monitor
```

---

## Security Considerations

1. **Credentials**: The `.env` file contains sensitive credentials. Ensure it's only readable by root (`chmod 600`).

2. **FileMaker Admin**: Consider creating a dedicated admin account with minimal permissions for monitoring.

3. **Network**: The monitor only makes outbound HTTPS connections to your API. No inbound ports are required.

---

## API Payload Examples

### Scheduled Metrics

```json
{
  "server_id": "fms-production-01",
  "timestamp": "2024-01-15T10:30:00.000Z",
  "metric_type": "scheduled",
  "disks": {
    "/": {"percent": 45.2, "used_gb": 23.5, "total_gb": 52.0, "free_gb": 28.5},
    "/opt": {"percent": 62.1, "used_gb": 124.2, "total_gb": 200.0, "free_gb": 75.8}
  },
  "cpu_percent": 23.5,
  "cpu_load_avg_1": 1.25,
  "cpu_load_avg_5": 1.10,
  "cpu_load_avg_15": 0.95,
  "cpu_cores": 4,
  "ram_percent": 68.2,
  "ram_used_mb": 5456,
  "ram_total_mb": 8000,
  "ram_available_mb": 2544,
  "fms_status": "active",
  "fms_connected_clients": 12,
  "fms_open_databases": ["MainDB", "ReportingDB", "Archive"],
  "fms_errors_recent": 0
}
```

### Alert Event

```json
{
  "server_id": "fms-production-01",
  "timestamp": "2024-01-15T10:35:22.000Z",
  "metric_type": "alert",
  "alert_type": "disk_high",
  "message": "Disk usage on /opt is 87% (threshold: 85%)",
  "value": 87,
  "threshold": 85
}
```

### Log Event

```json
{
  "server_id": "fms-production-01",
  "timestamp": "2024-01-15T10:36:45.000Z",
  "metric_type": "log",
  "log_file": "Event.log",
  "log_level": "error",
  "message": "Error 401: Authentication failed for user 'jsmith'",
  "raw_line": "2024-01-15 10:36:45.123 Error 401: Authentication failed for user 'jsmith'"
}
```

---

## Support

For issues or feature requests, contact your system administrator or submit an issue to the project repository.
