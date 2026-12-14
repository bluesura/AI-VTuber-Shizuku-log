import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check_draft import check_times, mobile_preview, read_duration


SCRIPTS = Path(__file__).parent


class TimelineTests(unittest.TestCase):
    def test_video_selection_precedes_format_preference(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "[配信ログ]"
            folder.mkdir()
            (folder / "AAAAAAAAAAA.ja.srt").write_text(
                "1\n00:00:15,000 --> 00:00:17,000\n対象の発言\n", encoding="utf-8")
            (folder / "AAAAAAAAAAA.live_chat_ocr.txt").write_text(
                "[00:15] @User_00000001: 対象の反応\n", encoding="utf-8")
            (folder / "BBBBBBBBBBB.ja.sbv.txt").write_text(
                "0:00:00.000,0:00:01.000\n別動画\n", encoding="utf-8")
            (folder / "BBBBBBBBBBB.live_chat.txt").write_text(
                "[00:15] @User_00000002: 別動画の反応\n", encoding="utf-8")
            command = [sys.executable, "-X", "utf8", str(SCRIPTS / "build_timeline.py"),
                       str(folder), "--out-dir", tmp]
            for args in ([], ["--video-id", "CCCCCCCCCCC"]):
                result = subprocess.run(command + args, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((Path(tmp) / "timeline.txt").exists())
            subprocess.run(command + ["--video-id", "AAAAAAAAAAA"], check=True, capture_output=True)
            text = (Path(tmp) / "timeline.txt").read_text(encoding="utf-8")
            self.assertIn("[00:15] SBV: 対象の発言", text)
            self.assertIn("対象の反応", text)
            self.assertNotIn("別動画", text)


class DraftTests(unittest.TestCase):
    def test_interval_boundaries_and_hour(self):
        text = "1. 00:00〜15:20\n2. 15:20〜1:00:00\n3. 1:00:00〜1:03:20"
        self.assertEqual(check_times(text, 3800, False), [])
        self.assertEqual(check_times("〔00:00〕〜〔01:10〕\n[01:10]〜[01:20]", 80, False), [])
        for invalid in ("01:00〜00:59", "00:10〜1:03:21", "1:03:20 開始", "03:60", "-01:23", "04：05"):
            with self.subTest(invalid=invalid):
                self.assertTrue(check_times("00:00 開始\n" + invalid, 3800, False))

    def test_grouped_order_only_resets_at_headings(self):
        text = "【雑談】\n20:00 話題\n【歌】\n├ [01:00] 1曲目\n└ 2曲目 «05:00»"
        self.assertEqual(check_times(text, None, True), [])
        self.assertIn("逆行", check_times(text, None, False)[0])
        self.assertIn("逆行", check_times(text + "\n04:59 曲間", None, True)[0])
        self.assertIn("重複", check_times(text + "\n【別枠】\n20:00 話題", None, True)[0])

    def test_duration_from_header_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = Path(tmp) / "sample.info.txt"
            info.write_text("再生時間  : [01:02:03]\n", encoding="utf-8")
            self.assertEqual(read_duration(info), 3723)
            info.write_text("再生時間  : [--:--]\n【説明】\n再生時間: 00:15", encoding="utf-8")
            self.assertIsNone(read_duration(info))

    def test_preview_and_comment_split_threshold(self):
        self.assertEqual(mobile_preview("00:01 あい\n\n次", 8), ["00:01 あ", "い", "", "次"])
        command = [sys.executable, "-X", "utf8", str(SCRIPTS / "check_draft.py"), "--duration", "02:00"]
        for size, code in ((8000, 0), (8001, 1)):
            draft = "00:01 " + "あ" * (size - 6)
            result = subprocess.run(command, input=draft, capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertIn(f"{size}文字", result.stdout)
