"""Run with: python3 -m unittest discover tests"""

import importlib.util
import unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("fms_monitor", Path(__file__).parent.parent / "fms-monitor.py")
fms_monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fms_monitor)


class StatusChecksTest(unittest.TestCase):
    """Every fmsadmin call signs in to FileMaker Server, and fills Event.log."""

    def run_for(self, loops, **env):
        """Runs the main loop for some 30-second checks; returns the fmsadmin and API calls."""
        monitor = fms_monitor.ServerMonitor({
            "SERVER_ID": "s", "FMS_ADMIN_USER": "u", "FMS_ADMIN_PASS": "p", "FMS_LOGS_PATH": "/nowhere",
            "LOG_STREAM_URL": "", "METRICS_INTERVAL": 300, "THRESHOLD_CHECK_INTERVAL": 30, **env,
        })
        monitor.log_watcher = mock.Mock()
        monitor.collect_system_metrics = lambda: fms_monitor.SystemMetrics("t", "s", 1, 1, 1, 1, {}, [], 1)
        monitor.fms_monitor.is_running = lambda: True
        monitor.fms_monitor._run_fmsadmin = mock.Mock(return_value="")
        monitor._post_to_api = mock.Mock(return_value=True)
        clock = [1000.0]

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] >= 1000 + loops * 30:
                raise KeyboardInterrupt

        with mock.patch.object(fms_monitor.time, "sleep", sleep), \
                mock.patch.object(fms_monitor.time, "time", lambda: clock[0]):
            monitor.run()
        return monitor.fms_monitor._run_fmsadmin.call_count, monitor._post_to_api.call_count

    def test_never_signs_in_without_a_monitoring_api(self):
        self.assertEqual(self.run_for(40), (0, 0))

    def test_signs_in_only_when_sending_metrics(self):
        fmsadmin, posts = self.run_for(20, MONITOR_API_URL="https://x", MONITOR_API_KEY="k")
        self.assertEqual(posts, 2)
        self.assertEqual(fmsadmin, 4)

    def test_failure_says_why_whichever_output_it_is_on(self):
        monitor = fms_monitor.FileMakerMonitor("fmsadmin", "admin", "secret", "/tmp")
        for out, err in (("Error: 10502\n", ""), ("", "Error: 10502\n")):
            result = mock.Mock(returncode=1, stdout=out, stderr=err)
            with mock.patch.object(fms_monitor.subprocess, "run", return_value=result), self.assertLogs(level="WARNING") as logs:
                self.assertIsNone(monitor._run_fmsadmin(["list", "files"]))
            self.assertIn("fmsadmin list files failed (1): Error: 10502", logs.output[0])
            self.assertNotIn("secret", logs.output[0])


if __name__ == "__main__":
    unittest.main()
