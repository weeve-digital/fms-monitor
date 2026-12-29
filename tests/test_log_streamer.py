"""Run with: python3 -m unittest discover tests"""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("fms_monitor", Path(__file__).parent.parent / "fms-monitor.py")
fms_monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fms_monitor)


class LogStreamerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = self.dir / "Event.log"
        self.sent = []
        self.status = 200

    def streamer(self):
        s = fms_monitor.LogStreamer("https://x", "k", str(self.dir), ["Event.log"], str(self.dir / "state" / "s.json"))

        def post(lines):
            if self.status == 200:
                self.sent += lines
            return self.status

        s.post = post
        s.load_state()
        return s

    def write(self, text, mode="ab"):
        with open(self.log, mode) as f:
            f.write(text.encode() if isinstance(text, str) else text)

    def drain(self, s):
        while s.send_next("Event.log"):
            pass

    def texts(self):
        return [line["text"] for line in self.sent]

    def test_starts_at_the_end_then_sends_new_lines(self):
        self.write("old\n")
        s = self.streamer()
        self.drain(s)
        self.write("a\r\n\nb\n")
        self.drain(s)
        self.assertEqual(self.texts(), ["a", "b"])
        self.assertEqual([line["byte_offset"] for line in self.sent], [4, 8])

    def test_waits_for_a_line_to_be_finished(self):
        self.write("")
        s = self.streamer()
        self.write("half")
        self.assertIsNone(s.send_next("Event.log"))
        self.write(" done\n")
        self.drain(s)
        self.assertEqual(self.texts(), ["half done"])

    def test_failed_batch_is_sent_again_with_the_same_identity(self):
        self.write("")
        s = self.streamer()
        self.write("a\n")
        self.status = 503
        self.assertIs(s.send_next("Event.log"), False)
        _, lines, _ = s.next_batch("Event.log")
        self.status = 200
        self.drain(s)
        self.assertEqual(self.texts(), ["a"])
        self.assertEqual(self.sent[0]["byte_offset"], lines[0][0])

    def test_refused_batch_does_not_block_later_lines(self):
        self.write("")
        s = self.streamer()
        self.write("bad\n")
        self.status = 400
        self.assertTrue(s.send_next("Event.log"))
        self.status = 200
        self.write("good\n")
        self.drain(s)
        self.assertEqual(self.texts(), ["good"])

    def test_restart_picks_up_lines_written_meanwhile(self):
        self.write("")
        self.streamer()
        self.write("while down\n")
        self.drain(self.streamer())
        self.assertEqual(self.texts(), ["while down"])

    def test_rollover_finishes_the_old_file_first(self):
        self.write("")
        s = self.streamer()
        self.write("a\n")
        self.drain(s)
        self.write("last of old")
        os.rename(self.log, self.dir / "Event-old.log")
        self.write("first of new\n")
        self.drain(s)
        self.assertEqual(self.texts(), ["a", "last of old", "first of new"])
        ids = [line["file_id"] for line in self.sent]
        self.assertEqual(ids[0], ids[1])
        self.assertNotEqual(ids[1], ids[2])

    def test_retry_after_rollover_keeps_the_new_file_id(self):
        self.write("")
        s = self.streamer()
        os.rename(self.log, self.dir / "Event-old.log")
        self.write("new\n")
        first = s.next_batch("Event.log")[0]["file_id"]
        self.assertEqual(self.streamer().next_batch("Event.log")[0]["file_id"], first)

    def test_truncated_file_starts_again_as_a_new_file(self):
        self.write("")
        s = self.streamer()
        self.write("aaaa\n")
        self.drain(s)
        self.write("b\n", "wb")
        self.drain(s)
        self.assertEqual(self.texts(), ["aaaa", "b"])
        self.assertNotEqual(self.sent[0]["file_id"], self.sent[1]["file_id"])

    def test_log_that_appears_later_is_read_from_its_start(self):
        s = self.streamer()
        self.assertIsNone(s.send_next("Event.log"))
        self.write("first\n")
        self.drain(s)
        self.assertEqual(self.texts(), ["first"])

    def test_big_backlog_goes_in_batches_without_loss(self):
        self.write("")
        s = self.streamer()
        expected = [f"line {i} " + "é" * 300 for i in range(1200)]
        self.write("\n".join(expected) + "\n")
        self.drain(s)
        self.assertEqual(self.texts(), expected)

    def test_logs_added_by_an_update_start_at_their_end(self):
        self.write("a\n")
        self.streamer()
        self.write("b\n")
        (self.dir / "fmdapi.log").write_text("old\n")
        s = self.streamer()
        s.files = ["Event.log", "fmdapi.log", "wpe0.log"]
        s.load_state()
        with open(self.dir / "fmdapi.log", "a") as f:
            f.write("new\n")
        for name in s.files:
            while s.send_next(name):
                pass
        self.assertEqual([(line["file"], line["text"]) for line in self.sent], [("Event.log", "b"), ("fmdapi.log", "new")])

    def test_enormous_line_and_bad_bytes(self):
        self.write("")
        s = self.streamer()
        self.write(b"x" * (300 * 1024) + b"\n\xff\xfeok\n")
        self.drain(s)
        self.assertEqual(self.texts()[-1], "\ufffd\ufffdok")
        self.assertTrue(all(len(t) <= 4000 for t in self.texts()))


if __name__ == "__main__":
    unittest.main()
