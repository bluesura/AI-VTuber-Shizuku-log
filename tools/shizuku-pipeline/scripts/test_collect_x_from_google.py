"""Google検索の候補取込・FxTwitter確定・TSV追加を通信なしで検証する。"""
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import backfill_x_from_weir as backfill
import collect_x_from_google as google


class GoogleCollectionTests(unittest.TestCase):
    HANDLE = "cumulo_autumn"

    def test_query_variants(self):
        _, url = google.google_query(self.HANDLE, "week")
        self.assertEqual(parse_qs(urlsplit(url).query), {
            "q": ["site:https://x.com/cumulo_autumn"], "tbs": ["qdr:w"],
        })
        _, url = google.google_query(self.HANDLE, "month")
        self.assertEqual(parse_qs(urlsplit(url).query)["tbs"], ["qdr:m"])
        query, _ = google.google_query(self.HANDLE, "range", date(2023, 4, 1), date(2023, 5, 1), True, "status")
        self.assertEqual(query, "site:https://twitter.com/cumulo_autumn/status/ after:2023-04-01 before:2023-05-01")
        _, url = google.google_query(self.HANDLE, "month", variant="unfiltered")
        self.assertEqual(parse_qs(urlsplit(url).query), {"q": ["site:https://x.com/cumulo_autumn"]})
        _, url = google.google_query(self.HANDLE, "month", variant="keyword")
        self.assertEqual(parse_qs(urlsplit(url).query), {"q": ['site:x.com "cumulo_autumn"']})

    def test_parse_ids_deduplicates_and_validates_hosts_and_author(self):
        self.assertEqual(google.parse_ids("101\nhttps://x.com/Cumulo_Autumn/status/101?s=20\n"
                                          "https://twitter.com/cumulo_autumn/status/102/photo/1\n", self.HANDLE),
                         {"101", "102"})
        for invalid in ("https://x.com.evil.example/cumulo_autumn/status/101", "Google snippet: 101",
                        "https://x.com/viewer/status/101", "https://x.com@evil.example/cumulo_autumn/status/101",
                        "https://x.com/cumulo_autumn", "https://x.com:9999/cumulo_autumn/status/101"):
            with self.subTest(invalid=invalid), self.assertRaises(backfill.CollectionError):
                google.parse_ids(invalid, self.HANDLE)

    def test_collection_verifies_date_author_and_merges_only_new_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "logs"
            inputs = root / "google.txt"
            inputs.write_text("101\n102\n103\n104\n105\n", encoding="utf-8")
            weir = root / "weir.txt"
            weir.write_text("101\n999\n", encoding="utf-8")
            now = datetime(2026, 12, 10, 16, tzinfo=timezone.utc)
            def fx_request(endpoint, pid, calls):
                calls.append({"endpoint": endpoint, "http": 200, "code": 200, "at_jst": "2026-12-12T18:00:00+09:00"})
                if pid == "103":
                    return None
                tweet = {"id": pid, "type": "status", "provider": "twitter",
                         "author": {"screen_name": "viewer" if pid == "102" else self.HANDLE},
                         "created_timestamp": int(now.timestamp()), "text": "☔ @viewer",
                         "likes": 0, "reposts": 0, "replies": 0}
                if pid == "104":
                    tweet["reposted_by"] = "other"
                if pid == "105":
                    tweet["author"]["protected"] = True
                return {"status": tweet}

            args = ["collect", "--handle", self.HANDLE, "--input", str(inputs), "--weir-ids", str(weir),
                    "--workdir", str(root / "cache")]
            with patch.object(backfill, "RAW_X_DIR", raw), patch.object(backfill, "fx_request", side_effect=fx_request) as request, \
                    patch.object(backfill.time, "sleep"):
                self.assertEqual(google.main(args), 2)
                self.assertFalse(raw.exists())
                self.assertEqual(request.call_count, 5)
                self.assertEqual(google.main(args + ["--apply"]), 2)
                self.assertEqual(request.call_count, 5)  # 検証済みキャッシュを再利用
                known, _ = backfill.inventory(self.HANDLE)
                self.assertEqual(known, {"101"})
                saved = (raw / self.HANDLE / "2026.txt").read_bytes()
                row = saved.decode().splitlines()[1].split("\t")
                self.assertEqual(len(row), 20)
                self.assertEqual(row[1:3], ["2026-12-10T16:00:00.000Z", self.HANDLE])
                self.assertEqual(row[18], "google+fx")
                self.assertIn("User_", row[4])
                self.assertNotIn("@viewer", row[4])
                self.assertNotIn(b"\r", saved)
                self.assertEqual(google.main(args + ["--apply"]), 2)
                self.assertEqual((raw / self.HANDLE / "2026.txt").read_bytes(), saved)
            checks = backfill.read_journal(root / "cache" / self.HANDLE / "google_checks.jsonl")
            self.assertEqual(checks[0]["initial"]["google_only"], 4)
            self.assertEqual(checks[0]["initial"]["overlap"], 1)
            results = backfill.read_journal(root / "cache" / self.HANDLE / "google_results.jsonl")
            self.assertEqual(results[1]["added"], 1)
            self.assertEqual(results[1]["fx_states"], {"identity_mismatch": 1, "protected": 1,
                                                       "ready": 1, "retweet": 1, "unavailable": 1})

    def test_blocked_and_inconclusive_zero_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "empty.txt"
            path.write_text("", encoding="utf-8")
            args = ["collect", "--handle", self.HANDLE, "--workdir", str(root / "cache")]
            with patch.object(backfill, "RAW_X_DIR", root / "logs"), patch.object(backfill, "fx_request") as fx:
                self.assertEqual(google.main(args + ["--search-state", "blocked"]), 2)
                self.assertEqual(google.main(args + ["--input", str(path)]), 2)
                self.assertEqual(google.main(args + ["--input", str(path), "--variant", "unfiltered", "--period", "month"]), 2)
                self.assertEqual(google.main(args + ["--input", str(path), "--variant", "keyword", "--period", "month"]), 2)
                fx.assert_not_called()
            checks = backfill.read_journal(root / "cache" / self.HANDLE / "google_checks.jsonl")
            self.assertEqual(checks[0]["search_state"], "blocked")
            self.assertNotIn("ids", checks[0])
            self.assertEqual(checks[1]["ids"], [])
            self.assertEqual(checks[1]["search_state"], "inconclusive")
            self.assertEqual(checks[1]["query_variant"], "profile")
            self.assertEqual(checks[2]["period"], "unfiltered")
            self.assertEqual(checks[2]["requested_period"], "month")
            self.assertEqual(checks[3]["period"], "unfiltered")
            self.assertEqual(checks[3]["query_variant"], "keyword")


if __name__ == "__main__":
    unittest.main()
