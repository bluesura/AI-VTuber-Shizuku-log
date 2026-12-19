"""Dedicated public-account collection checks; all API traffic is mocked."""
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import collect_shizuku_research as collector


class ShizukuResearchCollectionTests(unittest.TestCase):
    def test_month_windows_include_through_day_and_start_at_created_month(self):
        windows = list(collector.month_windows(date(2024, 7, 1), date(2026, 12, 3)))
        self.assertEqual(windows[0], (date(2024, 7, 1), date(2024, 8, 1)))
        self.assertEqual(windows[-1], (date(2026, 12, 1), date(2026, 12, 3)))
        self.assertEqual(len(windows), 30)

    def test_completed_latest_month_is_refreshed_instead_of_using_stale_cache(self):
        start, end = date(2026, 12, 1), date(2026, 12, 3)
        query = collector.page_query(start, end)
        cached = {"query": query, "http": 200, "next_cursor": None,
                  "ids": {"1": "2026-12-01T10:00:00+00:00"}}
        payload = {"data": [{"id": "2", "createdAt": "2026-12-02T18:00:00Z",
                             "author": {"username": "ShizukuResearch"}}],
                   "meta": {"nextCursor": None}}
        with patch.object(collector.backfill, "read_journal", return_value=[cached]), \
                patch.object(collector.backfill, "request_json", return_value=(200, {}, payload)) as request, \
                patch.object(collector.backfill, "record"):
            pages = collector.search_month(Path("cache"), start, end, {}, refresh_completed=True)
        request.assert_called_once()
        self.assertEqual(pages[0]["ids"], {"2": "2026-12-02T18:00:00+00:00"})

    def test_parse_search_items_filters_reposts_authors_and_out_of_range(self):
        start, end = date(2026, 12, 1), date(2026, 12, 3)
        own = {"id": "1", "createdAt": "2026-12-02T18:00:00Z",
               "author": {"username": "ShizukuResearch"}, "inReplyToId": "99", "text": "not cached"}
        foreign = {**own, "id": "2", "author": {"username": "viewer"}}
        repost = {**own, "id": "3", "retweetedPost": {"id": "4"}}
        outside = {**own, "id": "5", "createdAt": "2026-12-03T00:00:00Z"}
        ids, hints, excluded = collector.parse_search_items([own, foreign, repost, outside], start, end)
        self.assertEqual(set(ids), {"1"})
        self.assertEqual(hints, {"1": {"parent": "99", "quote": ""}})
        self.assertEqual(excluded, {"other_author": 1, "retweet": 1, "outside_query_utc": 1})
        self.assertNotIn("text", json.dumps({"ids": ids, "hints": hints}))

    def test_profile_requires_matching_public_account_and_saves_only_allowlisted_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            response = (200, {"x-credits-charged": "3"}, {"data": {
                "username": "ShizukuResearch", "createdAt": "2024-07-14T01:02:03.000Z",
                "protected": False, "bio": "must not be saved",
            }})
            with patch.object(collector, "api_headers", return_value={}), \
                    patch.object(collector.backfill, "request_json", return_value=response):
                created = collector.load_profile(path)
            self.assertEqual(created, datetime(2024, 7, 14, 1, 2, 3, tzinfo=timezone.utc))
            saved = json.loads((path / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(set(saved), {"http", "at_jst", "credits", "remaining", "username", "createdAt", "protected"})
            self.assertNotIn("bio", saved)

    def test_profile_fails_closed_for_protected_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            response = (200, {}, {"data": {"username": "ShizukuResearch",
                                             "createdAt": "2024-07-14T00:00:00Z",
                                             "protected": True}})
            with patch.object(collector, "api_headers", return_value={}), \
                    patch.object(collector.backfill, "request_json", return_value=response):
                with self.assertRaisesRegex(collector.backfill.CollectionError, "公開状態"):
                    collector.load_profile(Path(tmp))

    def test_recent_reply_reconciliation_adds_only_missing_reply_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = {"data": [
                {"id": "10", "createdAt": "2026-12-02T18:00:00Z",
                 "author": {"username": "ShizukuResearch"}, "inReplyToId": "20"},
                {"id": "11", "createdAt": "2026-12-02T17:00:00Z",
                 "author": {"username": "ShizukuResearch"}},
            ], "meta": {"nextCursor": "next"}}
            with patch.object(collector.backfill, "request_json", return_value=(200, {}, payload)):
                result = collector.collect_recent_replies(
                    Path(tmp), date(2026, 12, 1), date(2026, 12, 3), {}, {"10"},
                )
            self.assertEqual(result["missing_from_search"], [])
            self.assertEqual(result["reply_ids"], {"10": "2026-12-02T18:00:00+00:00"})
            saved = (Path(tmp) / "replies.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("text", saved)
            self.assertNotIn("viewer", saved)

    def test_destination_uses_jst_calendar_year(self):
        created = datetime(2025, 12, 31, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(collector.annual_destination(created).name, "2026.txt")

    def test_monthly_counts_include_zero_result_months(self):
        rows = [["1", "2026-10-28T05:00:00.000Z"]]
        windows = [(date(2026, 10, 1), date(2026, 11, 1)),
                   (date(2026, 11, 1), date(2026, 12, 1)),
                   (date(2026, 12, 1), date(2026, 12, 3))]
        self.assertEqual(collector.monthly_counts(rows, windows),
                         {"2026-10": 1, "2026-11": 0, "2026-12": 0})

    def test_retweets_are_excluded_not_reported_as_unresolved(self):
        self.assertEqual(collector.unresolved_states({"1", "2", "3"},
                                                     {"1": "ready", "2": "retweet"}),
                         {"3": "not_collected"})

    def test_use_handle_switches_account_and_rejects_invalid_names(self):
        saved = (collector.HANDLE, collector.PROFILE_URL, collector.REPLIES_URL, collector.OUTPUT_DIR)
        try:
            collector.use_handle("ShizukuAILabs")
            self.assertEqual(collector.HANDLE, "ShizukuAILabs")
            self.assertTrue(collector.PROFILE_URL.endswith("/x/users/ShizukuAILabs"))
            self.assertTrue(str(collector.OUTPUT_DIR).endswith("ShizukuAILabs"))
            self.assertTrue(str(collector.default_workdir("ShizukuResearch")).endswith("shizuku_research_cache"))
            with self.assertRaises(collector.backfill.CollectionError):
                collector.use_handle("not a handle")
        finally:
            collector.HANDLE, collector.PROFILE_URL, collector.REPLIES_URL, collector.OUTPUT_DIR = saved


if __name__ == "__main__":
    unittest.main()