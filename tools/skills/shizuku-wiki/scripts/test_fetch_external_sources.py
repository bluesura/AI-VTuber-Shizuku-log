#!/usr/bin/env python3
"""fetch_external_sources.py の単体テスト。"""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_external_sources as fes  # noqa: E402


class FetchExternalSourcesTests(unittest.TestCase):
    def test_fetch_wikidata_and_render_summary(self) -> None:
        sample_resp = {
            "entities": {
                "Q117713196": {
                    "id": "Q117713196",
                    "lastrevid": 2255000000,
                    "modified": "2026-04-01T12:00:00Z",
                    "labels": {
                        "ja": {"language": "ja", "value": "しずく"},
                        "en": {"language": "en", "value": "Shizuku"},
                    },
                    "descriptions": {
                        "ja": {"language": "ja", "value": "日本のAI VTuber"},
                    },
                    "aliases": {
                        "ja": [{"language": "ja", "value": "AI VTuber しずく"}],
                    },
                    "claims": {
                        "P8687": [
                            {
                                "rank": "normal",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {
                                        "type": "quantity",
                                        "value": {"amount": "+4340", "unit": "1"},
                                    },
                                },
                                "qualifiers": {
                                    "P585": [
                                        {
                                            "datavalue": {
                                                "type": "time",
                                                "value": {"time": "+2023-04-01T00:00:00Z"},
                                            }
                                        }
                                    ]
                                },
                                "references": [{"snaks": {}}],
                            }
                        ]
                    },
                    "sitelinks": {
                        "jawiki": {"site": "jawiki", "title": "しずく (AIVtuber)"}
                    },
                }
            }
        }

        entities = fes.fetch_wikidata_entities(
            ["Q117713196"],
            http_get_json=lambda _url: sample_resp,
        )
        self.assertIn("Q117713196", entities)
        summary = fes.render_wikidata_summary("Q117713196", entities["Q117713196"])
        self.assertIn("| `ja` | しずく | 日本のAI VTuber | AI VTuber しずく |", summary)
        self.assertIn("| `en` | Shizuku | （未設定） | — |", summary)
        self.assertIn("| `P8687` | 4340 | normal | P585=+2023-04-01T00:00:00Z (refs: 1) |", summary)
        self.assertIn("- `jawiki`: しずく (AIVtuber)", summary)

    def test_fetch_wikipedia_pages_and_save_outputs(self) -> None:
        wp_resp = {
            "query": {
                "pages": [
                    {
                        "pageid": 12345,
                        "title": "しずく (AIVtuber)",
                        "revisions": [
                            {
                                "revid": 999999,
                                "timestamp": "2026-04-04T01:00:00Z",
                                "slots": {"main": {"content": "'''しずく'''はAIVTuber。"}},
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
        pages = fes.fetch_wikipedia_pages(
            ["しずく (AIVtuber)", "未作成ページ"],
            http_get_json=lambda _url: wp_resp,
        )
        self.assertEqual(len(pages), 2)
        self.assertFalse(pages[0]["missing"])
        self.assertTrue(pages[1]["missing"])

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            stale = out_dir / "wikipedia_ja_未作成ページ.wikitext"
            stale.write_text("old", encoding="utf-8")

            snap = fes.save_external_outputs(
                out_dir,
                wikidata_entities={"Q117713196": {"id": "Q117713196", "labels": {}, "claims": {}}},
                wikipedia_pages=pages,
                fetched_at=dt.datetime(2026, 12, 16, 18, 0, tzinfo=fes.JST),
            )
            self.assertFalse(stale.exists())
            self.assertTrue((out_dir / "wikidata_Q117713196.json").exists())
            self.assertTrue((out_dir / "wikidata_Q117713196.md").exists())
            self.assertTrue((out_dir / "wikipedia_ja_しずく_(AIVtuber).wikitext").exists())
            self.assertTrue((out_dir / "index.md").exists())
            self.assertEqual(len(snap["wikipedia_ja"]), 2)

    def test_retry_on_429(self) -> None:
        calls = 0
        sleeps: list[float] = []

        def flaky(_url: str) -> dict[str, object]:
            nonlocal calls
            calls += 1
            if calls == 1:
                hdrs = Message()
                hdrs["Retry-After"] = "3"
                raise urllib.error.HTTPError(
                    url="https://example.com",
                    code=429,
                    msg="Too Many Requests",
                    hdrs=hdrs,
                    fp=io.BytesIO(b""),
                )
            return {"ok": True}

        res = fes.request_json_with_retry(
            "https://example.com",
            http_get_json=flaky,
            sleep_fn=sleeps.append,
            max_retries=2,
        )
        self.assertEqual(res, {"ok": True})
        self.assertEqual(sleeps, [3.0])


if __name__ == "__main__":
    unittest.main()
