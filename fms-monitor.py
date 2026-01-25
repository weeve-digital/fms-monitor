#!/usr/bin/env python3
"""
FileMaker Server Monitor
========================
Monitors system resources, FileMaker Server stats, and log files.
Sends metrics to a Supabase-backed API.

Features:
- Scheduled metrics collection (every 5 minutes by default)
- Threshold-based alerts (immediate when breached)
- FileMaker Server status and client monitoring
- Real-time log file watching for errors/warnings

Author: Generated for FileMaker Server monitoring
License: MIT
"""

import os
import sys
import json
import time
import socket
import logging
import subprocess
import threading
import queue
from datetime import datetime, timezone, timedelta
from pathlib import Path
from dataclasses import dataclass, asdict, field
from typing import Optional, Dict, Any, List
import re

try:
    import psutil
    import requests
    from dotenv import load_dotenv
except ImportError as e:
    print("Missing required packages. Install with:")
    print("  pip3 install psutil requests python-dotenv")
    print(f"\nMissing: {e}")
    sys.exit(1)


# =============================================================================
# Load Environment Variables
# =============================================================================

def load_environment():
    """Load environment variables from .env files"""
    # Check multiple locations in order of priority
    env_paths = [
        Path("/etc/fms-monitor/.env"),      # Production location
        Path.home() / ".fms-monitor.env",   # User home directory
        Path(".env"),                        # Current directory (for development)
    ]
    
    for env_path in env_paths:
        if env_path.exists():
            load_dotenv(env_path)
            return str(env_path)
    
    return None

# Load environment on import
_env_file = load_environment()


# =============================================================================
# Configuration
# =============================================================================

CONFIG = {
    # Server identification - SET THIS FOR EACH SERVER
    "server_id": "fms-server-01",
    
    # API settings
    "api_url": "https://your-project.supabase.co/functions/v1/server-metrics",
    "api_key": "your-supabase-anon-key",
    
    # Timing intervals (in seconds)
    "metrics_interval": 300,           # 5 minutes - full metrics collection
    "threshold_check_interval": 30,    # 30 seconds - quick threshold checks
    
    # Alert thresholds
    "thresholds": {
        "disk_percent": 85,            # Alert when disk usage >= 85%
        "cpu_percent": 90,             # Alert when CPU usage >= 90%
        "ram_percent": 90,             # Alert when RAM usage >= 90%
        "fms_errors_per_minute": 5,    # Alert when errors exceed this rate
    },
    
    # FileMaker Server settings
    "filemaker": {
        "install_path": "/opt/FileMaker/FileMaker Server",
        "logs_path": "/opt/FileMaker/FileMaker Server/Logs",
        "fmsadmin_path": "/opt/FileMaker/FileMaker Server/Database Server/bin/fmsadmin",
        "admin_user": "admin",
        "admin_pass": "",              # Set via environment variable FMS_ADMIN_PASS
    },
    
    # Disk mounts to monitor
    "monitored_disks": ["/", "/opt"],
    
    # Log patterns to watch for
    "log_patterns": {
        "error": r"(error|failed|failure|critical|fatal)",
        "warning": r"(warning|warn|unable|cannot)",
        "client_disconnect": r"client .* disconnected",
        "database_closed": r"database .* closed",
        "backup": r"(backup|schedule)",
    }
}


# =============================================================================
# Data Classes
# =============================================================================

@dataclass
class SystemMetrics:
    """Scheduled system metrics payload"""
    server_id: str
    timestamp: str
    metric_type: str = "scheduled"
    
    # Disk metrics
    disks: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    
    # CPU metrics
    cpu_percent: float = 0.0
    cpu_load_avg_1: float = 0.0
    cpu_load_avg_5: float = 0.0
    cpu_load_avg_15: float = 0.0
    cpu_cores: int = 0
    
    # RAM metrics
    ram_percent: float = 0.0
    ram_used_mb: int = 0
    ram_total_mb: int = 0
    ram_available_mb: int = 0
    
    # FileMaker metrics
    fms_status: str = "unknown"
    fms_connected_clients: int = 0
    fms_open_databases: List[str] = field(default_factory=list)
    fms_errors_recent: int = 0


@dataclass
class AlertEvent:
    """Threshold alert payload"""
    server_id: str
    timestamp: str
    metric_type: str = "alert"
    alert_type: str = ""
    message: str = ""
    value: Any = None
    threshold: Any = None


@dataclass
class LogEvent:
    """Log file event payload"""
    server_id: str
    timestamp: str
    metric_type: str = "log"
    log_file: str = ""
    log_level: str = ""
    message: str = ""
    raw_line: str = ""


# =============================================================================
# FileMaker Integration
# =============================================================================

class FileMakerMonitor:
    """Monitors FileMaker Server status and statistics"""
    
    def __init__(self, config: dict):
        self.config = config
        self.fmsadmin = config.get("fmsadmin_path", "fmsadmin")
        self.admin_user = config.get("admin_user", "admin")
        self.admin_pass = config.get("admin_pass", "")
        self.logs_path = Path(config.get("logs_path", "/opt/FileMaker/FileMaker Server/Logs"))
        
    def _run_fmsadmin(self, command: str, args: List[str] = None) -> Optional[str]:
        """Run an fmsadmin command and return output"""
        try:
            cmd = [self.fmsadmin, command]
            if args:
                cmd.extend(args)
            cmd.extend(["-u", self.admin_user, "-p", self.admin_pass, "-y"])
            
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30
            )
            
            if result.returncode != 0:
                logging.debug(f"fmsadmin {command} returned: {result.stderr}")
                
            return result.stdout
            
        except subprocess.TimeoutExpired:
            logging.error(f"fmsadmin {command} timed out")
            return None
        except FileNotFoundError:
            logging.error(f"fmsadmin not found at {self.fmsadmin}")
            return None
        except Exception as e:
            logging.error(f"fmsadmin {command} failed: {e}")
            return None
    
    def get_server_status(self) -> str:
        """Check if FileMaker Server is running"""
        try:
            # Try systemctl first (modern Ubuntu)
            result = subprocess.run(
                ["systemctl", "is-active", "fmshelper"],
                capture_output=True,
                text=True,
                timeout=10
            )
            status = result.stdout.strip()
            
            if status == "active":
                return "active"
            elif status == "inactive":
                return "stopped"
            else:
                return status
                
        except FileNotFoundError:
            # Fallback: check if process is running
            try:
                result = subprocess.run(
                    ["pgrep", "-f", "fmserver"],
                    capture_output=True,
                    timeout=10
                )
                return "active" if result.returncode == 0 else "stopped"
            except:
                return "unknown"
        except Exception as e:
            logging.error(f"Error checking FMS status: {e}")
            return "unknown"
    
    def get_connected_clients(self) -> int:
        """Get number of connected clients"""
        output = self._run_fmsadmin("list", ["clients"])
        if output:
            # Count lines that aren't headers or empty
            lines = [l.strip() for l in output.strip().split('\n') 
                    if l.strip() and not l.strip().startswith('Client ID')]
            # Subtract header line if present
            return max(0, len(lines))
        return 0
    
    def get_open_databases(self) -> List[str]:
        """Get list of open/hosted databases"""
        output = self._run_fmsadmin("list", ["files"])
        if output:
            databases = []
            for line in output.strip().split('\n'):
                line = line.strip()
                # Skip empty lines
                if not line:
                    continue
                    
                # Each line is a full path like:
                # filelinux:/opt/FileMaker/FileMaker Server/Data/Databases/MyDB.fmp12
                
                # Extract just the filename from the path
                if '/' in line:
                    filename = line.rsplit('/', 1)[-1]  # Get last part after final /
                else:
                    filename = line
                
                # Remove .fmp12 extension for cleaner display
                db_name = filename.replace('.fmp12', '')
                
                # Skip if we ended up with empty string
                if db_name:
                    databases.append(db_name)
                    
            return databases
        return []
    
    def get_recent_log_errors(self, minutes: int = 5) -> int:
        """Count errors in Event.log from last N minutes"""
        event_log = self.logs_path / "Event.log"
        if not event_log.exists():
            logging.debug(f"Event.log not found at {event_log}")
            return 0
            
        error_count = 0
        cutoff_time = datetime.now() - timedelta(minutes=minutes)
        
        try:
            with open(event_log, 'r', errors='ignore') as f:
                # Read last 1000 lines (efficient for large logs)
                lines = f.readlines()[-1000:]
                
                for line in lines:
                    if 'Error' in line or 'error' in line:
                        # Try to parse timestamp
                        # FileMaker log format: 2024-01-15 10:30:45.123
                        match = re.search(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})', line)
                        if match:
                            try:
                                log_time = datetime.strptime(match.group(1), '%Y-%m-%d %H:%M:%S')
                                if log_time > cutoff_time:
                                    error_count += 1
                            except ValueError:
                                pass
                                
        except PermissionError:
            logging.error(f"Permission denied reading {event_log}")
        except Exception as e:
            logging.error(f"Error reading Event.log: {e}")
            
        return error_count


# =============================================================================
# Log File Watcher
# =============================================================================

class LogFileWatcher:
    """Watches FileMaker log files for new entries in real-time"""
    
    def __init__(self, logs_path: Path, patterns: dict, event_queue: queue.Queue, server_id: str):
        self.logs_path = logs_path
        self.patterns = {k: re.compile(v, re.IGNORECASE) for k, v in patterns.items()}
        self.event_queue = event_queue
        self.server_id = server_id
        self.file_positions = {}
        self.running = False
        self.thread = None
        
        # Files to watch
        self.watch_files = [
            "Event.log",
            "Access.log",
        ]
    
    def start(self):
        """Start watching log files"""
        if not self.logs_path.exists():
            logging.warning(f"Logs path does not exist: {self.logs_path}")
            return
            
        self.running = True
        
        # Initialize positions to end of files (don't process existing content)
        for filename in self.watch_files:
            filepath = self.logs_path / filename
            if filepath.exists():
                try:
                    self.file_positions[filename] = filepath.stat().st_size
                except:
                    self.file_positions[filename] = 0
        
        # Start watcher thread
        self.thread = threading.Thread(target=self._watch_loop, daemon=True, name="LogWatcher")
        self.thread.start()
        logging.info(f"Log watcher started for {self.logs_path}")
    
    def stop(self):
        """Stop watching log files"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
    
    def _watch_loop(self):
        """Main watch loop - runs in background thread"""
        while self.running:
            for filename in self.watch_files:
                try:
                    self._check_file(filename)
                except Exception as e:
                    logging.error(f"Error checking {filename}: {e}")
            time.sleep(2)  # Check every 2 seconds
    
    def _check_file(self, filename: str):
        """Check a single file for new content"""
        filepath = self.logs_path / filename
        if not filepath.exists():
            return
            
        try:
            current_size = filepath.stat().st_size
        except:
            return
            
        last_position = self.file_positions.get(filename, 0)
        
        if current_size > last_position:
            # File has grown - read new content
            try:
                with open(filepath, 'r', errors='ignore') as f:
                    f.seek(last_position)
                    new_lines = f.readlines()
                    
                    for line in new_lines:
                        self._process_line(filename, line.strip())
                    
                    self.file_positions[filename] = f.tell()
            except PermissionError:
                logging.debug(f"Permission denied reading {filename}")
            except Exception as e:
                logging.error(f"Error reading {filename}: {e}")
                
        elif current_size < last_position:
            # File was rotated/truncated - reset position
            self.file_positions[filename] = 0
    
    def _process_line(self, filename: str, line: str):
        """Process a log line and generate events if patterns match"""
        if not line:
            return
            
        for level, pattern in self.patterns.items():
            if pattern.search(line):
                event = LogEvent(
                    server_id=self.server_id,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    log_file=filename,
                    log_level=level,
                    message=line[:500],  # Truncate long messages
                    raw_line=line[:1000]
                )
                self.event_queue.put(event)
                break  # Only match first pattern


# =============================================================================
# Main Monitor Service
# =============================================================================

class ServerMonitor:
    """Main monitoring service that coordinates all monitoring activities"""
    
    def __init__(self, config: dict):
        self.config = config
        self.server_id = config["server_id"]
        self.event_queue = queue.Queue()
        self.running = False
        
        # Initialize FileMaker monitor
        self.fms = FileMakerMonitor(config.get("filemaker", {}))
        
        # Initialize log watcher
        logs_path = Path(config.get("filemaker", {}).get("logs_path", ""))
        self.log_watcher = LogFileWatcher(
            logs_path,
            config.get("log_patterns", {}),
            self.event_queue,
            self.server_id
        )
        
        # Track last threshold alert times to avoid spam
        self.last_alerts = {}
        self.alert_cooldown = 300  # 5 minutes between same alerts
        
    def collect_metrics(self) -> SystemMetrics:
        """Collect all system and FileMaker metrics"""
        
        # Disk usage for monitored mounts
        disks = {}
        for mount in self.config.get("monitored_disks", ["/"]):
            try:
                usage = psutil.disk_usage(mount)
                disks[mount] = {
                    "percent": usage.percent,
                    "used_gb": round(usage.used / (1024**3), 2),
                    "total_gb": round(usage.total / (1024**3), 2),
                    "free_gb": round(usage.free / (1024**3), 2),
                }
            except (FileNotFoundError, PermissionError):
                logging.debug(f"Cannot access disk mount: {mount}")
        
        # CPU metrics
        cpu_percent = psutil.cpu_percent(interval=1)
        load_avg = psutil.getloadavg()
        
        # Memory metrics
        mem = psutil.virtual_memory()
        
        # FileMaker stats
        fms_status = self.fms.get_server_status()
        fms_clients = 0
        fms_databases = []
        fms_errors = 0
        
        if fms_status == "active":
            fms_clients = self.fms.get_connected_clients()
            fms_databases = self.fms.get_open_databases()
            fms_errors = self.fms.get_recent_log_errors(5)
        
        return SystemMetrics(
            server_id=self.server_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
            disks=disks,
            cpu_percent=cpu_percent,
            cpu_load_avg_1=load_avg[0],
            cpu_load_avg_5=load_avg[1],
            cpu_load_avg_15=load_avg[2],
            cpu_cores=psutil.cpu_count(),
            ram_percent=mem.percent,
            ram_used_mb=round(mem.used / (1024**2)),
            ram_total_mb=round(mem.total / (1024**2)),
            ram_available_mb=round(mem.available / (1024**2)),
            fms_status=fms_status,
            fms_connected_clients=fms_clients,
            fms_open_databases=fms_databases,
            fms_errors_recent=fms_errors,
        )
    
    def check_thresholds(self) -> List[AlertEvent]:
        """Quick threshold check - runs more frequently than full metrics"""
        alerts = []
        thresholds = self.config.get("thresholds", {})
        now = time.time()
        
        # Disk thresholds
        for mount in self.config.get("monitored_disks", ["/"]):
            try:
                usage = psutil.disk_usage(mount)
                threshold = thresholds.get("disk_percent", 85)
                
                if usage.percent >= threshold:
                    alert_key = f"disk_{mount}"
                    if self._should_alert(alert_key, now):
                        alerts.append(AlertEvent(
                            server_id=self.server_id,
                            timestamp=datetime.now(timezone.utc).isoformat(),
                            alert_type="disk_high",
                            message=f"Disk usage on {mount} is {usage.percent}% (threshold: {threshold}%)",
                            value=usage.percent,
                            threshold=threshold
                        ))
            except:
                pass
        
        # CPU threshold (use load average for quick check)
        load = psutil.getloadavg()[0]
        cores = psutil.cpu_count() or 1
        cpu_percent = (load / cores) * 100
        cpu_threshold = thresholds.get("cpu_percent", 90)
        
        if cpu_percent >= cpu_threshold:
            if self._should_alert("cpu", now):
                alerts.append(AlertEvent(
                    server_id=self.server_id,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    alert_type="cpu_high",
                    message=f"CPU load is high: {cpu_percent:.1f}% (threshold: {cpu_threshold}%)",
                    value=round(cpu_percent, 1),
                    threshold=cpu_threshold
                ))
        
        # RAM threshold
        mem = psutil.virtual_memory()
        ram_threshold = thresholds.get("ram_percent", 90)
        
        if mem.percent >= ram_threshold:
            if self._should_alert("ram", now):
                alerts.append(AlertEvent(
                    server_id=self.server_id,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    alert_type="ram_high",
                    message=f"RAM usage is {mem.percent}% (threshold: {ram_threshold}%)",
                    value=mem.percent,
                    threshold=ram_threshold
                ))
        
        return alerts
    
    def _should_alert(self, key: str, now: float) -> bool:
        """Check if we should send this alert (implements cooldown)"""
        last_alert = self.last_alerts.get(key, 0)
        if now - last_alert >= self.alert_cooldown:
            self.last_alerts[key] = now
            return True
        return False
    
    def send_to_api(self, data: Any) -> bool:
        """Send data to the Supabase API"""
        try:
            # Convert dataclass to dict if needed
            if hasattr(data, '__dataclass_fields__'):
                payload = asdict(data)
            else:
                payload = data
            
            response = requests.post(
                self.config["api_url"],
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.config['api_key']}",
                    "Content-Type": "application/json",
                    "apikey": self.config['api_key'],  # Supabase also accepts this header
                },
                timeout=30
            )
            
            if response.status_code in (200, 201):
                logging.debug(f"Successfully sent {payload.get('metric_type', 'data')} to API")
                return True
            else:
                logging.error(f"API error: {response.status_code} - {response.text[:200]}")
                return False
                
        except requests.exceptions.Timeout:
            logging.error("API request timed out")
            return False
        except requests.exceptions.ConnectionError:
            logging.error("Could not connect to API")
            return False
        except requests.exceptions.RequestException as e:
            logging.error(f"Failed to send to API: {e}")
            return False
    
    def run(self):
        """Main run loop"""
        self.running = True
        logging.info(f"Server monitor starting for '{self.server_id}'...")
        logging.info(f"API endpoint: {self.config['api_url']}")
        
        # Start log watcher
        self.log_watcher.start()
        
        last_metrics_time = 0
        last_threshold_time = 0
        
        metrics_interval = self.config.get("metrics_interval", 300)
        threshold_interval = self.config.get("threshold_check_interval", 30)
        
        logging.info(f"Metrics interval: {metrics_interval}s, Threshold check interval: {threshold_interval}s")
        
        # Collect and send initial metrics immediately
        logging.info("Collecting initial metrics...")
        try:
            metrics = self.collect_metrics()
            if self.send_to_api(metrics):
                logging.info("Initial metrics sent successfully")
            last_metrics_time = time.time()
        except Exception as e:
            logging.error(f"Failed to collect initial metrics: {e}")
        
        while self.running:
            try:
                now = time.time()
                
                # Scheduled metrics collection
                if now - last_metrics_time >= metrics_interval:
                    logging.info("Collecting scheduled metrics...")
                    metrics = self.collect_metrics()
                    self.send_to_api(metrics)
                    last_metrics_time = now
                
                # Threshold checks (more frequent)
                if now - last_threshold_time >= threshold_interval:
                    alerts = self.check_thresholds()
                    for alert in alerts:
                        logging.warning(f"Threshold alert: {alert.message}")
                        self.send_to_api(alert)
                    last_threshold_time = now
                
                # Process log events from queue
                events_processed = 0
                while not self.event_queue.empty() and events_processed < 100:
                    try:
                        event = self.event_queue.get_nowait()
                        logging.info(f"Log event: [{event.log_level}] in {event.log_file}")
                        self.send_to_api(event)
                        events_processed += 1
                    except queue.Empty:
                        break
                
                time.sleep(1)
                
            except KeyboardInterrupt:
                raise
            except Exception as e:
                logging.error(f"Error in main loop: {e}")
                time.sleep(5)  # Back off on errors
    
    def stop(self):
        """Stop the monitor service"""
        logging.info("Stopping server monitor...")
        self.running = False
        self.log_watcher.stop()


# =============================================================================
# Entry Point
# =============================================================================

def load_config() -> dict:
    """Load configuration from defaults and environment variables"""
    config = CONFIG.copy()
    
    # Override with environment variables if present
    if os.environ.get("SERVER_ID"):
        config["server_id"] = os.environ["SERVER_ID"]
        
    if os.environ.get("MONITOR_API_URL"):
        config["api_url"] = os.environ["MONITOR_API_URL"]
        
    if os.environ.get("MONITOR_API_KEY"):
        config["api_key"] = os.environ["MONITOR_API_KEY"]
        
    if os.environ.get("FMS_ADMIN_USER"):
        config["filemaker"]["admin_user"] = os.environ["FMS_ADMIN_USER"]
        
    if os.environ.get("FMS_ADMIN_PASS"):
        config["filemaker"]["admin_pass"] = os.environ["FMS_ADMIN_PASS"]
        
    if os.environ.get("FMS_LOGS_PATH"):
        config["filemaker"]["logs_path"] = os.environ["FMS_LOGS_PATH"]
        
    if os.environ.get("METRICS_INTERVAL"):
        try:
            config["metrics_interval"] = int(os.environ["METRICS_INTERVAL"])
        except ValueError:
            pass
            
    if os.environ.get("THRESHOLD_CHECK_INTERVAL"):
        try:
            config["threshold_check_interval"] = int(os.environ["THRESHOLD_CHECK_INTERVAL"])
        except ValueError:
            pass
    
    return config


def setup_logging(debug: bool = False):
    """Configure logging"""
    level = logging.DEBUG if debug else logging.INFO
    
    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    
    # File handler
    log_file = Path('/var/log/fms-monitor.log')
    try:
        file_handler = logging.FileHandler(log_file)
        file_handler.setFormatter(formatter)
    except PermissionError:
        # Fall back to user directory if /var/log not writable
        log_file = Path.home() / 'fms-monitor.log'
        file_handler = logging.FileHandler(log_file)
        file_handler.setFormatter(formatter)
    
    # Configure root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)
    
    logging.info(f"Logging to {log_file}")


def main():
    """Main entry point"""
    import argparse
    
    parser = argparse.ArgumentParser(description='FileMaker Server Monitor')
    parser.add_argument('--debug', action='store_true', help='Enable debug logging')
    parser.add_argument('--test', action='store_true', help='Run single metrics collection and exit')
    parser.add_argument('--env', type=str, help='Path to .env file (optional)')
    args = parser.parse_args()
    
    # Load additional env file if specified
    if args.env:
        env_path = Path(args.env)
        if env_path.exists():
            load_dotenv(env_path, override=True)
            print(f"Loaded environment from: {env_path}")
        else:
            print(f"Warning: Specified env file not found: {env_path}")
    
    # Setup logging
    setup_logging(debug=args.debug)
    
    # Log which env file was loaded
    if _env_file:
        logging.info(f"Loaded environment from: {_env_file}")
    else:
        logging.warning("No .env file found, using environment variables only")
    
    # Load configuration
    config = load_config()
    
    # Validate required config
    if config["api_key"] == "your-supabase-anon-key" or not config["api_key"]:
        logging.error("API key not configured. Set MONITOR_API_KEY environment variable.")
        sys.exit(1)
        
    if config["api_url"] == "https://your-project.supabase.co/functions/v1/server-metrics":
        logging.warning("API URL appears to be default. Set MONITOR_API_URL environment variable.")
    
    # Create monitor
    monitor = ServerMonitor(config)
    
    if args.test:
        # Test mode - collect and display metrics once
        logging.info("Running in test mode...")
        metrics = monitor.collect_metrics()
        print("\n" + "="*60)
        print("COLLECTED METRICS")
        print("="*60)
        for key, value in asdict(metrics).items():
            print(f"  {key}: {value}")
        print("="*60)
        
        # Test API connection
        print("\nTesting API connection...")
        if monitor.send_to_api(metrics):
            print("✓ Successfully sent metrics to API")
        else:
            print("✗ Failed to send metrics to API")
        return
    
    # Run the monitor
    try:
        monitor.run()
    except KeyboardInterrupt:
        logging.info("Received shutdown signal")
        monitor.stop()
        sys.exit(0)


if __name__ == "__main__":
    main()
