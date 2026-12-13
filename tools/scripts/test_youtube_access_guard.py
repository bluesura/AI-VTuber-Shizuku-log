#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import youtube_access_guard as yag  # noqa: E402


class YoutubeAccessGuardTest(unittest.TestCase):
    def test_circuit_breaker_trip_assert_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            yag.assert_not_tripped(root)
            yag.trip_circuit_breaker(
                script="test_script.py",
                reason="HTTP Error 429",
                video_id="Pybth-Hn9wQ",
                status_code=429,
                repo_root=root,
            )
            with self.assertRaises(yag.RateLimitTrippedError):
                yag.assert_not_tripped(root)
            self.assertTrue(yag.reset_circuit_breaker(root))
            yag.assert_not_tripped(root)

    def test_run_ytdlp_guarded_logs_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_runner(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

            res = yag.run_ytdlp_guarded(
                ["yt-dlp", "--dump-json", "https://www.youtube.com/watch?v=Pybth-Hn9wQ"],
                script="update_shizuku_logs.py",
                action="fetch_streams",
                video_id="Pybth-Hn9wQ",
                repo_root=root,
                runner=fake_runner,
            )
            self.assertEqual(res.returncode, 0)
            log_lines = yag.access_log_path(root).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(log_lines), 1)
            entry = json.loads(log_lines[0])
            self.assertEqual(entry["script"], "update_shizuku_logs.py")
            self.assertFalse(entry["rate_limited"])

    def test_run_ytdlp_guarded_trips_on_bot_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_runner(cmd, **_kwargs):
                return subprocess.CompletedProcess(
                    cmd,
                    1,
                    stdout="",
                    stderr="ERROR: [youtube] Pybth-Hn9wQ: Sign in to confirm you're not a bot",
                )

            with self.assertRaises(yag.RateLimitTrippedError):
                yag.run_ytdlp_guarded(
                    ["yt-dlp", "https://www.youtube.com/watch?v=Pybth-Hn9wQ"],
                    script="download_youtube_subtitles.py",
                    action="download_subs",
                    video_id="Pybth-Hn9wQ",
                    repo_root=root,
                    runner=fake_runner,
                )
            cb = yag.read_circuit_breaker(root)
            self.assertIsNotNone(cb)
            self.assertTrue(cb["tripped"])
            status = yag.summarize_status(root)
            self.assertEqual(status["rate_limit_events"], 1)

    def test_safe_ytdlp_flags_media_download(self) -> None:
        flags = yag.safe_ytdlp_flags(media_download=True)
        self.assertIn("--concurrent-fragments", flags)
        self.assertIn("1", flags)
        self.assertIn("--limit-rate", flags)
        self.assertIn("--sleep-requests", flags)
        self.assertIn("--retry-sleep", flags)

    def test_dns_failure_recovers_without_tripping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            failure = subprocess.CompletedProcess(["yt-dlp"], 1, stdout="", stderr="[Errno 11001] getaddrinfo failed")
            success = subprocess.CompletedProcess(["yt-dlp"], 0, stdout="{}", stderr="")
            runner = Mock(side_effect=[failure, failure, success])
            sleeps = []
            self.assertEqual(yag.run_ytdlp_guarded(["yt-dlp"], script="test", action="read", repo_root=root,
                                                  runner=runner, sleep_fn=sleeps.append).returncode, 0)
            self.assertEqual(sleeps, [5.0, 15.0])
            self.assertEqual(runner.call_count, 3)
            self.assertIsNone(yag.read_circuit_breaker(root))
            events = yag.summarize_status(root)["recent_events"]
            self.assertEqual([x["dns_error"] for x in events], [True, True, False])

    def test_dns_retry_stops_on_actual_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runner = Mock(side_effect=[
                subprocess.CompletedProcess([], 1, stdout="", stderr="getaddrinfo failed"),
                subprocess.CompletedProcess([], 1, stdout="", stderr="HTTP Error 429: Too Many Requests"),
            ])
            sleeps = []
            with self.assertRaises(yag.RateLimitTrippedError):
                yag.run_ytdlp_guarded(["yt-dlp"], script="test", action="read", repo_root=root,
                                      runner=runner, sleep_fn=sleeps.append)
            self.assertEqual(sleeps, [5.0])
            self.assertEqual(runner.call_count, 2)
            self.assertTrue(yag.read_circuit_breaker(root)["tripped"])

    def test_persistent_dns_is_bounded_and_not_a_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runner = Mock(return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="getaddrinfo failed"))
            sleeps = []
            result = yag.run_ytdlp_guarded(["yt-dlp"], script="test", action="read", repo_root=root,
                                           runner=runner, sleep_fn=sleeps.append)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(runner.call_count, 3)
            self.assertIsNone(yag.read_circuit_breaker(root))


if __name__ == "__main__":
    unittest.main()
