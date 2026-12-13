#!/usr/bin/env python3
from __future__ import annotations

import gzip
import json
import socket
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import MagicMock, patch

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import fetch_wiki_pages as fwp  # noqa: E402


class FetchWikiPagesTest(unittest.TestCase):
    def test_dns_retry_recovers_without_changing_http_policy(self) -> None:
        failure = fwp.urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"query": {}}'
        response.headers = {}
        with patch.object(fwp.urllib.request, "urlopen", side_effect=[failure, response]) as opener, \
                patch.object(fwp.time, "sleep") as sleep:
            self.assertEqual(fwp._default_get_json("https://example.com/api"), {"query": {}})
            self.assertEqual(opener.call_count, 2)
            sleep.assert_called_once_with(5)

    def test_persistent_dns_is_bounded_and_http_403_is_not_retried(self) -> None:
        dns = fwp.urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        http = fwp.urllib.error.HTTPError("https://example.com/api", 403, "Forbidden", {}, None)
        with patch.object(fwp.urllib.request, "urlopen", side_effect=dns) as opener, \
                patch.object(fwp.time, "sleep") as sleep:
            with self.assertRaises(fwp.FetchError):
                fwp._default_get_json("https://example.com/api")
            self.assertEqual(opener.call_count, 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 15])
        with patch.object(fwp.urllib.request, "urlopen", side_effect=http) as opener, \
                patch.object(fwp.time, "sleep") as sleep:
            with self.assertRaises(fwp.FetchError):
                fwp._default_get_json("https://example.com/api")
            opener.assert_called_once()
            sleep.assert_not_called()

    def test_sanitize_filename_replaces_invalid_chars(self) -> None:
        self.assertEqual(
            fwp.sanitize_filename('A/B:C*?"<>| '),
            "A_B_C______",
        )
        self.assertEqual(fwp.sanitize_filename("しずく"), "しずく")
        self.assertEqual(fwp.sanitize_filename("..."), "untitled")

    def test_chunked_splits_evenly(self) -> None:
        self.assertEqual(
            fwp.chunked(["a", "b", "c", "d", "e"], 2),
            [["a", "b"], ["c", "d"], ["e"]],
        )

    def test_resolve_preset_titles_includes_ja_and_en(self) -> None:
        self.assertEqual(len(fwp.resolve_preset_titles("ja")), 13)
        self.assertEqual(len(fwp.resolve_preset_titles("en")), 11)
        self.assertEqual(len(fwp.resolve_preset_titles("all")), 24)
        self.assertIn("Shizuku_Lab_(EN)", fwp.resolve_preset_titles("en"))
        self.assertIn("Videos_and_Streams", fwp.resolve_preset_titles("en"))

    def test_list_all_page_titles_follows_continue(self) -> None:
        calls: list[str] = []

        def fake_get(url: str) -> dict:
            calls.append(url)
            if "apcontinue=" not in url:
                return {
                    "continue": {"apcontinue": "Page_3"},
                    "query": {"allpages": [{"title": "Page 1"}, {"title": "Page 2"}]},
                }
            return {
                "query": {"allpages": [{"title": "Page 3"}]},
            }

        titles = fwp.list_all_page_titles(get_json=fake_get)
        self.assertEqual(titles, ["Page 1", "Page 2", "Page 3"])
        self.assertEqual(len(calls), 2)

    def test_fetch_pages_by_titles_batches_and_saves_outputs(self) -> None:
        def fake_get(url: str) -> dict:
            if "%E3%81%97%E3%81%9A%E3%81%8F" in url:
                return {
                    "query": {
                        "pages": [
                            {
                                "pageid": 10,
                                "title": "しずく",
                                "revisions": [
                                    {
                                        "revid": 500,
                                        "timestamp": "2026-11-01T12:00:00Z",
                                        "slots": {
                                            "main": {"content": "= しずく =\n本文"}
                                        },
                                    }
                                ],
                            },
                            {
                                "title": "未作成ページ",
                                "missing": True,
                            },
                        ]
                    }
                }
            return {
                "query": {
                    "pages": [
                        {
                            "pageid": 20,
                            "title": "Shizuku Lab (EN)",
                            "revisions": [
                                {
                                    "revid": 501,
                                    "timestamp": "2026-11-02T00:00:00Z",
                                    "slots": {"main": {"content": "Lab EN content"}},
                                }
                            ],
                        }
                    ]
                }
            }

        snapshot = fwp.fetch_pages_by_titles(
            ["しずく", "未作成ページ", "Shizuku_Lab_(EN)"],
            batch_size=2,
            get_json=fake_get,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "pages"
            summary = fwp.save_outputs(snapshot, out_dir)
            self.assertEqual(summary["page_count"], 3)
            self.assertEqual(summary["saved_wikitext_count"], 2)
            self.assertEqual(summary["missing_titles"], ["未作成ページ"])
            self.assertEqual(
                (out_dir / "しずく.wikitext").read_text(encoding="utf-8"),
                "= しずく =\n本文",
            )
            self.assertEqual(
                (out_dir / "Shizuku Lab (EN).wikitext").read_text(encoding="utf-8"),
                "Lab EN content",
            )
            loaded = json.loads((out_dir / "snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual(len(loaded["query"]["pages"]), 3)
            index_text = (out_dir / "index.md").read_text(encoding="utf-8")
            self.assertIn("revid", index_text)
            self.assertIn("500", index_text)
            self.assertIn("未作成 (missing)", index_text)


    def test_decode_response_bytes_handles_gzip_and_plain(self) -> None:
        raw = b'{"ok": true}'
        compressed = gzip.compress(raw)
        self.assertEqual(fwp._decode_response_bytes(compressed, "gzip"), raw)
        self.assertEqual(fwp._decode_response_bytes(raw, None), raw)

    def test_fetch_pages_by_titles_includes_rvlimit_and_maxlag(self) -> None:
        seen_urls: list[str] = []

        def fake_get(url: str) -> dict:
            seen_urls.append(url)
            return {"query": {"pages": []}}

        fwp.fetch_pages_by_titles(["しずく"], maxlag=5, get_json=fake_get)
        self.assertEqual(len(seen_urls), 1)
        self.assertIn("rvlimit=1", seen_urls[0])
        self.assertIn("maxlag=5", seen_urls[0])
        self.assertEqual(fwp.DEFAULT_BATCH_SIZE, 50)

    def test_multi_title_batch_omits_single_page_only_rvlimit(self) -> None:
        seen: list[dict[str, list[str]]] = []

        def fake_get(url: str) -> dict:
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            seen.append(params)
            titles = params["titles"][0].split("|")
            if len(titles) > 1:
                self.assertNotIn("rvlimit", params)
            else:
                self.assertEqual(params["rvlimit"], ["1"])
            return {"query": {"pages": [
                {"title": title, "revisions": [{"revid": i + 1,
                    "slots": {"main": {"content": title}}}]}
                for i, title in enumerate(titles)
            ]}}

        snapshot = fwp.fetch_pages_by_titles(
            ["しずく", "Shizuku", "年表"], batch_size=2, get_json=fake_get,
        )
        self.assertEqual(len(seen), 2)
        self.assertEqual([p["title"] for p in snapshot["query"]["pages"]],
                         ["しずく", "Shizuku", "年表"])

    def test_save_outputs_removes_stale_wikitext_for_missing_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir)
            stale = out_dir / "消えたページ.wikitext"
            stale.write_text("old content", encoding="utf-8")
            snapshot = {
                "fetched_at_jst": "2026-12-03T12:00:00+09:00",
                "api_url": fwp.API_URL,
                "query": {
                    "pages": [
                        {
                            "title": "しずく",
                            "revisions": [
                                {"revid": 10, "timestamp": "2026-12-01T00:00:00Z", "slots": {"main": {"content": "ok"}}}
                            ],
                        },
                        {"title": "消えたページ", "missing": True},
                    ]
                },
            }
            summary = fwp.save_outputs(snapshot, out_dir)
            self.assertFalse(stale.exists())
            self.assertTrue((out_dir / "しずく.wikitext").exists())
            self.assertEqual(summary["removed_stale_files"], ["消えたページ.wikitext"])


if __name__ == "__main__":
    unittest.main()
