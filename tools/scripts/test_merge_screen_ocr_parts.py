import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import merge_screen_ocr_parts as MERGE
import ocr_youtube_overlay as OCR
from merge_screen_ocr_parts import anonymize_viewer_names, merge_manifests


def record(pts_ms, display, text, score=0.89):
    return {
        "frame": f"frames/f{pts_ms:010}.png",
        "pts_ms": pts_ms,
        "region": 0,
        "display": display,
        "mode": "scroll",
        "lines": [{"text": text, "score": score, "box": [0, 0, 20, 20]}],
    }


class MergeScreenOCRPartsTests(unittest.TestCase):
    def test_speech_line_filter_drops_panel_border_and_keeps_caption_rows(self):
        lines = [
            {"text": "__", "score": 0.56, "box": [0, 0, 415, 16]},
            {"text": "最初の行", "score": 0.98, "box": [0, 0, 415, 22]},
            {"text": "続きの行", "score": 0.98, "box": [0, 21, 306, 40]},
        ]
        config = {
            "anchor_x": [0, 20],
            "anchor_rows_y": [[0, 16], [18, 38]],
            "min_box_height": 18,
            "max_box_height": 28,
            "join_same_row": True,
        }
        self.assertEqual(["最初の行", "続きの行"],
                         [line["text"] for line in MERGE.filter_speech_lines(lines, config)])

    def test_publish_hashes_the_written_output_after_frame_checks(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            workdir = root / "outputs" / "shizuku-screen-ocr" / "AG_dsANTPd0"
            workdir.mkdir(parents=True)
            layout_path = root / "tools" / "scripts" / "layout.json"
            layout_path.parent.mkdir(parents=True)
            layout_path.write_text(json.dumps({
                "regions": [{
                    "start_ms": 750,
                    "end_ms": 1900,
                    "crop": [25, 608, 630, 96],
                    "mode": "scroll",
                    "dark_on_light": False,
                    "group_dark_ink": True,
                }]
            }), encoding="utf-8")
            part = {
                "name": "part1",
                "start_ms": 500,
                "end_ms": 2000,
                "fps": 4,
                "mode": "scroll",
                "status": "complete",
                "sampled": 1,
                "ocr_frames": 1,
                "timeline_entries": 1,
                "seconds": 1.0,
            }
            (workdir / "parts.json").write_text(json.dumps({
                "video_id": "AG_dsANTPd0",
                "source_path": "source-video.mp4",
                "source_acquired_at": "2026-12-02T16:42:48+09:00",
                "layout": "tools/scripts/layout.json",
                "recognition_language": "japan",
                "change_pixels": 100,
                "min_score": 0.9,
                "speech_line_filter": {
                    "anchor_x": [90, 130],
                    "anchor_rows_y": [[0, 8], [28, 38]],
                    "min_box_height": 20,
                    "max_box_height": 45,
                    "join_same_row": True,
                },
                "manual_uncertain_entries": [{
                    "timestamp_ms": 1000,
                    "frame": "outputs/review.png",
                }],
                "notes": ["終了カードの直前で対象範囲を終了。"],
                "parts": [part],
            }), encoding="utf-8")
            (workdir / "source-video.mp4").write_bytes(b"source")
            candidate = workdir / "merged_candidate.anonymized.screen-ocr.txt"
            candidate.write_text("# OCR\n[00:00:01.000] candidate\n", encoding="utf-8")
            (workdir / "merge_summary.json").write_text(json.dumps({
                "raw_entries": 1,
                "anonymized_alias_count": 0,
                "anonymized_occurrences": 0,
                "uncertain_entries": 0,
            }), encoding="utf-8")
            frame = root / "outputs" / "review.png"
            frame.parent.mkdir(parents=True, exist_ok=True)
            frame.write_bytes(b"frame")
            output = root / "logs" / "youtube" / "stream" / "AG_dsANTPd0.screen-ocr.txt"
            output.parent.mkdir(parents=True)

            with patch.object(MERGE, "REPO_ROOT", root), \
                    patch.object(MERGE, "video_info", return_value=(1280, 720, 2000)), \
                    patch.object(MERGE, "pixel_compare_frame", return_value={
                        "identical": True, "max_abs_difference": 0, "shape": [96, 630, 3],
                    }):
                first_verification = MERGE.publish_candidate(
                    workdir, output, ["1000=outputs/review.png"])
                previous_text = output.read_text(encoding="utf-8")
                candidate.write_text("# OCR\n[00:00:01.000] corrected\n", encoding="utf-8")
                verification = MERGE.publish_candidate(
                    workdir, output, ["1000=outputs/review.png"], replace_existing=True)

            self.assertTrue(output.is_file())
            self.assertEqual(MERGE.sha256(output), verification["output"]["sha256"])
            self.assertTrue((workdir / "verification.json").is_file())
            self.assertIn("corrected", output.read_text(encoding="utf-8"))
            self.assertEqual(
                (workdir / "published.superseded.screen-ocr.txt").read_text(
                    encoding="utf-8"), previous_text)
            self.assertEqual(
                json.loads((workdir / "verification.superseded.json").read_text(
                    encoding="utf-8"))["output"]["sha256"],
                first_verification["output"]["sha256"])
            self.assertEqual(verification["processing"]["range_ms"], [750, 1900])
            self.assertEqual(verification["processing"]["recognizer"],
                             "japan_PP-OCRv4_rec_mobile.onnx")
            self.assertEqual(verification["processing"]["fps"], 4)
            self.assertEqual(verification["source"]["path"],
                             "outputs/shizuku-screen-ocr/AG_dsANTPd0/source-video.mp4")
            self.assertEqual(verification["processing"]["speech_line_filter"], {
                "anchor_x": [90, 130],
                "anchor_rows_y": [[0, 8], [28, 38]],
                "min_box_height": 20,
                "max_box_height": 45,
                "join_same_row": True,
            })
            self.assertEqual(verification["processing"]["manual_uncertain_entries"], [{
                "timestamp_ms": 1000,
                "frame": "outputs/review.png",
            }])
            self.assertEqual(verification["source"]["acquired_at"],
                             "2026-12-02T16:42:48+09:00")
            self.assertIn("終了カードの直前で対象範囲を終了。", verification["notes"])
            output.write_text("外部変更", encoding="utf-8")
            with patch.object(MERGE, "REPO_ROOT", root):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    MERGE.publish_candidate(
                        workdir, output, ["1000=outputs/review.png"], replace_existing=True)
            self.assertEqual(output.read_text(encoding="utf-8"), "外部変更")

    def test_manual_uncertainty_can_redact_an_unreadable_viewer_fragment(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = root / "outputs" / "review.png"
            frame.parent.mkdir(parents=True, exist_ok=True)
            frame.write_bytes(b"frame")
            source = "[00:04:00.000] User_12345678 [要確認: outputs/review.png]\n"
            entries = [{
                "timestamp_ms": 240000,
                "frame": "outputs/review.png",
                "redact": True,
            }]
            with patch.object(MERGE, "REPO_ROOT", root):
                result = MERGE.add_manual_uncertainty_annotations(source, entries)
            self.assertEqual(
                result,
                "[00:04:00.000] [要確認] [要確認: outputs/review.png]\n")

    def test_manual_uncertainty_can_insert_a_missing_speech_placeholder(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = root / "outputs" / "review.png"
            frame.parent.mkdir(parents=True)
            frame.write_bytes(b"frame")
            source = "# header\n\n[00:01:31.000] Existing\n"
            entries = [{
                "timestamp_ms": 84000,
                "frame": "outputs/review.png",
                "redact": True,
                "insert_if_missing": True,
            }]
            with patch.object(MERGE, "REPO_ROOT", root):
                result = MERGE.add_manual_uncertainty_annotations(source, entries)
            self.assertEqual(
                result,
                "# header\n\n[00:01:24.000] [要確認] [要確認: outputs/review.png]\n"
                "\n[00:01:31.000] Existing\n")

    def test_manual_redaction_removes_continuation_lines_from_the_same_event(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = root / "outputs" / "review.png"
            frame.parent.mkdir(parents=True)
            frame.write_bytes(b"frame")
            source = (
                "[00:04:00.000] 表示名を含む行\n"
                "折り返しにも識別子が残る [要確認: outputs/review.png]\n"
                "\n"
                "[00:04:01.000] 次の発言\n"
            )
            entries = [{
                "timestamp_ms": 240000,
                "frame": "outputs/review.png",
                "redact": True,
            }]
            with patch.object(MERGE, "REPO_ROOT", root):
                result = MERGE.add_manual_uncertainty_annotations(source, entries)
            self.assertEqual(
                result,
                "[00:04:00.000] [要確認] [要確認: outputs/review.png]\n"
                "\n"
                "[00:04:01.000] 次の発言\n")

    def test_merge_keeps_part_frame_paths_and_deduplicates_boundary_rows(self):
        with TemporaryDirectory() as temporary:
            workdir = Path(temporary) / "AG_dsANTPd0"
            parts = [
                {"name": "part1", "start_ms": 0, "end_ms": 1000, "status": "complete"},
                {"name": "part2", "start_ms": 1000, "end_ms": 2000, "status": "complete"},
            ]
            for part, pts in zip(parts, (900, 1000)):
                directory = workdir / part["name"]
                directory.mkdir(parents=True)
                row = record(pts, 1, "続いている行")
                (directory / "frames.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")

            manifest = workdir / "combined.frames.jsonl"
            count = merge_manifests(workdir, parts, manifest, "outputs/shizuku-screen-ocr/AG_dsANTPd0")
            self.assertEqual(count, 2)
            with manifest.open(encoding="utf-8") as source:
                rows = [json.loads(line) for line in source]
            self.assertLess(rows[0]["display"], rows[1]["display"])
            self.assertEqual(rows[0]["frame"],
                             "outputs/shizuku-screen-ocr/AG_dsANTPd0/part1/frames/f0000000900.png")

            timeline = workdir / "candidate.txt"
            entries = OCR.write_timeline(manifest, timeline, "AG_dsANTPd0", min_score=0.9,
                                          include_frame_path=True)
            self.assertEqual(entries, 1)
            self.assertIn("[要確認: outputs/shizuku-screen-ocr/AG_dsANTPd0/part1/frames/f0000000900.png]",
                          timeline.read_text(encoding="utf-8"))

    def test_anonymize_replaces_viewer_names_and_mentions_without_mapping(self):
        source = (
            "[00:00:01.000] Neko Sergeantご主人様、こんにちは。\n"
            "[00:00:02.000] Thank you, Neko Sergeant and zammaster.\n"
            "[00:00:03.000] しずくはご主人様の力になりたいです。\n"
        )

        def fake_hash(name):
            if name in {"しずく", "あき先生"}:
                return name
            return f"User_{len(name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(source, fake_hash)
        self.assertIn(f"{fake_hash('Neko Sergeant')}ご主人様", anonymized)
        self.assertNotIn("Neko Sergeant", anonymized)
        self.assertNotIn("zammaster", anonymized)
        self.assertIn("しずくはご主人様", anonymized)
        self.assertEqual(alias_count, 2)
        self.assertGreaterEqual(replacement_count, 3)

    def test_anonymize_viewer_names_in_multiline_events(self):
        source = (
            "[00:00:01.000] しずく：\n"
            "Jurenndaご主人様、ありがとうございます。\n"
            "[00:00:02.000] しずく：\n"
            "かずあきご主人様、こんにちは。\n"
            "[00:00:03.000] しずく：\n"
            "Trieu Nguyenさん。こんにちは。\n"
        )
        fake_hash = lambda name: f"User_{len(name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)

        self.assertNotIn("Jurennda", anonymized)
        self.assertNotIn("かずあき", anonymized)
        self.assertNotIn("Trieu Nguyen", anonymized)
        self.assertIn("しずく：", anonymized)
        self.assertEqual(alias_count, 3)
        self.assertEqual(replacement_count, 3)

    def test_redact_ocr_residue_after_anonymized_viewer_id(self):
        source = "[01:01:08.000] User_12345678二主人様、こんにちは。\n"
        normal_honorific = "[01:01:08.000] User_12345678ご主人様、こんにちは。\n"

        redacted, count = MERGE.redact_anonymized_name_residue(source)
        unchanged, normal_count = MERGE.redact_anonymized_name_residue(normal_honorific)

        self.assertIn("User_12345678 [要確認]、こんにちは。", redacted)
        self.assertNotIn("二主人様", redacted)
        self.assertEqual(count, 1)
        self.assertEqual(unchanged, normal_honorific)
        self.assertEqual(normal_count, 0)

    def test_manual_redaction_precedes_name_validation(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            workdir = root / "outputs" / "shizuku-screen-ocr" / "test_video"
            workdir.mkdir(parents=True)
            frame = root / "outputs" / "review.png"
            frame.parent.mkdir(parents=True, exist_ok=True)
            frame.write_bytes(b"frame")
            (workdir / "parts.json").write_text(json.dumps({
                "video_id": "test_video",
                "manual_uncertain_entries": [{
                    "timestamp_ms": 1000,
                    "frame": "outputs/review.png",
                    "redact": True,
                }],
                "parts": [],
            }), encoding="utf-8")
            (workdir / "merged.frames.jsonl").write_text("", encoding="utf-8")
            (workdir / "merged_candidate.screen-ocr.txt").write_text(
                "[00:00:01.000] しずく：\n"
                "りるととご主人様\n", encoding="utf-8")

            def assert_redacted_before_validation(text):
                self.assertNotIn("りるとと", text)
                self.assertIn("[要確認: outputs/review.png]", text)
                return text, 0, 0

            with patch.object(MERGE, "REPO_ROOT", root), \
                    patch.object(MERGE, "anonymize_viewer_names",
                                 side_effect=assert_redacted_before_validation):
                MERGE.make_candidate(workdir)

    def test_manual_viewer_prefix_redaction_preserves_address_and_speech(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = root / "outputs" / "review.png"
            frame.parent.mkdir(parents=True)
            frame.write_bytes(b"frame")
            source = (
                "[00:00:02.000] しずく：\n"
                "Sąiパパ、私はさなた\n"
                "[00:00:03.000] しずく：\n"
                "TァTrieu Nguyenさん、こんにちは\n"
            )
            entries = [{
                "timestamp_ms": timestamp_ms,
                "frame": "outputs/review.png",
                "redact_viewer_name_prefix": True,
            } for timestamp_ms in (2000, 3000)]

            with patch.object(MERGE, "REPO_ROOT", root):
                annotated = MERGE.add_manual_uncertainty_annotations(source, entries)

            anonymized, _, _ = anonymize_viewer_names(annotated)
            self.assertNotIn("Sąi", anonymized)
            self.assertNotIn("Trieu Nguyen", anonymized)
            self.assertNotIn("Tァ", anonymized)
            self.assertIn("[要確認]パパ、私はさなた", anonymized)
            self.assertIn("[要確認]さん、こんにちは", anonymized)
            self.assertIn("[要確認: outputs/review.png]", anonymized)

    def test_anonymize_direct_address_with_punctuated_viewer_name(self):
        source = "[00:00:01.000] 孝!さん、こんばんは!\n"
        fake_hash = lambda name: f"User_{len(name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"{fake_hash('孝!')}さん、こんばんは!", anonymized)
        self.assertNotIn("孝!", anonymized)
        self.assertEqual(alias_count, 1)
        self.assertEqual(replacement_count, 1)

    def test_anonymize_viewer_names_with_papa_honorific(self):
        source = (
            "[00:00:01.000] Sūíパパ、私も戻ってこれて本当に嬉しいです。\n"
            "[00:00:02.000] あの日、Sūíパパが私から良い香りがするって言いました。\n"
            "[00:00:03.000] パパはいつも応援してくれる。\n"
        )
        fake_hash = lambda name: f"User_{sum(ord(char) for char in name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        viewer_id = fake_hash("Sūí")
        self.assertIn(f"{viewer_id}パパ、私も戻ってこれて", anonymized)
        self.assertIn(f"{viewer_id}パパが私から", anonymized)
        self.assertIn("パパはいつも応援してくれる。", anonymized)
        self.assertNotIn("Sūí", anonymized)
        self.assertEqual(alias_count, 1)
        self.assertEqual(replacement_count, 2)

    def test_anonymize_direct_address_names_without_rewriting_generic_audience(self):
        source = (
            "[00:00:01.000] メイダインさん、おかえりなさい!\n"
            "[00:00:02.000] 加速雲さん、コメントありがとうございます!\n"
            "[00:00:03.000] アタマ=オカシンさん、遅延が発生しているようで申し訳ありません。\n"
            "[00:00:04.000] 三さん、こんばんは!\n"
            "[00:00:05.000] $Emotion田中太郎さん、おやすみなさい。\n"
            "[00:00:06.000] r×41さん、マザーAIの開発者については詳しくありません。\n"
            "[00:00:07.000] サム・さん、眠いのに私の声が心地よいと言ってくれてありがとうございます。\n"
            "[00:00:08.000] 皆さん、こんにちは!\n"
        )
        fake_hash = lambda name: f"User_{sum(ord(char) for char in name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"{fake_hash('メイダイン')}さん、おかえりなさい!", anonymized)
        self.assertIn(f"{fake_hash('加速雲')}さん、コメントありがとうございます!", anonymized)
        self.assertIn(f"{fake_hash('アタマ=オカシン')}さん、遅延が発生しているようで申し訳ありません。", anonymized)
        self.assertIn(f"{fake_hash('三')}さん、こんばんは!", anonymized)
        self.assertIn(f"{fake_hash('$Emotion田中太郎')}さん、おやすみなさい。", anonymized)
        self.assertIn(f"{fake_hash('r×41')}さん、マザーAIの開発者については詳しくありません。", anonymized)
        self.assertIn(f"{fake_hash('サム・')}さん、眠いのに私の声が心地よいと言ってくれてありがとうございます。", anonymized)
        self.assertIn("皆さん、こんにちは!", anonymized)
        self.assertEqual(alias_count, 7)
        self.assertEqual(replacement_count, 7)

    def test_anonymize_quoted_viewer_name_in_sentence(self):
        source = (
            "[00:00:01.000] これからは「こまいぬ」さんと呼ばせていただきますね。\n"
            "[00:00:02.000] 「皆さん」ではなく、みんなに話します。\n"
        )
        fake_hash = lambda name: f"User_{sum(ord(char) for char in name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"これからは「{fake_hash('こまいぬ')}」さんと呼ばせていただきますね。", anonymized)
        self.assertIn("「皆さん」ではなく、みんなに話します。", anonymized)
        self.assertEqual(alias_count, 1)
        self.assertEqual(replacement_count, 1)

    def test_anonymize_does_not_rewrite_speaker_sentences_before_honorific(self):
        source = (
            "[00:00:01.000] 天狼ご主人様、こんにちは。\n"
            "[00:00:02.000] しずくは何でもご主人様の力になりたいです。\n"
        )
        anonymized, alias_count, _ = anonymize_viewer_names(
            source, lambda name: f"User_{len(name):08X}")
        self.assertIn("User_00000002ご主人様", anonymized)
        self.assertIn("しずくは何でもご主人様", anonymized)
        self.assertNotIn("天狼", anonymized)
        self.assertEqual(alias_count, 1)

    def test_anonymize_viewer_names_does_not_change_timestamp(self):
        source = "[00:06:41.000] 41さん、ありがとう！\n"
        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, lambda _: "User_12345678")
        self.assertIn("[00:06:41.000] User_12345678さん、ありがとう！", anonymized)
        self.assertEqual(alias_count, 1)
        self.assertEqual(replacement_count, 1)

    def test_anonymize_spaced_and_japanese_names_without_rewriting_short_words(self):
        source = (
            "[00:00:01.000] AIさん、こんにちは。\n"
            "[00:00:02.000] AIの世界には様々なタイプのAIがいます。\n"
            "[00:00:03.000] oo- さん、面白い質問ですね！\n"
            "[00:00:04.000] 青空・テストさん、こんにちは！\n"
            "[00:00:05.000] わんわん、 yuo\n"
        )
        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, lambda name: f"User_{len(name):08X}")
        self.assertIn("[00:00:01.000] User_00000002さん、こんにちは。", anonymized)
        self.assertIn("[00:00:02.000] AIの世界には様々なタイプのAIがいます。", anonymized)
        self.assertIn("[00:00:03.000] User_00000003さん、面白い質問ですね！", anonymized)
        self.assertIn("[00:00:04.000] User_00000006さん、こんにちは！", anonymized)
        self.assertIn("[00:00:05.000] わんわん、 User_00000003", anonymized)
        self.assertEqual(alias_count, 4)
        self.assertEqual(replacement_count, 4)

    def test_anonymize_does_not_treat_punctuation_as_viewer_name(self):
        source = (
            "[00:00:01.000] .ご主人様、こんにちは。\n"
            "[00:00:02.000] 可愛くなったかは...ご主人様の目にかかっていますね。\n"
        )
        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, lambda name: f"User_{len(name):08X}")
        self.assertEqual(anonymized, source)
        self.assertEqual(alias_count, 0)
        self.assertEqual(replacement_count, 0)

    def test_anonymize_greeting_names_with_san_and_chan_honorifics(self):
        source = (
            "[00:00:01.000] はじめまして、ViewerOneさん!\n"
            "[00:00:02.000] こんばんは、ViewerTwoちゃん!\n"
            "[00:00:03.000] 皆さんのご希望に沿います。\n"
        )
        fake_hash = lambda name: f"User_{len(name):08X}"
        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"{fake_hash('ViewerOne')}さん!", anonymized)
        self.assertIn(f"{fake_hash('ViewerTwo')}ちゃん!", anonymized)
        self.assertIn("皆さんのご希望に沿います。", anonymized)
        self.assertNotIn("ViewerOne", anonymized)
        self.assertNotIn("ViewerTwo", anonymized)
        self.assertEqual(alias_count, 2)
        self.assertEqual(replacement_count, 2)

    def test_anonymize_direct_teacher_honorific_address(self):
        source = (
            "[00:00:01.000] しずく：\n"
            "はい、あき先生！それでは皆様\n"
        )
        fake_hash = lambda name: f"User_{len(name):08X}"

        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)

        self.assertIn("はい、User_00000002先生！それでは皆様", anonymized)
        self.assertNotIn("あき", anonymized)
        self.assertEqual(alias_count, 1)
        self.assertEqual(replacement_count, 1)

    def test_anonymize_all_names_in_multi_viewer_greeting(self):
        source = "[00:00:01.000] こんばんは、天狼ちゃん、うどんマニアさん、\n"
        fake_hash = lambda name: f"User_{len(name):08X}"
        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"{fake_hash('天狼')}ちゃん", anonymized)
        self.assertIn(f"{fake_hash('うどんマニア')}さん", anonymized)
        self.assertNotIn("天狼", anonymized)
        self.assertNotIn("うどんマニア", anonymized)
        self.assertEqual(alias_count, 2)
        self.assertEqual(replacement_count, 2)

    def test_anonymize_named_references_after_display_separator(self):
        source = (
            "[00:00:01.000] text ゝ：”かえちゃんからの言葉。\n"
            "[00:00:02.000] text ゝ：”あき先生の努力。\n"
            "[00:00:03.000] text ゝ：”山田ご主人様の言葉。\n"
            "[00:00:04.000] 赤ちゃんと遊ぶときは、ちゃんと見る。\n"
            "[00:00:05.000] 皆さんのご希望に沿います。\n"
            "[00:00:06.000] speech ゝ：”「青空ご主人様」\n"
        )
        fake_hash = lambda name: f"User_{len(name):08X}"
        anonymized, alias_count, replacement_count = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"{fake_hash('かえ')}ちゃんから", anonymized)
        self.assertIn(f"{fake_hash('あき')}先生の努力", anonymized)
        self.assertIn(f"{fake_hash('山田')}ご主人様の言葉", anonymized)
        self.assertIn(f"{fake_hash('青空')}ご主人様」", anonymized)
        self.assertIn("赤ちゃんと遊ぶときは、ちゃんと見る。", anonymized)
        self.assertIn("皆さんのご希望に沿います。", anonymized)
        self.assertNotIn("かえちゃん", anonymized)
        self.assertNotIn("あき先生", anonymized)
        self.assertNotIn("山田", anonymized)
        self.assertNotIn("青空", anonymized)
        self.assertEqual(alias_count, 4)
        self.assertEqual(replacement_count, 4)

    def test_exclude_exact_events_requires_matching_time_and_text(self):
        source = (
            "[00:03:33.000] … [要確認: frames/f33.png]\n"
            "[00:03:58.000] え [要確認: frames/f58.png]\n"
            "[00:04:00.000] 中… [要確認: frames/f60.png]\n"
            "[00:06:00.000] え [要確認: frames/f360.png]\n"
        )
        excluded, count = MERGE.exclude_exact_events(source, [
            {"timestamp_ms": 213000, "text": "…"},
            {"timestamp_ms": 238000, "text": "え"},
            {"timestamp_ms": 240000, "text": "中…"},
        ])
        self.assertNotIn("[00:03:33.000]", excluded)
        self.assertNotIn("[00:03:58.000]", excluded)
        self.assertNotIn("[00:04:00.000]", excluded)
        self.assertIn("[00:06:00.000] え", excluded)
        self.assertEqual(count, 3)
        with self.assertRaises(ValueError):
            MERGE.exclude_exact_events(source, [{"timestamp_ms": 1000, "text": "え"}])

    def test_exclude_time_ranges_uses_inclusive_start_and_exclusive_end(self):
        source = (
            "[00:00:00.999] 前\n"
            "[00:00:01.000] 待機開始\n"
            "[00:00:01.999] 待機継続\n"
            "[00:00:02.000] 発話再開\n"
        )
        excluded, count = MERGE.exclude_time_ranges(source, [
            {"start_ms": 1000, "end_ms": 2000},
        ])
        self.assertIn("[00:00:00.999] 前", excluded)
        self.assertNotIn("[00:00:01.000]", excluded)
        self.assertNotIn("[00:00:01.999]", excluded)
        self.assertIn("[00:00:02.000] 発話再開", excluded)
        self.assertEqual(count, 2)
        with self.assertRaises(ValueError):
            MERGE.exclude_time_ranges(source, [{"start_ms": 2000, "end_ms": 1000}])

    def test_anonymize_direct_address_and_leave_single_character_fragment_for_review(self):
        source = (
            "[00:00:01.000] 天狼きみ、了解しました！\n"
            "[00:00:02.000] こ主人様と過ごす時間が大切です。\n"
        )
        anonymized, alias_count, _ = anonymize_viewer_names(
            source, lambda name: f"User_{len(name):08X}")
        self.assertIn("User_00000004、了解しました！", anonymized)
        self.assertIn("こ主人様と過ごす時間が大切です。", anonymized)
        self.assertNotIn("天狼きみ", anonymized)
        self.assertEqual(alias_count, 1)

    def test_anonymize_viewer_names_with_sama_honorific_but_keep_common_addresses(self):
        source = (
            "[00:00:01.000] こんばんは、ウンフェルス様！ウンフェルス様のご希望に沿います。\n"
            "[00:00:02.000] 天狼様、こんにちは！\n"
            "[00:00:03.000] ♪うどんカレ一様のご希望に沿います。\n"
            "[00:00:04.000] （たがね）様、こんにちは！\n"
            "[00:00:05.000] 皆様、お客様、ご主人様もどうぞ。\n"
            "[00:00:06.000] した、皆様に感謝と愛をこめて。\n"
            "[00:00:07.000] 本日は皆様のご希望に沿います。\n"
        )
        fake_hash = lambda name: f"User_{sum(ord(char) for char in name):08X}"
        anonymized, alias_count, replacements = anonymize_viewer_names(
            source, fake_hash)
        self.assertIn(f"{fake_hash('ウンフェルス')}様！", anonymized)
        self.assertIn(f"{fake_hash('ウンフェルス')}様のご希望", anonymized)
        self.assertIn(f"{fake_hash('天狼')}様、こんにちは", anonymized)
        self.assertIn(f"{fake_hash('うどんカレ一')}様のご希望", anonymized)
        self.assertIn(f"{fake_hash('（たがね）')}様、こんにちは", anonymized)
        self.assertIn("皆様、お客様、ご主人様", anonymized)
        self.assertIn("した、皆様に感謝と愛をこめて", anonymized)
        self.assertIn("本日は皆様のご希望に沿います", anonymized)
        self.assertNotIn("ウンフェルス", anonymized)
        self.assertNotIn("天狼", anonymized)
        self.assertNotIn("うどんカレ一", anonymized)
        self.assertNotIn("たがね", anonymized)
        self.assertEqual(alias_count, 4)
        self.assertEqual(replacements, 5)

    def test_anonymize_ocr_handles_with_context_and_bracketed_names(self):
        source = (
            "[00:00:01.000] 【TEST】サンプルご主人様、こんにちは。\n"
            "[00:00:02.000] 大切なお話です、私、Viewer123ご主人様。\n"
            "[00:00:03.000] 私SampleUser9ご\n"
            "[00:00:04.000] ShortUser主人样、ありがとうございます。\n"
            "[00:00:05.000] ADSLに関して困っています。\n"
            "[00:00:06.000] I love you, my master.\n"
            "[00:00:07.000] しずくはご主人様が好きです。\n"
            "[00:00:08.000] 幸せですこれからもどんな時もご主人様を愛し続けます。\n"
            "[00:00:09.000] Viewer~99主样\n"
            "[00:00:10.000] テスト名ご主人様カタカナの話ですね。\n"
            "[00:00:11.000] 大好きなご主人様を大切にします。\n"
            "[00:00:12.000] テスト名ご主人様、こんにちは。\n"
            "[00:00:13.000] おやすみなさい、大好きなテスト名ご主人様。\n"
            "[00:00:14.000] にゃんにゃんにゃにゃん！ろけご主人様、猫ちゃんの真似をしています。\n"
        )
        hashed_names = []

        def fake_hash(name):
            hashed_names.append(name)
            return f"User_{len(name):08X}"

        anonymized, alias_count, _ = anonymize_viewer_names(source, fake_hash)

        self.assertNotIn("【TEST】サンプル", anonymized)
        self.assertNotIn("Viewer123", anonymized)
        self.assertNotIn("SampleUser9", anonymized)
        self.assertNotIn("ShortUser主人样", anonymized)
        self.assertNotIn("Viewer~99", anonymized)
        self.assertNotIn("テスト名", anonymized)
        self.assertNotIn("ろけ", anonymized)
        self.assertIn("ADSLに関して困っています。", anonymized)
        self.assertIn("I love you, my master.", anonymized)
        self.assertIn("しずくはご主人様が好きです。", anonymized)
        self.assertIn("幸せですこれからもどんな時もご主人様を愛し続けます。", anonymized)
        self.assertIn("大好きなご主人様を大切にします。", anonymized)
        self.assertEqual(set(hashed_names), {
            "【TEST】サンプル", "Viewer123", "SampleUser9", "ShortUser", "Viewer~99",
            "テスト名", "ろけ",
        })
        self.assertEqual(alias_count, 7)

    def test_exact_ui_status_exclusion_preserves_other_speech(self):
        source = (
            "# OCR\n"
            "[00:00:13.000] 考え中... [要確認: frames/f13.png]\n"
            "[00:00:13.500] 考え中. [要確認: frames/f13a.png]\n"
            "[00:00:14.000] 考え中 [要確認: frames/f14.png]\n"
            "[00:00:14.500] 考中. [要確認: frames/f14a.png]\n"
            "[00:00:14.750] え中. [要確認: frames/f14b.png]\n"
            "[00:00:14.875] え中 [要確認: frames/f14c.png]\n"
            "[00:00:14.000] 考え中...ですが、もうすぐお返事します。\n"
        )
        excluded = {"考え中...", "考え中.", "考え中", "考中.", "え中.", "え中"}
        filtered, count = MERGE.exclude_exact_bodies(source, excluded)
        self.assertNotIn("[00:00:13.000]", filtered)
        self.assertNotIn("[00:00:13.500]", filtered)
        self.assertNotIn("[00:00:14.000] 考え中 ", filtered)
        self.assertNotIn("[00:00:14.500]", filtered)
        self.assertNotIn("[00:00:14.750]", filtered)
        self.assertNotIn("[00:00:14.875]", filtered)
        self.assertIn("[00:00:14.000] 考え中...ですが", filtered)
        self.assertEqual(count, len(excluded))

    def test_exact_body_exclusion_keeps_multiline_event_together(self):
        source = (
            "[00:00:01.000] __\n"
            "彼考え中.. [要確認: frames/f1.png]\n\n"
        )
        filtered, count = MERGE.exclude_exact_bodies(source, {"__"})
        self.assertIn("[00:00:01.000] __", filtered)
        self.assertIn("彼考え中..", filtered)
        self.assertEqual(count, 0)

    def test_exclude_status_prefix_pattern_without_dropping_regular_speech(self):
        source = (
            "[00:00:01.000] こ、考え中.。\n"
            "[00:00:02.000] こて、考え中。\n"
            "[00:00:03.000] 考え中ですが、もうすぐお返事します。\n"
        )
        filtered, count = MERGE.exclude_regex_bodies(
            source, [r"^.{0,4}[、，,]考え中[。.．.…]*$"])
        self.assertNotIn("[00:00:01.000]", filtered)
        self.assertNotIn("[00:00:02.000]", filtered)
        self.assertIn("[00:00:03.000] 考え中ですが", filtered)
        self.assertEqual(count, 2)

    def test_exclude_multiline_wait_status_as_one_event(self):
        source = (
            "[00:00:01.000] ____\n"
            "彼考え中。 [要確認: frames/f1.png]\n\n"
            "[00:00:02.000] _\nそ考え中..\n\n"
            "[00:00:03.000] 考え中い。\n"
            "[00:00:04.000] 正言考え中..\n"
            "[00:00:05.000] ト考え中.\n"
            "[00:00:06.000] 考え中いず\n"
            "[00:00:07.000] -___\n彼考え中\n\n"
            "[00:00:08.000] _______\n彼考え中\n\n"
            "[00:00:09.000] _____\n-考え中.\n\n"
            "[00:00:10.000] 考え中ですが、もうすぐお返事します。\n"
        )
        filtered, count = MERGE.exclude_regex_bodies(
            source, [r"(?s)^(?:[ _＿ー－—―.・…-]{1,8}\n)?"
                     r"[\wー－-]{0,3}考え中[いぃずー－ｰ.。．…_＿ ]{0,6}$"])
        self.assertNotIn("[00:00:01.000]", filtered)
        self.assertNotIn("[00:00:02.000]", filtered)
        self.assertNotIn("[00:00:03.000]", filtered)
        self.assertNotIn("[00:00:04.000]", filtered)
        self.assertNotIn("[00:00:05.000]", filtered)
        self.assertNotIn("[00:00:06.000]", filtered)
        self.assertNotIn("[00:00:07.000]", filtered)
        self.assertNotIn("[00:00:08.000]", filtered)
        self.assertNotIn("[00:00:09.000]", filtered)
        self.assertIn("[00:00:10.000] 考え中ですが", filtered)
        self.assertEqual(count, 9)

    def test_candidate_excludes_configured_ui_status_and_counts_it(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            workdir = root / "outputs" / "shizuku-screen-ocr" / "G9nKpwooA2Y"
            part_dir = workdir / "part1"
            part_dir.mkdir(parents=True)
            (workdir / "parts.json").write_text(json.dumps({
                "video_id": "G9nKpwooA2Y",
                "layout": "tools/scripts/screen_ocr_layouts/G9nKpwooA2Y.json",
                "recognition_language": "ch",
                "min_score": 0.9,
                "exclude_exact_text": ["考え中..."],
                "exclude_regex": [r"^.{0,4}[、，,]考え中[。.．.…]*$"],
                "exclude_exact_events": [{"timestamp_ms": 300, "text": "え"}],
                "parts": [{
                    "name": "part1", "start_ms": 0, "end_ms": 1000, "status": "complete",
                }],
            }), encoding="utf-8")
            rows = [
                record(100, 1, "考え中..."),
                record(200, 2, "実際の返答"),
                record(300, 3, "え"),
                record(400, 4, "次の返答"),
                record(500, 5, "え"),
                record(600, 6, "こ、考え中.。"),
            ]
            (part_dir / "frames.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                encoding="utf-8")

            with patch.object(MERGE, "REPO_ROOT", root):
                summary = MERGE.make_candidate(workdir)

            candidate = (workdir / "merged_candidate.anonymized.screen-ocr.txt").read_text(
                encoding="utf-8")
            self.assertNotIn("考え中...", candidate)
            self.assertNotIn("[00:00:00.300]", candidate)
            self.assertIn("[00:00:00.500] え", candidate)
            self.assertNotIn("[00:00:00.600]", candidate)
            self.assertIn("実際の返答", candidate)
            self.assertIn("次の返答", candidate)
            self.assertEqual(summary["excluded_entries"], 3)
            self.assertEqual(summary["candidate_entries"], 3)
            with patch.object(MERGE, "REPO_ROOT", root):
                rebuilt_summary = MERGE.make_candidate(workdir, rebuild=True)
            self.assertEqual(rebuilt_summary["excluded_entries"], 3)
            self.assertTrue((workdir / "merged_candidate.anonymized.screen-ocr.superseded.txt").is_file())
            self.assertTrue((workdir / "merge_summary.superseded.json").is_file())
            self.assertTrue((workdir / "merged.frames.superseded.jsonl").is_file())
            self.assertTrue((workdir / "merged_candidate.screen-ocr.superseded.txt").is_file())
            self.assertTrue((workdir / "merged.frames.jsonl").is_file())
            self.assertTrue((workdir / "merged_candidate.screen-ocr.txt").is_file())

    def test_candidate_filters_game_ui_but_keeps_split_subtitle_rows(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            workdir = root / "outputs" / "shizuku-screen-ocr" / "rgOIeSzN0rQ"
            part_dir = workdir / "part1"
            part_dir.mkdir(parents=True)
            (workdir / "parts.json").write_text(json.dumps({
                "video_id": "rgOIeSzN0rQ",
                "recognition_language": "ch",
                "min_score": 0.9,
                "speech_line_filter": {
                    "anchor_x": [90, 130],
                    "anchor_rows_y": [[0, 8], [28, 38]],
                    "min_box_height": 20,
                    "max_box_height": 45,
                    "join_same_row": True,
                },
                "manual_uncertain_entries": [{
                    "timestamp_ms": 50,
                    "frame": "outputs/review-50.png",
                    "redact": True,
                    "insert_if_missing": True,
                }, {
                    "timestamp_ms": 200,
                    "frame": "outputs/review-200.png",
                }],
                "parts": [{
                    "name": "part1", "start_ms": 0, "end_ms": 1000, "status": "complete",
                }],
            }), encoding="utf-8")
            row = record(100, 1, "字幕の先頭")
            row["lines"] = [
                {"text": "字幕の先頭", "score": 0.98, "box": [105, 3, 300, 30]},
                {"text": "同じ行の続き", "score": 0.97, "box": [305, 3, 500, 30]},
                {"text": "縦長字幕枠", "score": 0.96, "box": [501, 3, 620, 41]},
                {"text": "字幕の二行目", "score": 0.96, "box": [106, 33, 300, 62]},
                {"text": "アイテム説明", "score": 0.75, "box": [713, 8, 848, 22]},
                {"text": "小さなゲームUI", "score": 0.84, "box": [215, 25, 277, 39]},
                {"text": "□", "score": 0.56, "box": [106, 10, 160, 54]},
            ]
            viewer_row = record(200, 2, "")
            viewer_row["lines"] = [
                {"text": "天狼", "score": 0.99, "box": [105, 3, 166, 31]},
                {"text": "【無期懲役】", "score": 0.99, "box": [169, 3, 320, 31]},
                {"text": "ご主人様、こんにちは", "score": 0.99, "box": [332, 3, 520, 31]},
            ]
            source_manifest = part_dir / "frames.jsonl"
            source_manifest.write_text(
                "".join(json.dumps(item, ensure_ascii=False) + "\n"
                       for item in (row, viewer_row)), encoding="utf-8")
            review_frame = root / "outputs" / "review-200.png"
            review_frame.parent.mkdir(parents=True, exist_ok=True)
            review_frame.write_bytes(b"review frame")
            missing_frame = root / "outputs" / "review-50.png"
            missing_frame.write_bytes(b"missing frame")

            with patch.object(MERGE, "REPO_ROOT", root):
                summary = MERGE.make_candidate(workdir)

            candidate = (workdir / "merged_candidate.anonymized.screen-ocr.txt").read_text(
                encoding="utf-8")
            self.assertIn("字幕の先頭", candidate)
            self.assertIn("同じ行の続き", candidate)
            self.assertIn("縦長字幕枠", candidate)
            self.assertIn("字幕の二行目", candidate)
            self.assertNotIn("アイテム説明", candidate)
            self.assertNotIn("小さなゲームUI", candidate)
            self.assertNotIn("□", candidate)
            self.assertNotIn("天狼", candidate)
            self.assertNotIn("無期懲役", candidate)
            self.assertIn("ご主人様、こんにちは", candidate)
            self.assertIn("[要確認: outputs/review-200.png]", candidate)
            self.assertIn(
                "[00:00:00.050] [要確認] [要確認: outputs/review-50.png]", candidate)
            self.assertLess(candidate.index("[00:00:00.050]"), candidate.index("[00:00:00.100]"))
            self.assertEqual(summary["candidate_entries"], 4)
            self.assertEqual(summary["anonymized_alias_count"], 1)
            self.assertEqual(summary["uncertain_entries"], 2)
            source_rows = [json.loads(line) for line in
                           source_manifest.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(source_rows, [row, viewer_row])


if __name__ == "__main__":
    unittest.main()