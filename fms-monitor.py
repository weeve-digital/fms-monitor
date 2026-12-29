#!/usr/bin/env python3
"""
FMS Monitor - FileMaker Server Monitoring Service
Monitors system metrics and FileMaker Server health, posting to a custom API.
"""

import os
import sys
import time
import json
import re
import logging
import argparse
import threading
import subprocess
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, List, Dict, Any

import psutil
import requests
from dotenv import load_dotenv

# =============================================================================
# Configuration
# =============================================================================

CONFIG = {
    # Intervals (seconds)
    "metrics_interval": 300,          # 5 minutes - regular metrics posting
    "threshold_check_interval": 30,   # 30 seconds - threshold checking
    "alert_cooldown": 300,            # 5 minutes - per-alert-type cooldown
    "log_poll_interval": 2,           # 2 seconds - log file polling

    # Thresholds
    "disk_threshold_percent": 85,
    "cpu_threshold_percent": 90,
    "memory_threshold_percent": 90,

    # Disk paths to monitor
    "disk_paths": ["/", "/opt"],

    # FileMaker Server paths
    "fms_install_path": "/opt/FileMaker/FileMaker Server",
    "fms_logs_path": "/opt/FileMaker/FileMaker Server/Logs",
    "fmsadmin_path": "/opt/FileMaker/FileMaker Server/Database Server/bin/fmsadmin",

    # Logs sent to Weeve Billing, unless LOG_STREAM_FILES says otherwise. One
    # that isn't there is picked up if it appears.
    "log_stream_files": "Event.log,Access.log,scriptEvent.log,FMSEScriptErrors.log,fmdapi.log,fmodata.log,wpe0.log",

    # Log patterns to watch for
    "log_patterns": [
        (r"error", "error"),
        (r"warning", "warning"),
        (r"failed", "error"),
        (r"client .+ disconnected", "info"),
        (r"database .+ opened", "info"),
        (r"database .+ closed", "info"),
    ],
}


# =============================================================================
# Data Classes
# =============================================================================

@dataclass
class SystemMetrics:
    """System-level metrics snapshot."""
    timestamp: str
    server_id: str
    cpu_percent: float
    memory_percent: float
    memory_used_gb: float
    memory_total_gb: float
    disk_usage: Dict[str, Dict[str, Any]]
    load_average: List[float]
    uptime_seconds: float


@dataclass
class FileMakerMetrics:
    """FileMaker Server specific metrics."""
    timestamp: str
    server_id: str
    fms_running: bool
    fms_status: str
    connected_clients: int
    open_databases: List[str]
    fms_errors_recent: int


@dataclass
class AlertEvent:
    """Threshold alert event."""
    timestamp: str
    server_id: str
    alert_type: str
    severity: str
    message: str
    value: float
    threshold: float


@dataclass
class LogEvent:
    """Log file event."""
    timestamp: str
    server_id: str
    log_file: str
    severity: str
    message: str
    line_number: int


# =============================================================================
# Environment Loading
# =============================================================================

def load_environment(env_path: Optional[str] = None) -> Dict[str, str]:
    """
    Load environment variables from .env files.
    Priority: CLI arg > /etc/fms-monitor/.env > ~/.fms-monitor.env > ./.env
    """
    env_paths = [
        Path("/etc/fms-monitor/.env"),
        Path.home() / ".fms-monitor.env",
        Path(".env"),
    ]

    if env_path:
        env_paths.insert(0, Path(env_path))

    for path in env_paths:
        if path.exists():
            load_dotenv(path)
            logging.debug(f"Loaded environment from {path}")
            break

    # The log stream (LogStreamer) and the monitoring API are separate: with a
    # log stream set up, the monitoring API can be left out.
    stream_url = os.getenv("LOG_STREAM_URL", "").strip()
    stream_key = os.getenv("LOG_STREAM_KEY", "").strip()
    if bool(stream_url) != bool(stream_key):
        raise EnvironmentError("Set both LOG_STREAM_URL and LOG_STREAM_KEY, or neither")
    if stream_url and not re.match(r"https://|http://(localhost|127\.0\.0\.1)[:/]", stream_url):
        raise EnvironmentError("LOG_STREAM_URL must start with https://")

    # Required variables
    required = ["SERVER_ID", "FMS_ADMIN_USER", "FMS_ADMIN_PASS"]
    if not stream_url and not os.getenv("MONITOR_API_URL"):
        required += ["LOG_STREAM_URL", "LOG_STREAM_KEY"]
    elif os.getenv("MONITOR_API_URL"):
        required += ["MONITOR_API_URL", "MONITOR_API_KEY"]

    env = {}
    missing = []

    for var in required:
        value = os.getenv(var)
        if value:
            env[var] = value
        else:
            missing.append(var)

    if missing:
        raise EnvironmentError(f"Missing required environment variables: {', '.join(missing)}")

    # Optional variables with defaults
    env["FMS_LOGS_PATH"] = os.getenv("FMS_LOGS_PATH", CONFIG["fms_logs_path"])
    env["METRICS_INTERVAL"] = int(os.getenv("METRICS_INTERVAL", CONFIG["metrics_interval"]))
    env["THRESHOLD_CHECK_INTERVAL"] = int(os.getenv("THRESHOLD_CHECK_INTERVAL", CONFIG["threshold_check_interval"]))

    env["LOG_STREAM_URL"] = stream_url
    env["LOG_STREAM_KEY"] = stream_key
    env["LOG_STREAM_FILES"] = [
        name.strip() for name in (os.getenv("LOG_STREAM_FILES") or CONFIG["log_stream_files"]).split(",") if name.strip()
    ]
    env["LOG_STREAM_STATE"] = os.getenv("LOG_STREAM_STATE", "/var/lib/fms-monitor/log-stream.json")

    return env


# =============================================================================
# FileMaker Server Monitor
# =============================================================================

class FileMakerMonitor:
    """Monitors FileMaker Server status and metrics."""

    def __init__(self, fmsadmin_path: str, admin_user: str, admin_pass: str, logs_path: str):
        self.fmsadmin = fmsadmin_path
        self.admin_user = admin_user
        self.admin_pass = admin_pass
        self.logs_path = Path(logs_path)

    def _run_fmsadmin(self, command: List[str], timeout: int = 30) -> Optional[str]:
        """Run an fmsadmin command and return output."""
        try:
            full_cmd = [
                self.fmsadmin, "-u", self.admin_user, "-p", self.admin_pass
            ] + command

            result = subprocess.run(
                full_cmd,
                capture_output=True,
                text=True,
                timeout=timeout
            )

            if result.returncode == 0:
                return result.stdout
            else:
                logging.warning(f"fmsadmin {' '.join(command)} failed: {result.stderr}")
                return None

        except subprocess.TimeoutExpired:
            logging.error(f"fmsadmin {' '.join(command)} timed out")
            return None
        except Exception as e:
            logging.error(f"fmsadmin error: {e}")
            return None

    def is_running(self) -> bool:
        """Check if FileMaker Server is running via systemctl."""
        try:
            result = subprocess.run(
                ["systemctl", "is-active", "fmshelper"],
                capture_output=True,
                text=True,
                timeout=10
            )
            return result.stdout.strip() == "active"
        except Exception as e:
            logging.error(f"Error checking FMS status: {e}")
            return False

    def get_status(self) -> str:
        """Get FileMaker Server status string."""
        output = self._run_fmsadmin(["status"])
        if output:
            return output.strip()
        return "UNKNOWN"

    def get_connected_clients(self) -> int:
        """Get number of connected clients."""
        output = self._run_fmsadmin(["list", "clients"])
        if output:
            # Count non-header lines
            lines = [l for l in output.strip().split("\n") if l.strip()]
            # First line is header
            return max(0, len(lines) - 1)
        return 0

    def get_open_databases(self) -> List[str]:
        """Get list of open database names."""
        output = self._run_fmsadmin(["list", "files"])
        if not output:
            return []

        databases = []
        for line in output.strip().split("\n"):
            line = line.strip()
            if not line or line.startswith("File"):
                continue

            # Format: filelinux:/opt/FileMaker/FileMaker Server/Data/Databases/path/name.fmp12
            # Extract just the filename without extension
            if "/" in line:
                filename = line.split("/")[-1]
                if filename.endswith(".fmp12"):
                    filename = filename[:-6]
                databases.append(filename)

        return databases

    def get_recent_log_errors(self, minutes: int = 5) -> int:
        """Count errors in Event.log from the last N minutes."""
        event_log = self.logs_path / "Event.log"
        if not event_log.exists():
            return 0

        cutoff = datetime.now() - timedelta(minutes=minutes)
        error_count = 0

        try:
            with open(event_log, "r", errors="ignore") as f:
                for line in f:
                    # Try to parse timestamp - format varies by FMS version
                    # Common: "2024-01-15 10:30:45.123 -0500"
                    match = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line)
                    if match:
                        try:
                            ts = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
                            if ts < cutoff:
                                continue
                        except ValueError:
                            continue

                    if re.search(r"\berror\b", line, re.IGNORECASE):
                        error_count += 1

        except Exception as e:
            logging.warning(f"Error reading Event.log: {e}")

        return error_count


# =============================================================================
# Log File Watcher
# =============================================================================

class LogFileWatcher:
    """Watches log files for new entries matching patterns."""

    def __init__(self, logs_path: str, patterns: List[tuple], callback):
        self.logs_path = Path(logs_path)
        self.patterns = [(re.compile(p, re.IGNORECASE), sev) for p, sev in patterns]
        self.callback = callback
        self.file_positions: Dict[str, int] = {}
        self.running = False
        self.thread: Optional[threading.Thread] = None

    def start(self):
        """Start watching log files in background thread."""
        self.running = True
        self.thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.thread.start()
        logging.info("Log watcher started")

    def stop(self):
        """Stop watching."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)

    def _watch_loop(self):
        """Main watch loop."""
        log_files = ["Event.log", "Access.log"]

        # Initialize positions to end of files
        for log_name in log_files:
            log_path = self.logs_path / log_name
            if log_path.exists():
                self.file_positions[log_name] = log_path.stat().st_size

        while self.running:
            for log_name in log_files:
                self._check_log(log_name)
            time.sleep(CONFIG["log_poll_interval"])

    def _check_log(self, log_name: str):
        """Check a log file for new content."""
        log_path = self.logs_path / log_name
        if not log_path.exists():
            return

        current_size = log_path.stat().st_size
        last_pos = self.file_positions.get(log_name, 0)

        # Handle log rotation
        if current_size < last_pos:
            last_pos = 0

        if current_size <= last_pos:
            return

        try:
            with open(log_path, "r", errors="ignore") as f:
                f.seek(last_pos)
                line_number = sum(1 for _ in open(log_path, "r", errors="ignore"))

                for line in f:
                    line_number += 1
                    for pattern, severity in self.patterns:
                        if pattern.search(line):
                            self.callback(log_name, severity, line.strip(), line_number)
                            break

                self.file_positions[log_name] = f.tell()

        except Exception as e:
            logging.warning(f"Error reading {log_name}: {e}")


# =============================================================================
# Log Streamer
# =============================================================================

class LogStreamer:
    """
    Sends every line of the FileMaker logs to Weeve Billing, in batches.

    Its place in each file is saved only once a batch is accepted, so lines
    written while the network or this service is down are sent afterwards.
    A line is identified by its file (a new file_id each time the log rolls
    over) and its position, so a batch sent twice is stored once.
    """

    MAX_LINES = 500           # the API's limit per batch
    MAX_BYTES = 256 * 1024    # read at most this much per batch
    MAX_LINE_CHARS = 4000     # longer lines are cut
    HEARTBEAT = 300           # with nothing to send, say we're here this often
    MAX_BACKOFF = 300

    def __init__(self, url: str, key: str, logs_path: str, files: List[str], state_path: str):
        self.url = url
        self.key = key
        self.logs_path = Path(logs_path)
        self.files = files
        self.state_path = Path(state_path)
        self.state: Dict[str, Dict[str, Any]] = {}
        self.stopping = threading.Event()
        self.thread: Optional[threading.Thread] = None

    # -- Where we are in each file --

    @staticmethod
    def _place(inode: Optional[int], offset: int) -> Dict[str, Any]:
        return {"file_id": str(uuid.uuid4()), "inode": inode, "offset": offset}

    def load_state(self):
        try:
            self.state = json.loads(self.state_path.read_text())
        except FileNotFoundError:
            self.state = {}
        except (OSError, ValueError) as e:
            logging.warning(f"Log stream state unreadable, starting from now: {e}")
            self.state = {}
        for name in self.files:
            if name not in self.state:
                # First run: from the end of what's there. A log that doesn't
                # exist yet is read from its start when it appears.
                try:
                    st = os.stat(self.logs_path / name)
                    self.state[name] = self._place(st.st_ino, st.st_size)
                except FileNotFoundError:
                    self.state[name] = self._place(None, 0)
        self._save_state()

    def _save_state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(self.state))
        os.replace(tmp, self.state_path)

    def _start_file(self, name: str, inode: int) -> Dict[str, Any]:
        """A new run of a log. Saved before anything is sent, so a retry reuses its file_id."""
        self.state[name] = self._place(inode, 0)
        self._save_state()
        return self.state[name]

    def _find_rolled(self, inode: int) -> Optional[Path]:
        """The file a log was renamed to when it rolled over (Event-old.log)."""
        with os.scandir(self.logs_path) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False) and entry.stat().st_ino == inode:
                    return Path(entry.path)
        return None

    # -- Reading --

    def _read_lines(self, f, offset: int, finished: bool):
        """Whole lines from offset, as (offset, text), and where they end."""
        f.seek(offset)
        chunk = f.read(self.MAX_BYTES)
        lines = []
        pos = 0
        while pos < len(chunk) and len(lines) < self.MAX_LINES:
            end = chunk.find(b"\n", pos)
            if end == -1:
                # Still being written, unless the file is done with or the
                # line is bigger than a whole read.
                if not finished and not (pos == 0 and len(chunk) == self.MAX_BYTES):
                    break
                if finished and pos > 0 and len(chunk) == self.MAX_BYTES:
                    break
                end = len(chunk)
            text = chunk[pos:end].decode("utf-8", errors="replace").rstrip("\r")
            if text.strip():
                lines.append((offset + pos, text[:self.MAX_LINE_CHARS]))
            pos = min(end + 1, len(chunk))
        return lines, offset + pos

    def next_batch(self, name: str):
        """The next lines of a log, and its place once they're sent; None when there's nothing new."""
        place = self.state[name]
        try:
            f = open(self.logs_path / name, "rb")
        except FileNotFoundError:
            return None
        with f:
            st = os.fstat(f.fileno())
            if place["inode"] is None:
                place = {**place, "inode": st.st_ino}
            elif place["inode"] != st.st_ino:
                # Rolled over: finish the old file before starting the new one.
                rolled = self._find_rolled(place["inode"])
                if rolled:
                    with open(rolled, "rb") as old:
                        lines, end = self._read_lines(old, place["offset"], finished=True)
                    if end > place["offset"]:
                        return place, lines, {**place, "offset": end}
                place = self._start_file(name, st.st_ino)
            elif st.st_size < place["offset"]:
                place = self._start_file(name, st.st_ino)

            lines, end = self._read_lines(f, place["offset"], finished=False)
            if end == place["offset"]:
                return None
            return place, lines, {**place, "offset": end}

    # -- Sending --

    def post(self, lines: List[Dict[str, Any]]) -> int:
        """Posts a batch; returns the HTTP status, or 0 when it couldn't be reached."""
        try:
            response = requests.post(
                self.url,
                json={"lines": lines},
                headers={"Authorization": f"Bearer {self.key}"},
                timeout=30,
                # A redirected POST turns into a GET, which would look like success.
                allow_redirects=False,
            )
        except requests.RequestException as e:
            logging.warning(f"Log stream: can't reach the API: {e}")
            return 0
        if response.status_code != 200:
            logging.warning(f"Log stream: API said {response.status_code}: {response.text[:200]}")
        return response.status_code

    def send_next(self, name: str) -> Optional[bool]:
        """Sends a log's next batch. None: nothing to send. False: try it again later."""
        batch = self.next_batch(name)
        if batch is None:
            return None
        place, lines, after = batch
        if lines:
            read_at = datetime.now(timezone.utc).isoformat()
            status = self.post([
                {"file": name, "file_id": place["file_id"], "byte_offset": offset, "read_at": read_at, "text": text}
                for offset, text in lines
            ])
            if status in (400, 413):
                # It will never be accepted; don't hold up everything after it.
                logging.error(f"Log stream: skipped {len(lines)} lines of {name} the API refused")
            elif status != 200:
                return False
        self.state[name] = after
        self._save_state()
        return True

    def _run(self):
        backoff = 0
        last_call = 0.0
        while not self.stopping.is_set():
            wait = CONFIG["log_poll_interval"]
            try:
                results = []
                for name in self.files:
                    result = self.send_next(name)
                    results.append(result)
                    if result is False:
                        break
                    if result:
                        last_call = time.monotonic()
                        # Catching up, stay under the API's 120 calls a minute.
                        self.stopping.wait(0.6)
                if False not in results and time.monotonic() - last_call >= self.HEARTBEAT:
                    results.append(self.post([]) == 200)
                    last_call = time.monotonic()
                if False in results:
                    backoff = min(max(5, backoff * 2), self.MAX_BACKOFF)
                    wait = backoff
                else:
                    backoff = 0
                    if True in results:
                        wait = 0.1
            except Exception as e:
                logging.error(f"Log stream error: {e}")
                wait = 30
            self.stopping.wait(wait)

    def start(self):
        self.load_state()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        logging.info(f"Log stream started: {', '.join(self.files)}")

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=5)


# =============================================================================
# Server Monitor (Main Orchestrator)
# =============================================================================

class ServerMonitor:
    """Main monitoring orchestrator."""

    def __init__(self, env: Dict[str, str]):
        self.env = env
        self.server_id = env["SERVER_ID"]
        # Empty when only the log stream is set up.
        self.api_url = env.get("MONITOR_API_URL", "")
        self.api_key = env.get("MONITOR_API_KEY", "")

        self.fms_monitor = FileMakerMonitor(
            CONFIG["fmsadmin_path"],
            env["FMS_ADMIN_USER"],
            env["FMS_ADMIN_PASS"],
            env["FMS_LOGS_PATH"]
        )

        self.log_watcher = LogFileWatcher(
            env["FMS_LOGS_PATH"],
            CONFIG["log_patterns"],
            self._on_log_event
        )

        self.log_streamer = LogStreamer(
            env["LOG_STREAM_URL"],
            env["LOG_STREAM_KEY"],
            env["FMS_LOGS_PATH"],
            env["LOG_STREAM_FILES"],
            env["LOG_STREAM_STATE"]
        ) if env["LOG_STREAM_URL"] else None

        self.alert_cooldowns: Dict[str, datetime] = {}
        self.running = False

    def _post_to_api(self, endpoint: str, data: Dict) -> bool:
        """Post data to the monitoring API, if there is one."""
        if not self.api_url:
            return True
        try:
            url = f"{self.api_url.rstrip('/')}/{endpoint}"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }

            response = requests.post(url, json=data, headers=headers, timeout=30)

            if response.status_code in (200, 201):
                logging.debug(f"Posted to {endpoint}: {response.status_code}")
                return True
            else:
                logging.warning(f"API error {endpoint}: {response.status_code} - {response.text}")
                return False

        except Exception as e:
            logging.error(f"API request failed: {e}")
            return False

    def collect_system_metrics(self) -> SystemMetrics:
        """Collect current system metrics."""
        # Disk usage for configured paths
        disk_usage = {}
        for path in CONFIG["disk_paths"]:
            try:
                usage = psutil.disk_usage(path)
                disk_usage[path] = {
                    "total_gb": round(usage.total / (1024**3), 2),
                    "used_gb": round(usage.used / (1024**3), 2),
                    "free_gb": round(usage.free / (1024**3), 2),
                    "percent": usage.percent
                }
            except Exception as e:
                logging.warning(f"Could not get disk usage for {path}: {e}")

        # Memory
        mem = psutil.virtual_memory()

        # Uptime
        uptime = time.time() - psutil.boot_time()

        return SystemMetrics(
            timestamp=datetime.utcnow().isoformat() + "Z",
            server_id=self.server_id,
            cpu_percent=psutil.cpu_percent(interval=1),
            memory_percent=mem.percent,
            memory_used_gb=round(mem.used / (1024**3), 2),
            memory_total_gb=round(mem.total / (1024**3), 2),
            disk_usage=disk_usage,
            load_average=list(psutil.getloadavg()),
            uptime_seconds=uptime
        )

    def collect_fms_metrics(self) -> FileMakerMetrics:
        """Collect FileMaker Server metrics."""
        return FileMakerMetrics(
            timestamp=datetime.utcnow().isoformat() + "Z",
            server_id=self.server_id,
            fms_running=self.fms_monitor.is_running(),
            fms_status=self.fms_monitor.get_status(),
            connected_clients=self.fms_monitor.get_connected_clients(),
            open_databases=self.fms_monitor.get_open_databases(),
            fms_errors_recent=self.fms_monitor.get_recent_log_errors()
        )

    def check_thresholds(self, system: SystemMetrics, fms_running: bool):
        """Check metrics against thresholds and send alerts."""
        now = datetime.now()

        # CPU threshold
        if system.cpu_percent >= CONFIG["cpu_threshold_percent"]:
            self._send_alert("cpu_high", "warning",
                f"CPU usage at {system.cpu_percent}%",
                system.cpu_percent, CONFIG["cpu_threshold_percent"])

        # Memory threshold
        if system.memory_percent >= CONFIG["memory_threshold_percent"]:
            self._send_alert("memory_high", "warning",
                f"Memory usage at {system.memory_percent}%",
                system.memory_percent, CONFIG["memory_threshold_percent"])

        # Disk thresholds
        for path, usage in system.disk_usage.items():
            if usage["percent"] >= CONFIG["disk_threshold_percent"]:
                self._send_alert(f"disk_high_{path}", "warning",
                    f"Disk usage on {path} at {usage['percent']}%",
                    usage["percent"], CONFIG["disk_threshold_percent"])

        # FMS not running
        if not fms_running:
            self._send_alert("fms_down", "critical",
                "FileMaker Server is not running",
                0, 1)

    def _send_alert(self, alert_type: str, severity: str, message: str,
                    value: float, threshold: float):
        """Send an alert, respecting cooldown."""
        now = datetime.now()
        cooldown_key = f"{alert_type}_{severity}"

        if cooldown_key in self.alert_cooldowns:
            if now < self.alert_cooldowns[cooldown_key]:
                return  # Still in cooldown

        alert = AlertEvent(
            timestamp=datetime.utcnow().isoformat() + "Z",
            server_id=self.server_id,
            alert_type=alert_type,
            severity=severity,
            message=message,
            value=value,
            threshold=threshold
        )

        logging.warning(f"ALERT [{severity}]: {message}")

        if self._post_to_api("alerts", asdict(alert)):
            self.alert_cooldowns[cooldown_key] = now + timedelta(seconds=CONFIG["alert_cooldown"])

    def _on_log_event(self, log_file: str, severity: str, message: str, line_number: int):
        """Callback for log watcher events."""
        event = LogEvent(
            timestamp=datetime.utcnow().isoformat() + "Z",
            server_id=self.server_id,
            log_file=log_file,
            severity=severity,
            message=message[:500],  # Truncate long messages
            line_number=line_number
        )

        logging.info(f"Log event [{severity}] in {log_file}: {message[:100]}")
        self._post_to_api("logs", asdict(event))

    def run_test(self) -> bool:
        """Run a test collection and display results."""
        print("\n" + "="*60)
        print("FMS Monitor - Test Mode")
        print("="*60)

        print(f"\nServer ID: {self.server_id}")
        print(f"API URL: {self.api_url or 'none'}")

        print("\n--- System Metrics ---")
        system = self.collect_system_metrics()
        print(f"CPU: {system.cpu_percent}%")
        print(f"Memory: {system.memory_percent}% ({system.memory_used_gb}/{system.memory_total_gb} GB)")
        print(f"Load Average: {system.load_average}")
        for path, usage in system.disk_usage.items():
            print(f"Disk {path}: {usage['percent']}% ({usage['used_gb']}/{usage['total_gb']} GB)")

        print("\n--- FileMaker Server ---")
        fms = self.collect_fms_metrics()
        print(f"Running: {fms.fms_running}")
        print(f"Status: {fms.fms_status[:100] if fms.fms_status else 'N/A'}")
        print(f"Connected Clients: {fms.connected_clients}")
        print(f"Open Databases ({len(fms.open_databases)}): {', '.join(fms.open_databases[:10])}")
        if len(fms.open_databases) > 10:
            print(f"  ... and {len(fms.open_databases) - 10} more")
        print(f"Recent Errors: {fms.fms_errors_recent}")

        print("\n--- Threshold Check ---")
        self.check_thresholds(system, fms.fms_running)
        print("(Check complete - alerts shown above if any)")

        ok = True
        if self.log_streamer:
            print("\n--- Log Stream ---")
            print(f"URL: {self.log_streamer.url}")
            for name in self.log_streamer.files:
                found = (self.log_streamer.logs_path / name).exists()
                print(f"{name}: {'found' if found else 'not there yet'}")
            ok = self.log_streamer.post([]) == 200
            print("Key accepted" if ok else "FAILED - see the warning above")

        print("\n" + "="*60)
        return ok

    def run(self):
        """Main monitoring loop."""
        logging.info(f"Starting FMS Monitor for server: {self.server_id}")

        if self.api_url:
            self.log_watcher.start()
        if self.log_streamer:
            self.log_streamer.start()
        self.running = True

        last_metrics_time = 0

        try:
            # Metrics and alerts only go to the monitoring API.
            while self.running and not self.api_url:
                time.sleep(self.env["THRESHOLD_CHECK_INTERVAL"])

            while self.running:
                now = time.time()

                # Collect metrics
                system = self.collect_system_metrics()

                # Check thresholds (every threshold interval)
                self.check_thresholds(system, self.fms_monitor.is_running())

                # Post metrics (every metrics interval)
                if now - last_metrics_time >= self.env["METRICS_INTERVAL"]:
                    # Each fmsadmin call signs in, which FileMaker logs, so
                    # it's done only when there are metrics to send.
                    fms = self.collect_fms_metrics()
                    self._post_to_api("metrics", {
                        "system": asdict(system),
                        "filemaker": asdict(fms)
                    })
                    last_metrics_time = now

                # Sleep until next check
                time.sleep(self.env["THRESHOLD_CHECK_INTERVAL"])

        except KeyboardInterrupt:
            logging.info("Shutting down...")
        finally:
            self.running = False
            self.log_watcher.stop()
            if self.log_streamer:
                self.log_streamer.stop()


# =============================================================================
# Main Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="FileMaker Server Monitor")
    parser.add_argument("--test", action="store_true", help="Run test and exit")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument("--env", type=str, help="Path to .env file")

    args = parser.parse_args()

    # Setup logging
    log_level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    try:
        env = load_environment(args.env)
    except EnvironmentError as e:
        logging.error(str(e))
        sys.exit(1)

    monitor = ServerMonitor(env)

    if args.test:
        success = monitor.run_test()
        sys.exit(0 if success else 1)
    else:
        monitor.run()


if __name__ == "__main__":
    main()
