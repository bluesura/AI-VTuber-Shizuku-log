#!/usr/bin/env python3
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import refresh_youtube_comments as ryc  # noqa: E402


class RefreshYoutubeCommentsTest(unittest.TestCase):
    def _make_repo(self, root: Path) -> Path:
        for year, folder, vid in [
            ("2023", "2023-01-23_first", "Pybth-Hn9wQ"),
            ("2026", "2026-03-01_stream1", "AbCdEfGhI01"),
            ("2026", "2026-03-10_stream2", "AbCdEfGhI02"),
        ]:
            d = root / "logs/youtube" / year / folder
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{vid}.info.txt").write_text(f"動画ID: {vid}\n", encoding="utf-8")
        return root

    def test_discover_videos_filters_and_sorts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            all_vids = ryc.discover_videos(repo, newest_first=True)
            self.assertEqual(
                [v["video_id"] for v in all_vids],
                ["AbCdEfGhI02", "AbCdEfGhI01", "Pybth-Hn9wQ"],
            )
            only_2026 = ryc.discover_videos(repo, years=["2026"], newest_first=False)
            self.assertEqual(
                [v["video_id"] for v in only_2026],
                ["AbCdEfGhI01", "AbCdEfGhI02"],
            )

    def test_dry_run_skips_recently_refreshed_and_applies_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            state_path = repo / "outputs/youtube-comments-refresh/state.json"
            ryc.save_state(
                state_path,
                {
                    "videos": {
                        "AbCdEfGhI02": {
                            "last_refreshed_at": ryc.now_jst_iso(),
                            "last_status": "updated",
                        }
                    }
                },
            )
            summary = ryc.run_batch(repo, apply=False, min_age_hours=24.0, limit=1)
            self.assertEqual(summary["mode"], "dry_run")
            self.assertEqual(summary["total_discovered"], 3)
            self.assertEqual(summary["skipped_recent_count"], 1)
            self.assertEqual(summary["target_count"], 1)
            self.assertEqual(summary["targets"], ["AbCdEfGhI01"])

    def test_apply_uses_batch_sleep_and_updates_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            sleeps: list[float] = []

            def fake_refresh(_repo: Path, vid: str) -> dict:
                return {
                    "video_id": vid,
                    "file_changed": vid == "AbCdEfGhI02",
                    "comments_count": 10,
                    "reported_comments_count": 10,
                    "sha256": "abc",
                }

            summary = ryc.run_batch(
                repo,
                apply=True,
                min_sleep=5.0,
                max_sleep=5.0,
                batch_size=2,
                batch_sleep=60.0,
                sleep_fn=sleeps.append,
                refresh_fn=fake_refresh,
            )
            self.assertEqual(summary["updated_count"], 1)
            self.assertEqual(summary["unchanged_count"], 2)
            self.assertEqual(summary["error_count"], 0)
            self.assertEqual(sleeps, [5.0, 60.0])

            state = json.loads(
                (repo / ryc.DEFAULT_STATE_PATH).read_text(encoding="utf-8")
            )
            self.assertEqual(state["videos"]["AbCdEfGhI02"]["last_status"], "updated")
            self.assertEqual(state["videos"]["Pybth-Hn9wQ"]["last_status"], "unchanged")

    def test_stops_immediately_on_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            called: list[str] = []

            def fake_refresh(_repo: Path, vid: str) -> dict:
                called.append(vid)
                raise RuntimeError("HTTP Error 429: Too Many Requests")

            summary = ryc.run_batch(
                repo,
                apply=True,
                sleep_fn=lambda _s: None,
                refresh_fn=fake_refresh,
            )
            self.assertEqual(called, ["AbCdEfGhI02"])
            self.assertTrue(summary["stopped_early"])
            self.assertEqual(summary["stop_reason"], "rate_limit_detected")
            self.assertEqual(summary["error_count"], 1)

    def test_one_exhausted_dns_failure_does_not_stop_next_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            called = []

            def fake_refresh(_repo: Path, vid: str) -> dict:
                called.append(vid)
                if len(called) == 1:
                    raise RuntimeError("[Errno 11001] getaddrinfo failed")
                return {"video_id": vid, "file_changed": False, "comments_count": 1}

            summary = ryc.run_batch(repo, apply=True, sleep_fn=lambda _: None,
                                    refresh_fn=fake_refresh)
            self.assertEqual(len(called), 3)
            self.assertFalse(summary["stopped_early"])
            self.assertEqual(summary["results"][0]["status"], "dns_error")
            self.assertEqual(summary["unchanged_count"], 2)

    def test_is_recently_refreshed_respects_elapsed_hours(self) -> None:
        now = dt.datetime(2026, 11, 30, 12, 0, tzinfo=ryc.JST)
        state = {
            "videos": {
                "v1": {
                    "last_refreshed_at": "2026-11-30T02:00:00+09:00",
                    "last_status": "unchanged",
                },
                "v2": {
                    "last_refreshed_at": "2026-11-28T02:00:00+09:00",
                    "last_status": "updated",
                },
            }
        }
        self.assertTrue(ryc.is_recently_refreshed(state, "v1", min_age_hours=24.0, now=now))
        self.assertFalse(ryc.is_recently_refreshed(state, "v2", min_age_hours=24.0, now=now))


if __name__ == "__main__":
    unittest.main()
