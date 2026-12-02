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
    def test_publish_hashes_the_written_output_after_frame_checks(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            workdir = root / "outputs" / "shizuku-screen-ocr" / "AG_dsANTPd0"
            workdir.mkdir(parents=True)
            layout_path = root / "tools" / "scripts" / "layout.json"
            layout_path.parent.mkdir(parents=True)
            layout_path.write_text(json.dumps({
                "regions": [{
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
                "source_acquired_at": "2026-12-02T16:42:48+09:00",
                "layout": "tools/scripts/layout.json",
                "recognition_language": "ch",
                "change_pixels": 100,
                "min_score": 0.9,
                "notes": ["終了カードの直前で対象範囲を終了。"],
                "parts": [part],
            }), encoding="utf-8")
            (workdir / "source.mkv").write_bytes(b"source")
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
            self.assertEqual(verification["processing"]["range_ms"], [500, 2000])
            self.assertEqual(verification["processing"]["fps"], 4)
            self.assertEqual(verification["source"]["acquired_at"],
                             "2026-12-02T16:42:48+09:00")
            self.assertIn("終了カードの直前で対象範囲を終了。", verification["notes"])
            output.write_text("外部変更", encoding="utf-8")
            with patch.object(MERGE, "REPO_ROOT", root):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    MERGE.publish_candidate(
                        workdir, output, ["1000=outputs/review.png"], replace_existing=True)
            self.assertEqual(output.read_text(encoding="utf-8"), "外部変更")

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

    def test_candidate_excludes_configured_ui_status_and_counts_it(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            workdir = root / "outputs" / "shizuku-screen-ocr" / "G9nKpwooA2Y"
            part_dir = workdir / "part1"
            part_dir.mkdir(parents=True)
            (workdir / "parts.json").write_text(json.dumps({
                "video_id": "G9nKpwooA2Y",
                "layout": "tools/scripts/screen_ocr_layouts/G9nKpwooA2Y.json",
                "min_score": 0.9,
                "exclude_exact_text": ["考え中..."],
                "parts": [{
                    "name": "part1", "start_ms": 0, "end_ms": 1000, "status": "complete",
                }],
            }), encoding="utf-8")
            rows = [record(100, 1, "考え中..."), record(200, 2, "実際の返答")]
            (part_dir / "frames.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                encoding="utf-8")

            with patch.object(MERGE, "REPO_ROOT", root):
                summary = MERGE.make_candidate(workdir)

            candidate = (workdir / "merged_candidate.anonymized.screen-ocr.txt").read_text(
                encoding="utf-8")
            self.assertNotIn("考え中...", candidate)
            self.assertIn("実際の返答", candidate)
            self.assertEqual(summary["excluded_entries"], 1)
            self.assertEqual(summary["candidate_entries"], 1)
            with patch.object(MERGE, "REPO_ROOT", root):
                rebuilt_summary = MERGE.make_candidate(workdir, rebuild=True)
            self.assertEqual(rebuilt_summary["excluded_entries"], 1)
            self.assertTrue((workdir / "merged_candidate.anonymized.screen-ocr.superseded.txt").is_file())
            self.assertTrue((workdir / "merge_summary.superseded.json").is_file())


if __name__ == "__main__":
    unittest.main()