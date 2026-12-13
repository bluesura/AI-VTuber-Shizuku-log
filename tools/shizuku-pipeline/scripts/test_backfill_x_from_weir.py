"""Weirからの再開と、匿名化済み行の統合を外部通信なしで検証する。"""
import io
import json
import socket
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import backfill_x_from_weir as backfill
from s1_normalize import read_x_posts


class BackfillTests(unittest.TestCase):
    def test_dns_retry_does_not_consume_http_retry_budget(self):
        failure = URLError(socket.gaierror(11001, "getaddrinfo failed"))
        response = io.BytesIO(b'{"code": 200}')
        response.code = 200
        response.headers = {}
        opener = Mock()
        opener.open.side_effect = [failure, response]
        with patch.object(backfill, "OPENER", opener), patch.object(backfill.time, "sleep") as sleep:
            self.assertEqual(backfill.request_json("https://example.com")[0], 200)
            self.assertEqual(opener.open.call_count, 2)
            sleep.assert_called_once_with(5)

    def test_dns_failure_is_bounded_and_other_connection_errors_not_retried(self):
        opener = Mock()
        opener.open.side_effect = URLError(socket.gaierror(11001, "getaddrinfo failed"))
        with patch.object(backfill, "OPENER", opener), patch.object(backfill.time, "sleep") as sleep:
            with self.assertRaises(backfill.CollectionError):
                backfill.request_json("https://example.com")
            self.assertEqual(opener.open.call_count, 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 15])
        opener.reset_mock()
        opener.open.side_effect = URLError("permission denied")
        with patch.object(backfill, "OPENER", opener), patch.object(backfill.time, "sleep") as sleep:
            with self.assertRaises(backfill.CollectionError):
                backfill.request_json("https://example.com")
            opener.open.assert_called_once()
            sleep.assert_not_called()

    def test_stage_windows_cover_each_utc_day_once(self):
        root = Path("cache")
        baseline = {"2023-03": 1513, "2026-02": 1148}
        covered = set()
        high_months = {"2023-03", "2026-02"}
        for stage in backfill.STAGE_RANGES:
            for start, end, path in backfill.audit_jobs(root, stage, baseline):
                self.assertEqual(path.parent, root / f"stage{stage}")
                if path.stem in high_months:
                    self.assertLessEqual((end - start).days, 7)
                while start < end:
                    self.assertNotIn(start, covered)
                    covered.add(start)
                    start += backfill.DAY
        self.assertEqual(min(covered), backfill.AUDIT_START - backfill.DAY)
        self.assertEqual(max(covered), backfill.AUDIT_END - backfill.DAY)
        self.assertEqual(len(covered), (backfill.AUDIT_END - backfill.AUDIT_START).days + 1)
        spill = backfill.parse_utc("2023-11-30T15:00:00.000Z")
        self.assertFalse(backfill.scope(spill, 1))
        self.assertTrue(backfill.scope(spill, 2))

    def test_daily_recheck_keeps_completed_week_reusable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage3"
            backfill.write_atomic(stage / "recheck-days.json", b'["2026-02-10"]\n')
            jobs = [(first, last) for first, last, path in backfill.audit_jobs(root, 3, {"2026-02": 300})
                    if path.stem == "2026-02"]
            self.assertEqual(jobs[-3:], [(date(2026, 2, 8), date(2026, 2, 15)),
                                        (date(2026, 2, 10), date(2026, 2, 11)),
                                        (date(2026, 2, 1), date(2026, 2, 8))])

    def test_stage_merges_fxtwitter_row_after_weir_402(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(step="audit", stage=2, workdir=root / "run")
            log_dir = root / "x" / backfill.HANDLE
            log_dir.mkdir(parents=True)
            (log_dir / "2025.txt").write_bytes("なし".encode())
            recorded = "2024-12-31T15:00:00.000Z"
            row = ["101", recorded, backfill.HANDLE, "CONTEXT_TWEET", "☔"] + [""] * 13 + ["weir+fx", ""]
            backfill.record(args.workdir / "stage2" / "2024-12.jsonl", {
                "query": backfill.query_for(date(2024, 12, 1), date(2025, 1, 1)),
                "http": 200, "next_cursor": None, "ids": {"101": recorded}, "credits": 2,
                "at_jst": "2026-12-02T00:00:00+09:00",
            })

            def finish_fx(stage_args, known, discovered):
                self.assertEqual(known, set())
                self.assertEqual(set(discovered), {"101"})
                backfill.record(stage_args.workdir / "fx.jsonl", {"state": "ready", "id": "101", "row": row})

            with patch.object(backfill, "RAW_X_DIR", log_dir.parent):
                with patch.object(backfill, "search", side_effect=backfill.CreditsExhausted("HTTP 402")):
                    with patch.object(backfill, "collect", side_effect=finish_fx):
                        self.assertEqual(backfill.audit(args, set(), {}), 2)
            records = [post for _, post in read_x_posts(log_dir / "2025.txt")]
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["date_jst"], "2025-01-01")
            self.assertIn("2\t2025-01\t未完了", (args.workdir / "summary.tsv").read_text(encoding="utf-8"))

    def test_retry_after_and_402_stop(self):
        denied = HTTPError(backfill.WEIR_SEARCH, 429, "", {"Retry-After": "7"}, io.BytesIO())
        no_credits = HTTPError(backfill.WEIR_SEARCH, 402, "", {}, io.BytesIO(b'{"error":{}}'))
        with patch.object(backfill.OPENER, "open", side_effect=[denied, no_credits]) as send:
            with patch.object(backfill.time, "sleep") as sleep:
                status, _, body = backfill.request_json(backfill.WEIR_SEARCH, b"{}")
        self.assertEqual((status, body), (402, {"error": {}}))
        sleep.assert_called_once_with(7)
        self.assertEqual(send.call_count, 2)

    def test_resume_from_empty_page_and_exclude_reposts(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(workdir=Path(tmp), since=date(2024, 1, 1), until=date(2024, 2, 1),
                                   priority_only=False)
            first = (200, {"x-credits-charged": "1"}, {"data": [], "meta": {"nextCursor": "second"}})
            stop = (402, {"x-credits-charged": "0"}, {"error": {"code": "quota_exceeded"}})
            post = {"id": "101", "createdAt": "2024-01-20T00:00:00.000Z", "author": {"username": backfill.HANDLE}}
            repost = {**post, "id": "102", "retweetedPost": {"id": "42"}}
            last = (200, {"x-credits-charged": "3"}, {"data": [post, repost], "meta": {"nextCursor": None}})
            with patch.dict(backfill.os.environ, {"WEIR_API_KEY": "test"}):
                with patch.object(backfill.time, "sleep"):
                    with patch.object(backfill, "request_json", side_effect=[first, stop]):
                        with self.assertRaisesRegex(backfill.CollectionError, "HTTP 402"):
                            backfill.search(args, set())
                    with patch.object(backfill, "request_json", return_value=last) as send:
                        backfill.search(args, set())
                    self.assertEqual(json.loads(send.call_args.args[1])["cursor"], "second")
                    with patch.object(backfill, "request_json") as send:
                        backfill.search(args, set())
                        send.assert_not_called()
            pages = backfill.read_journal(args.workdir / "weir.jsonl")
            self.assertEqual(set(backfill.discoveries(pages)), {"101"})

    def test_staged_search_reuses_old_cursor_and_avoids_new_boundary_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(workdir=Path(tmp))
            path = args.workdir / "2024-01.jsonl"
            start, middle, end = date(2024, 1, 1), date(2024, 1, 8), date(2024, 1, 15)
            legacy_query = backfill.query_for(start, middle)
            backfill.record(path, {"http": 200, "query": legacy_query, "next_cursor": "second"})
            jobs = [(start, middle, path), (middle, end, path)]
            empty_page = (200, {"x-credits-charged": "1"}, {"data": [], "meta": {"nextCursor": None}})
            with patch.dict(backfill.os.environ, {"WEIR_API_KEY": "test"}):
                with patch.object(backfill, "request_json", return_value=empty_page) as send:
                    backfill.search(args, set(), jobs)
                    calls = [json.loads(call.args[1]) for call in send.call_args_list]
                with patch.object(backfill, "request_json") as send:
                    backfill.search(args, set(), jobs)
                    send.assert_not_called()
            self.assertEqual(calls[0]["query"], legacy_query)
            self.assertEqual(calls[0]["cursor"], "second")
            self.assertIn("since:2024-01-08 until:2024-01-14", calls[1]["query"])
            self.assertNotIn("cursor", calls[1])

    def test_latest_refresh_uses_original_search_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(workdir=Path(tmp))
            start, end = date(2026, 12, 1), date(2026, 12, 3)
            path = args.workdir / "stage3" / "2026-12.jsonl"
            original = {"http": 200, "query": backfill.window_query(start, end, True),
                        "utc_end": end.isoformat(), "next_cursor": None,
                        "at_jst": "2026-12-02T01:40:41+09:00"}
            backfill.record(path, original)
            backfill.audit_summary(args.workdir, {}, {}, show_months=False)
            pending = (args.workdir / "pending.tsv").read_text(encoding="utf-8")
            self.assertIn("3\t2026-12-01T16:40:41+00:00\t2026-12-02T15:00:00+00:00\t0", pending)
            author = {"username": backfill.HANDLE}
            posts = [{"id": "101", "createdAt": "2026-12-01T16:30:00Z", "author": author},
                     {"id": "102", "createdAt": "2026-12-02T10:31:00Z", "author": author}]
            response = 200, {"x-credits-charged": "3"}, {"data": posts, "meta": {"nextCursor": None}}
            with patch.dict(backfill.os.environ, {"WEIR_API_KEY": "test"}):
                with patch.object(backfill, "request_json", return_value=response) as send:
                    backfill.refresh_latest(args, {"101"})
            body = json.loads(send.call_args.args[1])
            self.assertEqual(body["since"], "2026-12-01T16:40:41+00:00")
            self.assertEqual(body["until"], "2026-12-02T15:00:00+00:00")
            pages = backfill.read_journal(path)
            self.assertEqual(backfill.window_pages(pages, start, end), [original])
            self.assertEqual(set(backfill.discoveries(pages)), {"102"})

    def test_fx_checks_both_status_codes(self):
        calls = []
        with patch.object(backfill, "request_json", return_value=(200, {}, {"code": 404})):
            self.assertIsNone(backfill.fx_request("status", "103", calls))
        with patch.object(backfill, "request_json", return_value=(503, {}, {"code": 200})):
            with self.assertRaisesRegex(backfill.CollectionError, "HTTP 503, JSON code 200"):
                backfill.fx_request("thread", "103", calls)
        self.assertEqual([(call["http"], call["code"]) for call in calls], [(200, 404), (503, 200)])

    def test_fx_fallback_anonymization_and_merge_round_trip(self):
        stamp = backfill.parse_utc("2026-05-31T15:01:00.000Z")
        text = '"配信☔ https://t.co/a'
        tweet = {
            "id": "103", "type": "status", "author": {"screen_name": backfill.HANDLE},
            "created_timestamp": int(stamp.timestamp()), "text": text,
            "raw_text": {"text": text, "facets": [
                {"type": "url", "indices": [text.index("https"), len(text)], "replacement": "https://example.com/a"}
            ]},
            "quote": {"id": "107", "author": {"screen_name": "QuoteViewer"}, "text": "引用先の本文"},
            "likes": 0, "replies": 2, "reposts": 0, "views": None,
        }
        parent = {"type": "status", "id": "104", "author": {"screen_name": "ParentViewer"}, "text": "返信先の本文"}
        focal = {**tweet, "replying_to": {"status": "104"}}
        calls = [{"at_jst": "2026-12-02T00:00:00+09:00"}]
        with patch.object(backfill, "fx_request", side_effect=[None, {"status": focal, "thread": [parent]}]) as request:
            row = backfill.build_row("103", stamp, {"parent": "104"}, tweet, {backfill.HANDLE.lower()}, calls)
        self.assertEqual([call.args[0] for call in request.call_args_list], ["thread", "conversation"])
        self.assertEqual(row[4:7], ['"配信☔ https://example.com/a', "https://example.com/a", "107"])
        self.assertRegex(row[7], "^User_[a-f0-9]{8}$")
        self.assertEqual(row[8:10], ["", "104"])
        self.assertRegex(row[10], "^User_[a-f0-9]{8}$")
        self.assertEqual(row[12:16], ["0", "0", "2", ""])
        self.assertEqual(row[18:], ["weir+fx", ""])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / backfill.HANDLE / "202606-12.txt"
            log.parent.mkdir()
            old = ["105", "2026-06-02T00:00:00.000Z", backfill.HANDLE, "POST"] + [""] * 16
            old_line = "\t".join(old) + "\n"
            log.write_bytes(("\t".join(backfill.NEW_HEADER) + "\n" + old_line).encode("utf-8"))
            args = SimpleNamespace(workdir=root / "run")
            backfill.record(args.workdir / "fx.jsonl", {"id": "103", "state": "ready", "row": row})
            with patch.object(backfill, "RAW_X_DIR", root):
                backfill.merge(args, {"105"})
                merged = log.read_bytes()
                known, _ = backfill.inventory()
                self.assertEqual(known, {"103", "105"})
                backfill.merge(args, known)
            self.assertEqual(log.read_bytes(), merged)
            self.assertIn(old_line.encode("utf-8"), merged)
            self.assertNotIn(b"\r", merged)
            records = [post for _, post in read_x_posts(log)]
            self.assertEqual([r["post_id"] for r in records], ["105", "103"])
            self.assertEqual(records[1]["text"], row[4])
            self.assertEqual(records[1]["date_jst"], "2026-06-01")


if __name__ == "__main__":
    unittest.main()
