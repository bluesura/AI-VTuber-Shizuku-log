import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import ocr_youtube_overlay as MODULE
from ocr_youtube_overlay import new_scroll_lines, timeline_events


def observation(pts, *texts, region=0, mode="replace"):
    return {"pts_ms": pts, "region": region, "mode": mode, "frame": f"frames/{pts}.png",
            "lines": [{"text": text, "box": [5, 20 * n, 100, 20 * n + 15], "score": 0.95}
                      for n, text in enumerate(texts)]}


class OverlayTimelineTests(unittest.TestCase):
    def test_scroll_preserves_disagreement_for_same_display(self):
        first = {**observation(0, "読み取り候補A", mode="scroll"), "display": 1}
        second = {**observation(250, "読み取り候補B", mode="scroll"), "display": 1}
        events = list(timeline_events([first, second]))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][1], "読み取り候補A")
        self.assertTrue(events[0][4])

    def test_write_timeline_marks_entries_below_configured_confidence(self):
        row = observation(1000, "未確認候補")
        row["lines"][0]["score"] = 0.89
        with TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "frames.jsonl"
            timeline = Path(temporary) / "result.txt"
            manifest.write_text(json.dumps(row) + "\n", encoding="utf-8")
            MODULE.write_timeline(manifest, timeline, "AG_dsANTPd0", min_score=0.9)
            self.assertIn("[要確認: 1000]", timeline.read_text(encoding="utf-8"))

    def test_write_timeline_records_japanese_recognizer_version(self):
        row = observation(1000, "未確認候補")
        with TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "frames.jsonl"
            timeline = Path(temporary) / "result.txt"
            manifest.write_text(json.dumps(row) + "\n", encoding="utf-8")
            MODULE.write_timeline(manifest, timeline, "AG_dsANTPd0",
                                  recognition_language="japan")
            self.assertIn("# OCR: RapidOCR / PP-OCRv4 mobile / CPU",
                          timeline.read_text(encoding="utf-8"))

    def test_write_timeline_can_keep_relative_frame_path(self):
        row = observation(1000, "未確認候補")
        row["lines"][0]["score"] = 0.89
        with TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "frames.jsonl"
            timeline = Path(temporary) / "result.txt"
            manifest.write_text(json.dumps(row) + "\n", encoding="utf-8")
            MODULE.write_timeline(manifest, timeline, "AG_dsANTPd0", min_score=0.9,
                                  include_frame_path=True)
            self.assertIn("[要確認: frames/1000.png]", timeline.read_text(encoding="utf-8"))

    def test_write_timeline_flags_single_character_honorific_as_ambiguous(self):
        row = observation(1000, "こ主人様")
        with TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "frames.jsonl"
            timeline = Path(temporary) / "result.txt"
            manifest.write_text(json.dumps(row) + "\n", encoding="utf-8")
            MODULE.write_timeline(manifest, timeline, "AG_dsANTPd0", min_score=0.9,
                                  include_frame_path=True)
            self.assertIn("こ主人様 [要確認: frames/1000.png]",
                          timeline.read_text(encoding="utf-8"))

    def test_keeps_single_character_changes_and_reappearance(self):
        observations = [observation(0, "パカポー"), observation(250, "パカポー"),
                        observation(500, "パカボー"), observation(750),
                        observation(1000, "パカボー")]
        self.assertEqual([(pts, text) for pts, text, *_ in timeline_events(observations)],
                         [(0, "パカポー"), (500, "パカボー"), (1000, "パカボー")])

    def test_progressive_caption_uses_frame_with_complete_text(self):
        observations = [observation(0, "パン"), observation(250, "パンカ"),
                        observation(500, "パンカパンパカポず"), observation(750)]
        self.assertEqual(list(timeline_events(observations)),
                         [(500, "パンカパンパカポず", 0.95, "frames/500.png", False)])

    def test_scroll_retains_only_new_positions_in_continuous_display(self):
        previous = observation(0, "最初", "もう一回", mode="scroll")["lines"]
        current = observation(250, "もう一回", "もう一回", mode="scroll")["lines"]
        self.assertEqual(new_scroll_lines(previous, current), current[1:])

    def test_scroll_deduplicates_near_duplicate_overlapping_rows(self):
        previous = observation(0, "古い上端", "んな食べ物よも、ご主人様と過ごす時間が大切です。",
                              mode="scroll")["lines"]
        current = observation(250, "新しい上端", "んな食べ物よりも、ご主人様と過ごす時間が大切です。",
                              mode="scroll")["lines"]
        self.assertEqual(new_scroll_lines(previous, current), [])

    def test_scroll_retains_a_more_complete_version_of_a_row(self):
        previous = observation(0, "んな食べ物よりも、ご主人様と過ごす時間が大切です。",
                              mode="scroll")["lines"]
        current = observation(250, "どんな食べ物よりも、ご主人様と過ごす時間が大切です。",
                              mode="scroll")["lines"]
        self.assertEqual(new_scroll_lines(previous, current), current)

    def test_scroll_does_not_repeat_rows_that_remain_visible(self):
        previous = observation(0, "一行目", "二行目", mode="scroll")["lines"]
        current = observation(250, "一行目", "二行目", mode="scroll")["lines"]
        for line in current:
            line["box"][1] += 1
            line["box"][3] += 1
        self.assertEqual(new_scroll_lines(previous, current), [])

    def test_scroll_drops_changed_top_fragment_when_lower_rows_overlap(self):
        previous = observation(0, "欠けた旧行", "継続行", "次の継続行", mode="scroll")["lines"]
        current = observation(250, "欠けた新読み", "継続行", "次の継続行", mode="scroll")["lines"]
        self.assertEqual(new_scroll_lines(previous, current), [])

    def test_scroll_emits_all_lines_after_content_replacement(self):
        previous = observation(0, "古い表示", mode="scroll")["lines"]
        current = observation(250, "新しい表示", mode="scroll")["lines"]
        self.assertEqual(new_scroll_lines(previous, current), current)

    def test_new_layout_starts_a_separate_observation(self):
        rows = [observation(0, "おはよう"), observation(500, "おはよう", region=1)]
        self.assertEqual([pts for pts, *_ in timeline_events(rows)], [0, 500])

    def test_same_image_with_ocr_disagreement_is_marked(self):
        rows = [{**observation(pts, text), "display": 1} for pts, text in
                [(0, "大三元"), (250, "大二元"), (500, "大三元")]]
        self.assertEqual(list(timeline_events(rows)), [(0, "大三元", 0.95, "frames/0.png", True)])

    def test_same_image_breaks_vote_ties_by_score(self):
        first = {**observation(0, "うっぴっ…びぴ"), "display": 1}
        second = {**observation(250, "うっぴっ…ぴ"), "display": 1}
        second["lines"][0]["score"] = 0.98
        self.assertEqual(list(timeline_events([first, second])),
                         [(250, "うっぴっ…ぴ", 0.98, "frames/250.png", True)])


class OverlayOCRConfigTests(unittest.TestCase):
    def test_make_ocr_keeps_chinese_as_default(self):
        rapidocr = SimpleNamespace(
            LangRec=SimpleNamespace(CH="ch", JAPAN="japan"),
            ModelType=SimpleNamespace(MOBILE="mobile"),
            OCRVersion=SimpleNamespace(PPOCRV4="det-v4", PPOCRV5="rec-v5"),
            RapidOCR=Mock(),
        )
        with patch.dict("sys.modules", {"rapidocr": rapidocr}):
            MODULE.make_ocr(Path("models"))
        params = rapidocr.RapidOCR.call_args.kwargs["params"]
        self.assertEqual(params["Rec.lang_type"], "ch")

    def test_make_ocr_selects_requested_recognition_language(self):
        rapidocr = SimpleNamespace(
            LangRec=SimpleNamespace(CH="ch", JAPAN="japan"),
            ModelType=SimpleNamespace(MOBILE="mobile"),
            OCRVersion=SimpleNamespace(PPOCRV4="det-v4", PPOCRV5="rec-v5"),
            RapidOCR=Mock(),
        )
        with patch.dict("sys.modules", {"rapidocr": rapidocr}):
            MODULE.make_ocr(Path("models"), "japan")
        params = rapidocr.RapidOCR.call_args.kwargs["params"]
        self.assertEqual(params["Rec.lang_type"], "japan")

    def test_make_ocr_uses_v4_recognizer_for_japanese(self):
        rapidocr = SimpleNamespace(
            LangRec=SimpleNamespace(CH="ch", JAPAN="japan"),
            ModelType=SimpleNamespace(MOBILE="mobile"),
            OCRVersion=SimpleNamespace(PPOCRV4="det-v4", PPOCRV5="rec-v5"),
            RapidOCR=Mock(),
        )
        with patch.dict("sys.modules", {"rapidocr": rapidocr}):
            MODULE.make_ocr(Path("models"), "japan")
        params = rapidocr.RapidOCR.call_args.kwargs["params"]
        self.assertEqual(params["Rec.ocr_version"], "det-v4")


class OverlayDisplayTests(unittest.TestCase):
    def test_same_ink_keeps_display_identity(self):
        previous_mask = object()
        with patch.object(MODULE, "same_ink", return_value=True):
            state = MODULE.display_assignment(object(), previous_mask, 4, 5)
        self.assertEqual(state, (previous_mask, 4))

    def test_layout_can_stabilize_dark_ink_while_using_detector(self):
        layout = {
            "video_id": "AG_dsANTPd0",
            "size": [1280, 720],
            "regions": [{
                "start_ms": 0,
                "end_ms": 1000,
                "crop": [25, 608, 630, 96],
                "mode": "replace",
                "dark_on_light": False,
                "group_dark_ink": True,
            }],
        }
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "layout.json"
            path.write_text(json.dumps(layout), encoding="utf-8")
            _, regions = MODULE.load_layout(path, 1280, 720, 1000)
        self.assertTrue(regions[0].group_dark_ink)


class OverlayPanelGateTests(unittest.TestCase):
    def test_white_panel_gate_rejects_colored_background(self):
        panel = np.full((100, 100, 3), 255, dtype=np.uint8)
        panel[20:40] = 0
        background = np.full((100, 100, 3), (210, 180, 140), dtype=np.uint8)

        self.assertTrue(MODULE.white_panel_visible(panel, 0.6))
        self.assertFalse(MODULE.white_panel_visible(background, 0.6))

    def test_run_separates_repeated_dialogue_across_hidden_panel(self):
        import cv2

        panel = np.full((32, 32, 3), 255, dtype=np.uint8)
        panel[10:12, 10:20] = 0
        background = np.full((32, 32, 3), (210, 180, 140), dtype=np.uint8)
        region = MODULE.Region(0, 5000, (0, 0, 32, 32), "replace", True, True, 0.6)
        frames = iter([(0, panel), (1000, panel), (2000, background),
                       (3000, background), (4000, panel)])
        args = SimpleNamespace(
            fps=1, change_pixels=1, min_score=0.85, input=Path("source.mp4"),
            layout=Path("layout.json"), start_ms=0, end_ms=None,
            workdir=None, models=Path("models"), recognition_language="japan",
            all_frames=True,
        )
        with TemporaryDirectory() as temporary:
            args.workdir = Path(temporary) / "run"
            with (patch.object(MODULE, "video_info", return_value=(32, 32, 5000)),
                  patch.object(MODULE, "load_layout", return_value=("AG_dsANTPd0", [region])),
                  patch.object(MODULE, "read_frames", return_value=frames),
                  patch.object(MODULE, "make_ocr", return_value=object()),
                  patch.object(MODULE, "recognize", return_value=[{
                      "text": "同じ発言", "score": 0.99, "box": [1, 1, 20, 10]
                  }])):
                MODULE.run(args)

            transcript = (args.workdir / "AG_dsANTPd0.screen-ocr.txt").read_text(encoding="utf-8")
            stats = json.loads((args.workdir / "stats.json").read_text(encoding="utf-8"))
        self.assertEqual(transcript.count("同じ発言"), 2)
        self.assertEqual(stats["ocr_frames"], 3)
        self.assertEqual(stats["saved_frames"], 4)


if __name__ == "__main__":
    unittest.main()
