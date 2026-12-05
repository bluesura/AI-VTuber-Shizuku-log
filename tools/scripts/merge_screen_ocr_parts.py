#!/usr/bin/env python3
"""区間別の画面OCR候補を時刻順に統合し、表示名を匿名化して保存する。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath

from anonymize_chat import hash_username
from ocr_youtube_overlay import timecode, video_info, write_timeline


REPO_ROOT = Path(__file__).resolve().parents[2]
TIMESTAMP = re.compile(r"^\[(\d{2}:\d{2}:\d{2}\.\d{3})\]")
EVENT_LINE = re.compile(r"^(\[\d{2}:\d{2}:\d{2}\.\d{3}\]\s+)(.*)$")
VIEWER_NAME_PATTERN = r"[\w@.()（）\-【】\[\]［］~+=$×・!！]+?(?:[ '][\w@.()（）\-【】\[\]［］~+=$×・!！]+?)*?"
VIEWER_NAME = re.compile(rf"^{VIEWER_NAME_PATTERN}$")
DIRECT_ADDRESS = re.compile(
    rf"^(?P<name>{VIEWER_NAME_PATTERN})\s*(?:さん|ちゃん)\s*(?:、|，|,)\s*")
DIRECT_ADDRESS_WITHOUT_HONORIFIC = re.compile(
    rf"^(?P<name>{VIEWER_NAME_PATTERN})(?:、|，|,)\s*"
    r"(?=了解|承知|こんにちは|こんばんは|ありがとう|おめでとう|もちろん|大丈夫|お疲れ|お久しぶり|はい)")
VIEWER_HONORIFIC = re.compile(
    rf"(?<!\w)(?P<name>{VIEWER_NAME_PATTERN})"
    r"(?<!ご主人)(?<!主人)様(?=[、，,！!]|のご希望)")
VIEWER_GREETING_PREFIX = re.compile(
    r"^(?:はじめまして|初めまして|こんばんは|こんにちは|はい|ありがとう|お久しぶりです)[、，,]\s*")
VIEWER_GREETING_HONORIFIC = re.compile(
    rf"(?P<name>{VIEWER_NAME_PATTERN})(?:さん|ちゃん)(?=[、，,。！？!?]|$)")
VIEWER_DIRECT_TEACHER_HONORIFIC = re.compile(
    rf"(?:^|[、，,])\s*(?P<name>{VIEWER_NAME_PATTERN})先生(?=[、，,。！？!?]|$)")
PAPA_VIEWER_NAME_PATTERN = (
    r"[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF"
    r"\uFF21-\uFF3A\uFF41-\uFF5A]"
    r"[A-Za-z0-9\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF"
    r"\uFF21-\uFF3A\uFF41-\uFF5A_@~.+\-']*")
VIEWER_PAPA_HONORIFIC = re.compile(
    rf"(?<!\w)(?P<name>{PAPA_VIEWER_NAME_PATTERN})\s*"
    r"(?=パパ(?:[、，,。！？!?]|[がはをにの]|$))")
VIEWER_QUOTED_HONORIFIC = re.compile(
    rf"[「『](?P<name>{VIEWER_NAME_PATTERN})[」』](?:さん|ちゃん)"
    r"(?=と呼|[、，,。！？!?]|$)")
VIEWER_REFERENCE_HONORIFIC = re.compile(
    rf"(?:[：:]|[「『])\s*[”\"「『]?(?P<name>{VIEWER_NAME_PATTERN})"
    r"(?:さん|ちゃん|先生|(?:ご)?主人様)(?=(?:から|と|の|が|は|へ|、|。|！|!|」|』|$))")
OCR_VIEWER_HANDLE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<name>[A-Za-z][A-Za-z0-9_~.+-]{2,}"
    r"(?:\s+[A-Za-z][A-Za-z0-9_~.+-]{2,})*)"
    r"(?=(?:(?:ご)?(?:主人(?:様|样|樣)|主(?:样|樣))|さん|ちゃん))")
OCR_VIEWER_AFTER_SELF = re.compile(
    r"(?:私[、，,]?|[、，,])\s*(?P<name>[A-Za-z][A-Za-z0-9_~+-]{2,}"
    r"(?:\s+[A-Za-z][A-Za-z0-9_~+-]{2,})*)(?=ご?$)")
OCR_VIEWER_NAME_WITH_HONORIFIC = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z0-9_~.+-]{2,}(?:\s+[A-Za-z][A-Za-z0-9_~.+-]{2,})*)"
    r"(?:ご)?(?:主人(?:样|樣)|主(?:样|樣))$")
ANONYMIZED_NAME_RESIDUE = re.compile(
    r"(?P<identifier>User_[0-9A-Fa-f]{8})(?!ご)[ぁ-ゖァ-ヺ一-鿿々〆ヶ]{1,2}"
    r"主人様")
MANUAL_VIEWER_ADDRESS_PREFIX = re.compile(
    r"^(?P<name>[^\s、，,。！？!?「」『』]{1,48}"
    r"(?:\s+[^\s、，,。！？!?「」『』]{1,48}){0,3}?)(?P<address>"
    r"ご主人様|主人様|パパ|さん|ちゃん|先生)"
    r"(?P<suffix>.*)$")
VIEWER_ADDRESS_TITLES = ("ご主人様", "主人様")
VIEWER_ADDRESS_FILLERS = ("大好きな", "大切な", "素敵な", "かわいい", "愛しい")
ENGLISH_HANDLE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]{2,}master(?![A-Za-z0-9_])")
NON_VIEWER_PREFIXES = {
    "[要確認]", "ご", "お客", "しずくは", "わたしは", "私は", "あなたは", "私たち", "わが", "我が",
    "皆", "みな",
    "本日は", "今日は", "今日も", "大切な", "大好きな", "素敵な", "かわいい", "愛しい", "これからも",
    "もちろん", "そうですね", "それでは", "あらら", "ありがとうございます",
}


def filter_speech_lines(lines: list[dict], config: dict) -> list[dict]:
    anchor_x_min, anchor_x_max = config["anchor_x"]
    row_ranges = config["anchor_rows_y"]
    min_height = config["min_box_height"]
    max_height = config["max_box_height"]

    def row_index(line: dict) -> int | None:
        box = line.get("box")
        if not box or len(box) != 4:
            return None
        top, bottom = box[1], box[3]
        height = bottom - top
        if not min_height <= height <= max_height:
            return None
        return next((index for index, (minimum, maximum) in enumerate(row_ranges)
                     if minimum <= top <= maximum), None)

    anchored_rows = {
        index for line in lines
        if (index := row_index(line)) is not None
        and anchor_x_min <= line["box"][0] <= anchor_x_max
    }
    grouped_rows = {index: [] for index in anchored_rows}
    for line in lines:
        index = row_index(line)
        if index in anchored_rows:
            grouped_rows[index].append(line)

    filtered = []
    for index in sorted(grouped_rows):
        row_lines = sorted(grouped_rows[index], key=lambda line: line["box"][0])
        if config.get("join_same_row") and row_lines:
            boxes = [line["box"] for line in row_lines]
            filtered.append({
                "text": "".join(line["text"] for line in row_lines),
                "score": min(line["score"] for line in row_lines),
                "box": [
                    min(box[0] for box in boxes),
                    min(box[1] for box in boxes),
                    max(box[2] for box in boxes),
                    max(box[3] for box in boxes),
                ],
            })
        else:
            filtered.extend(row_lines)
    return filtered


def redact_anonymized_name_residue(text: str) -> tuple[str, int]:
    return ANONYMIZED_NAME_RESIDUE.subn(
        lambda match: f"{match.group('identifier')} [要確認]", text)


def add_manual_uncertainty_annotations(text: str, entries: list[dict]) -> str:
    annotations: dict[int, list[tuple[str, bool, bool]]] = {}
    insertions: dict[int, str] = {}
    for entry in entries:
        timestamp_ms = entry["timestamp_ms"]
        frame = PurePosixPath(entry["frame"])
        redact = entry.get("redact", False)
        redact_viewer_name_prefix = entry.get("redact_viewer_name_prefix", False)
        insert_if_missing = entry.get("insert_if_missing", False)
        if timestamp_ms < 0 or frame.is_absolute() or ".." in frame.parts:
            raise ValueError(f"手動要確認注記の時刻または画像パスが不正です: {entry}")
        if (not isinstance(redact, bool) or not isinstance(redact_viewer_name_prefix, bool)
                or not isinstance(insert_if_missing, bool)):
            raise ValueError(f"手動要確認注記のredact、redact_viewer_name_prefix、"
                             f"insert_if_missingは真偽値で指定してください: {entry}")
        if insert_if_missing and not redact:
            raise ValueError("未認識フレームの挿入はredact=trueで指定してください。")
        frame_path = REPO_ROOT.joinpath(*frame.parts)
        if not frame_path.is_file():
            raise FileNotFoundError(frame_path)
        annotations.setdefault(timestamp_ms, []).append(
            (frame.as_posix(), redact, redact_viewer_name_prefix))
        if insert_if_missing:
            insertions[timestamp_ms] = frame.as_posix()

    found = set()
    lines = text.splitlines()
    annotated_lines = []
    line_index = 0
    while line_index < len(lines):
        line = lines[line_index]
        event = EVENT_LINE.match(line)
        if not event:
            annotated_lines.append(line)
            line_index += 1
            continue

        timestamp = TIMESTAMP.match(line).group(1)
        hours, minutes, seconds = timestamp.split(":")
        whole_seconds, milliseconds = seconds.split(".")
        timestamp_ms = ((int(hours) * 60 + int(minutes)) * 60 + int(whole_seconds)) * 1000
        timestamp_ms += int(milliseconds)
        event_annotations = annotations.get(timestamp_ms, [])
        if not event_annotations:
            annotated_lines.append(line)
            line_index += 1
            continue

        found.add(timestamp_ms)
        if any(redact for _, redact, _ in event_annotations):
            line = event.group(1) + "[要確認]"
            for frame, _, _ in event_annotations:
                annotation = f"[要確認: {frame}]"
                if annotation not in line:
                    line += f" {annotation}"
            annotated_lines.append(line)
            line_index += 1
            while line_index < len(lines) and not EVENT_LINE.match(lines[line_index]):
                line_index += 1
            if line_index < len(lines) and annotated_lines[-1] != "":
                annotated_lines.append("")
            continue

        for frame, _, _ in event_annotations:
            annotation = f"[要確認: {frame}]"
            if annotation not in line:
                line += f" {annotation}"
        annotated_lines.append(line)
        line_index += 1
        if any(prefix for _, _, prefix in event_annotations):
            redacted_prefix = False
            while (line_index < len(lines) and lines[line_index]
                   and not EVENT_LINE.match(lines[line_index])):
                continuation = lines[line_index]
                match = MANUAL_VIEWER_ADDRESS_PREFIX.match(continuation)
                if match:
                    continuation = ("[要確認]" + match.group("address")
                                    + match.group("suffix"))
                    redacted_prefix = True
                annotated_lines.append(continuation)
                line_index += 1
            if not redacted_prefix:
                raise ValueError(f"敬称前の表示名を伏字にできません: {timestamp}")

    missing = set(annotations) - found
    unhandled = missing - insertions.keys()
    if unhandled:
        raise ValueError(f"手動要確認注記の時刻が候補本文にありません: {sorted(unhandled)}")
    if missing:
        inserted = sorted((timestamp, insertions[timestamp]) for timestamp in missing)
        inserted_index = 0
        ordered_lines = []
        for line in annotated_lines:
            event = EVENT_LINE.match(line)
            if event:
                timestamp = TIMESTAMP.match(line).group(1)
                hours, minutes, seconds = timestamp.split(":")
                whole_seconds, milliseconds = seconds.split(".")
                event_ms = ((int(hours) * 60 + int(minutes)) * 60
                            + int(whole_seconds)) * 1000 + int(milliseconds)
                while inserted_index < len(inserted) and inserted[inserted_index][0] < event_ms:
                    missing_ms, frame = inserted[inserted_index]
                    if ordered_lines and ordered_lines[-1] != "":
                        ordered_lines.append("")
                    ordered_lines.append(
                        f"[{timecode(missing_ms)}] [要確認] [要確認: {frame}]"
                    )
                    ordered_lines.append("")
                    inserted_index += 1
            ordered_lines.append(line)
        while inserted_index < len(inserted):
            missing_ms, frame = inserted[inserted_index]
            if ordered_lines and ordered_lines[-1] != "":
                ordered_lines.append("")
            ordered_lines.append(f"[{timecode(missing_ms)}] [要確認] [要確認: {frame}]")
            ordered_lines.append("")
            inserted_index += 1
        annotated_lines = ordered_lines
    result = "\n".join(annotated_lines)
    return result + ("\n" if text.endswith("\n") else "")


def merge_manifests(workdir: Path, parts: list[dict], manifest: Path, frame_prefix: str,
                    speech_line_filter: dict | None = None) -> int:
    if not parts:
        raise ValueError("統合する区間がありません。")
    if manifest.exists():
        raise FileExistsError(manifest)

    expected_start = parts[0]["start_ms"]
    previous_pts = -1
    written = 0
    prefix = PurePosixPath(frame_prefix)
    with manifest.open("x", encoding="utf-8", newline="\n") as target:
        for part_index, part in enumerate(parts):
            if part.get("status") != "complete":
                raise ValueError(f"未完了区間は統合できません: {part.get('name')}")
            start_ms, end_ms = part["start_ms"], part["end_ms"]
            if start_ms != expected_start or not start_ms < end_ms:
                raise ValueError("区間の開始・終了に隙間または重複があります。")
            part_name = part["name"]
            source = workdir / part_name / "frames.jsonl"
            if not source.is_file():
                raise FileNotFoundError(source)
            with source.open(encoding="utf-8") as records:
                for line in records:
                    record = json.loads(line)
                    pts_ms = record["pts_ms"]
                    if not start_ms <= pts_ms < end_ms or pts_ms < previous_pts:
                        raise ValueError(f"区間外または時刻順でないフレームです: {part_name} {pts_ms}")
                    if speech_line_filter:
                        record["lines"] = filter_speech_lines(
                            record.get("lines", []), speech_line_filter)
                    frame = PurePosixPath(record["frame"])
                    if frame.is_absolute() or ".." in frame.parts:
                        raise ValueError(f"フレーム参照が相対パスではありません: {record['frame']}")
                    record["display"] = (part_index + 1) * 1_000_000 + int(record["display"])
                    record["frame"] = (prefix / part_name / frame).as_posix()
                    target.write(json.dumps(record, ensure_ascii=False) + "\n")
                    previous_pts = pts_ms
                    written += 1
            expected_start = end_ms
    return written


def anonymize_viewer_names(text: str, hash_name=hash_username) -> tuple[str, int, int]:
    aliases: dict[str, str] = {}
    ocr_after_self_names = set()
    papa_address_names = set()
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        event = EVENT_LINE.match(lines[index])
        if not event:
            index += 1
            continue
        end = index + 1
        while end < len(lines) and not EVENT_LINE.match(lines[end]):
            end += 1
        body_lines = [event.group(2), *lines[index + 1:end]]
        for raw_body in body_lines:
            body = re.sub(r"\s+\[要確認:.*\]\s*$", "", raw_body)
            direct_address = DIRECT_ADDRESS.match(body)
            quoted_honorific = VIEWER_QUOTED_HONORIFIC.search(body)
            after_self_names = {
                match.group("name").strip()
                for match in OCR_VIEWER_AFTER_SELF.finditer(body)
            }
            papa_names = {
                match.group("name").strip()
                for match in VIEWER_PAPA_HONORIFIC.finditer(body)
            }
            ocr_after_self_names.update(after_self_names)
            papa_address_names.update(papa_names)
            for name in viewer_name_candidates(body):
                strong_single_name = (
                    direct_address is not None
                    and direct_address.group("name").strip() == name
                ) or name in viewer_greeting_names(body) or (
                    quoted_honorific is not None
                    and quoted_honorific.group("name").strip() == name
                ) or name in after_self_names or name in papa_names
                if (not is_non_viewer_prefix(name)
                        and (not is_ambiguous_single_name(name) or strong_single_name)
                        and not (name.startswith("User_") and len(name) == 13)):
                    anonymized = hash_name(name)
                    if anonymized != name:
                        aliases[name] = anonymized
        index = end

    english_handles = set(ENGLISH_HANDLE.findall(text))
    for name in english_handles:
        if name not in aliases and not (name.startswith("User_") and len(name) == 13):
            anonymized = hash_name(name)
            if anonymized != name:
                aliases[name] = anonymized

    substitutions = []
    address_context = (
        r"(?=\s*(?:(?:ご)?主人様|様|(?:」|』)?さん|(?:」|』)?ちゃん|"
        r"(?:」|』)?先生|パパ)|"
        r"[、，,]\s*(?:了解|承知|こんにちは|こんばんは|ありがとう|おめでとう|もちろん|大丈夫|お疲れ|お久しぶり|はい))")
    for name, anonymized in sorted(aliases.items(), key=lambda item: len(item[0]), reverse=True):
        replace_unqualified = name in english_handles or (
            len(name) >= 4 and name not in papa_address_names)
        if name in ocr_after_self_names:
            after_self_pattern = re.compile(
                rf"((?:私[、，,]?|[、，,])\s*){re.escape(name)}(?=ご?$)")
            substitutions.append((after_self_pattern, anonymized, True))
        if re.fullmatch(r"[A-Za-z0-9_~.+\- ]+", name):
            suffix = "" if replace_unqualified else rf"\s*{address_context}"
            pattern = re.compile(
                rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_]){suffix}")
        else:
            filler_boundary = "|".join(
                rf"(?<={re.escape(filler)})" for filler in VIEWER_ADDRESS_FILLERS)
            suffix = "" if replace_unqualified else rf"\s*{address_context}"
            pattern = re.compile(
                rf"(?:(?<!\w)|{filler_boundary}){re.escape(name)}"
                rf"{suffix}")
        substitutions.append((pattern, anonymized, False))

    replaced_text = []
    replacements = 0
    inside_event = False
    for line in text.splitlines(keepends=True):
        line_body = line.rstrip("\r\n")
        line_ending = line[len(line_body):]
        event = EVENT_LINE.match(line_body)
        if event:
            prefix = event.group(1)
            body = event.group(2)
            inside_event = True
        elif inside_event and line_body:
            prefix = ""
            body = line_body
        else:
            if not line_body:
                inside_event = False
            replaced_text.append(line)
            continue
        annotation = re.search(r"\s+\[要確認:.*\]\s*$", body)
        if annotation:
            annotation_text = body[annotation.start():]
            body = body[:annotation.start()]
        else:
            annotation_text = ""
        for pattern, anonymized, keep_prefix in substitutions:
            if keep_prefix:
                body, count = pattern.subn(lambda match: match.group(1) + anonymized, body)
            else:
                body, count = pattern.subn(lambda _: anonymized, body)
            replacements += count
        replaced_text.append(prefix + body + annotation_text + line_ending)
    text = "".join(replaced_text)
    text, residue_count = redact_anonymized_name_residue(text)
    replacements += residue_count

    lines = text.splitlines()
    index = 0
    while index < len(lines):
        event = EVENT_LINE.match(lines[index])
        if not event:
            index += 1
            continue
        end = index + 1
        while end < len(lines) and not EVENT_LINE.match(lines[end]):
            end += 1
        body_lines = [event.group(2), *lines[index + 1:end]]
        for raw_body in body_lines:
            body = re.sub(r"\s+\[要確認:.*\]\s*$", "", raw_body)
            for name in viewer_name_candidates(body):
                if (not is_non_viewer_prefix(name) and not is_ambiguous_single_name(name)
                        and not (name.startswith("User_") and len(name) == 13)):
                    if hash_name(name) != name:
                        fingerprint = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
                        raise ValueError(f"未匿名化表示名が {event.group(1).strip()} に残存 "
                                         f"(length={len(name)}, fingerprint={fingerprint})")
        index = end
    for name in ENGLISH_HANDLE.findall(text):
        if hash_name(name) != name:
            fingerprint = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
            raise ValueError(f"未匿名化英字表示名が残存 (fingerprint={fingerprint})")
    return text, len(aliases), replacements


def exclude_exact_bodies(text: str, excluded_bodies: set[str]) -> tuple[str, int]:
    return exclude_regex_bodies(text, [re.escape(body) for body in excluded_bodies])


def exclude_regex_bodies(text: str, excluded_patterns: list[str]) -> tuple[str, int]:
    patterns = [re.compile(pattern) for pattern in excluded_patterns]
    if not patterns:
        return text, 0

    lines = text.splitlines(keepends=True)
    kept_lines = []
    excluded_count = 0
    index = 0
    while index < len(lines):
        event = EVENT_LINE.match(lines[index].rstrip("\r\n"))
        if not event:
            kept_lines.append(lines[index])
            index += 1
            continue

        end = index + 1
        while end < len(lines):
            continuation = lines[end].rstrip("\r\n")
            if not continuation or EVENT_LINE.match(continuation):
                break
            end += 1
        block = lines[index:end]
        body = "\n".join([event.group(2), *(line.rstrip("\r\n") for line in block[1:])])
        body = re.sub(r"\s+\[要確認:.*\]\s*$", "", body).strip()
        if any(pattern.fullmatch(body) for pattern in patterns):
            excluded_count += 1
        else:
            kept_lines.extend(block)
        index = end
    return "".join(kept_lines), excluded_count


def exclude_exact_events(text: str, excluded_events: list[dict]) -> tuple[str, int]:
    excluded = {
        (item["timestamp_ms"], item["text"])
        for item in excluded_events
    }
    found = set()
    kept_lines = []
    for line in text.splitlines(keepends=True):
        event = EVENT_LINE.match(line.rstrip("\r\n"))
        if event:
            timestamp = TIMESTAMP.match(line).group(1)
            hours, minutes, seconds = timestamp.split(":")
            whole_seconds, milliseconds = seconds.split(".")
            timestamp_ms = ((int(hours) * 60 + int(minutes)) * 60
                            + int(whole_seconds)) * 1000 + int(milliseconds)
            body = re.sub(r"\s+\[要確認:.*\]\s*$", "", event.group(2)).strip()
            key = (timestamp_ms, body)
            if key in excluded:
                found.add(key)
                continue
        kept_lines.append(line)
    missing = excluded - found
    if missing:
        raise ValueError(f"時刻・本文が一致する除外対象が候補本文にありません: {sorted(missing)}")
    return "".join(kept_lines), len(found)


def exclude_time_ranges(text: str, excluded_ranges: list[dict]) -> tuple[str, int]:
    ranges = []
    for item in excluded_ranges:
        start_ms = item["start_ms"]
        end_ms = item["end_ms"]
        if (not isinstance(start_ms, int) or isinstance(start_ms, bool)
                or not isinstance(end_ms, int) or isinstance(end_ms, bool)
                or start_ms >= end_ms):
            raise ValueError(f"無効な除外時間範囲: {item}")
        ranges.append((start_ms, end_ms))
    if not ranges:
        return text, 0

    kept_lines = []
    excluded_count = 0
    for line in text.splitlines(keepends=True):
        if EVENT_LINE.match(line.rstrip("\r\n")):
            timestamp = TIMESTAMP.match(line).group(1)
            hours, minutes, seconds = timestamp.split(":")
            whole_seconds, milliseconds = seconds.split(".")
            timestamp_ms = ((int(hours) * 60 + int(minutes)) * 60
                            + int(whole_seconds)) * 1000 + int(milliseconds)
            if any(start_ms <= timestamp_ms < end_ms for start_ms, end_ms in ranges):
                excluded_count += 1
                continue
        kept_lines.append(line)
    return "".join(kept_lines), excluded_count


def is_non_viewer_prefix(name: str) -> bool:
    return any(name.startswith(prefix) for prefix in NON_VIEWER_PREFIXES)


def is_ambiguous_single_name(name: str) -> bool:
    return ((len(name) == 1 and not name.isascii())
            or (name.isascii() and not any(character.isalnum() for character in name)))


def viewer_greeting_names(body: str) -> list[str]:
    greeting = VIEWER_GREETING_PREFIX.match(body)
    if not greeting:
        return []
    names = []
    position = greeting.end()
    while greeting_honorific := VIEWER_GREETING_HONORIFIC.match(body, position):
        names.append(greeting_honorific.group("name").strip())
        position = greeting_honorific.end()
        separator = re.match(r"\s*[、，,]\s*", body[position:])
        if not separator:
            break
        position += separator.end()
    return names


def viewer_name_prefix(body: str) -> str | None:
    greeting_names = viewer_greeting_names(body)
    if greeting_names:
        name = greeting_names[0]
    else:
        honorific = VIEWER_HONORIFIC.search(body)
        if (honorific and honorific.start() == 0
                and body[honorific.end():].startswith("のご希望")):
            honorific = None
        if honorific:
            name = honorific.group("name").strip()
        else:
            positions = [position for title in VIEWER_ADDRESS_TITLES
                         if (position := body.find(title)) >= 0]
            if positions:
                position = min(positions)
                title = next(title for title in VIEWER_ADDRESS_TITLES
                             if body.find(title) == position)
                prefix = body[:position].strip()
                if any(delimiter in prefix for delimiter in ("、", "，", ",", "。", "！", "!", "？", "?")):
                    name = re.split(r"[、，,。！？!?]", prefix)[-1].strip()
                else:
                    suffix = body[position + len(title):]
                    if not (suffix.startswith(("、", "，", ",", "！", "!"))
                            or re.search(r"[A-Za-z0-9_【】\[\]［］]", prefix)
                            or (len(prefix) <= 8 and not is_non_viewer_prefix(prefix)
                                and re.match(r"[ァ-ヶー]", suffix))):
                        return None
                    name = prefix
            else:
                match = (DIRECT_ADDRESS.match(body)
                         or DIRECT_ADDRESS_WITHOUT_HONORIFIC.match(body))
                if not match:
                    return None
                name = match.group("name").strip()
                ocr_honorific = OCR_VIEWER_NAME_WITH_HONORIFIC.fullmatch(name)
                if ocr_honorific:
                    name = ocr_honorific.group("name")
    for filler in VIEWER_ADDRESS_FILLERS:
        if name.startswith(filler) and len(name) > len(filler):
            remainder = name[len(filler):].strip()
            if VIEWER_NAME.fullmatch(remainder):
                name = remainder
                break
    if not name or not VIEWER_NAME.fullmatch(name):
        return None
    return name


def viewer_name_candidates(body: str) -> set[str]:
    names = set(viewer_greeting_names(body))
    names.update(match.group("name").strip()
                 for match in VIEWER_DIRECT_TEACHER_HONORIFIC.finditer(body))
    names.update(match.group("name") for match in VIEWER_PAPA_HONORIFIC.finditer(body))
    names.update(match.group("name") for match in VIEWER_QUOTED_HONORIFIC.finditer(body))
    names.update(match.group("name").strip()
                 for match in VIEWER_REFERENCE_HONORIFIC.finditer(body))
    name = viewer_name_prefix(body)
    if name:
        names.add(name)
    names.update(match.group("name") for match in OCR_VIEWER_HANDLE.finditer(body))
    names.update(match.group("name") for match in OCR_VIEWER_AFTER_SELF.finditer(body))
    return names


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pixel_compare_frame(source: Path, saved_crop: Path, pts_ms: int, crop: list[int]) -> dict:
    import cv2
    import numpy as np

    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        raise RuntimeError(f"動画を開けません: {source}")
    try:
        capture.set(cv2.CAP_PROP_POS_MSEC, pts_ms)
        success, frame = capture.read()
    finally:
        capture.release()
    if not success:
        raise RuntimeError(f"フレームを読み込めません: {pts_ms}ms")
    x, y, width, height = crop
    expected = frame[y:y + height, x:x + width]
    actual = cv2.imread(str(saved_crop), cv2.IMREAD_COLOR)
    if actual is None or actual.shape != expected.shape:
        raise ValueError(f"保存cropの寸法が一致しません: {saved_crop}")
    differences = cv2.absdiff(expected, actual)
    return {
        "identical": bool(np.array_equal(expected, actual)),
        "max_abs_difference": int(differences.max(initial=0)),
        "shape": list(actual.shape),
    }


def make_candidate(workdir: Path, rebuild: bool = False) -> dict:
    parts_data_path = workdir / "parts.json"
    parts_data = json.loads(parts_data_path.read_text(encoding="utf-8"))
    parts = parts_data["parts"]
    frame_prefix = workdir.resolve().relative_to(REPO_ROOT).as_posix()
    manifest = workdir / "merged.frames.jsonl"
    raw_candidate = workdir / "merged_candidate.screen-ocr.txt"
    safe_candidate = workdir / "merged_candidate.anonymized.screen-ocr.txt"
    summary_path = workdir / "merge_summary.json"
    if safe_candidate.exists() != summary_path.exists():
        raise FileExistsError("匿名化の途中ファイルが残っています。上書きせず状態を確認してください。")
    if safe_candidate.is_file() and summary_path.is_file() and not rebuild:
        return json.loads(summary_path.read_text(encoding="utf-8"))
    if rebuild:
        archive_index = 1
        while True:
            suffix = ".superseded" if archive_index == 1 else f".superseded_{archive_index}"
            archived_paths = {
                manifest: workdir / f"merged.frames{suffix}.jsonl",
                raw_candidate: workdir / f"merged_candidate.screen-ocr{suffix}.txt",
                safe_candidate: workdir / f"merged_candidate.anonymized.screen-ocr{suffix}.txt",
                summary_path: workdir / f"merge_summary{suffix}.json",
            }
            if not any(path.exists() for path in archived_paths.values()):
                break
            archive_index += 1
        for source, destination in archived_paths.items():
            if source.exists():
                source.replace(destination)
    if not manifest.exists() and not raw_candidate.exists():
        record_count = merge_manifests(
            workdir, parts, manifest, frame_prefix,
            parts_data.get("speech_line_filter"))
        entry_count = write_timeline(manifest, raw_candidate, parts_data["video_id"],
                                     parts_data["min_score"], include_frame_path=True,
                                     recognition_language=parts_data["recognition_language"])
    elif manifest.is_file():
        with manifest.open(encoding="utf-8") as records:
            record_count = sum(1 for _ in records)
        if raw_candidate.exists():
            if not raw_candidate.is_file():
                raise FileExistsError(raw_candidate)
            entry_count = sum(1 for line in raw_candidate.read_text(encoding="utf-8").splitlines()
                              if TIMESTAMP.match(line))
        else:
            entry_count = write_timeline(manifest, raw_candidate, parts_data["video_id"],
                                         parts_data["min_score"], include_frame_path=True,
                                         recognition_language=parts_data["recognition_language"])
    else:
        raise FileExistsError("統合の途中ファイルが残っています。上書きせず状態を確認してください。")
    raw_text = raw_candidate.read_text(encoding="utf-8")
    filtered_text, excluded_entries = exclude_exact_bodies(
        raw_text, set(parts_data.get("exclude_exact_text", [])))
    filtered_text, excluded_regex_count = exclude_regex_bodies(
        filtered_text, parts_data.get("exclude_regex", []))
    excluded_entries += excluded_regex_count
    filtered_text, excluded_range_count = exclude_time_ranges(
        filtered_text, parts_data.get("exclude_time_ranges", []))
    excluded_entries += excluded_range_count
    filtered_text, excluded_event_count = exclude_exact_events(
        filtered_text, parts_data.get("exclude_exact_events", []))
    excluded_entries += excluded_event_count
    filtered_text = add_manual_uncertainty_annotations(
        filtered_text, parts_data.get("manual_uncertain_entries", []))
    safe_text, anonymized_aliases, replaced_occurrences = anonymize_viewer_names(filtered_text)
    with safe_candidate.open("x", encoding="utf-8", newline="\n") as target:
        target.write(safe_text)

    candidate_entries = sum(1 for line in safe_text.splitlines() if TIMESTAMP.match(line))
    uncertain = sum("[要確認:" in line or "[要確認]" in line
                    for line in safe_text.splitlines())
    result = {
        "video_id": parts_data["video_id"],
        "merged_records": record_count,
        "raw_entries": entry_count,
        "excluded_entries": excluded_entries,
        "candidate_entries": candidate_entries,
        "anonymized_alias_count": anonymized_aliases,
        "anonymized_occurrences": replaced_occurrences,
        "uncertain_entries": uncertain,
        "candidate_sha256": sha256(safe_candidate),
    }
    with summary_path.open("x", encoding="utf-8", newline="\n") as target:
        json.dump(result, target, ensure_ascii=False, indent=2)
        target.write("\n")
    return result


def publish_candidate(workdir: Path, output: Path, reviewed_frames: list[str],
                      replace_existing: bool = False) -> dict:
    output = output.resolve()
    if not output.is_relative_to(REPO_ROOT):
        raise ValueError("公開先はリポジトリ内に指定してください。")
    if not output.parent.is_dir():
        raise FileNotFoundError(output.parent)
    data = json.loads((workdir / "parts.json").read_text(encoding="utf-8"))
    verification_path = workdir / "verification.json"
    archived_output = archived_verification = None
    if output.exists():
        if not replace_existing:
            raise FileExistsError(f"既存ログを上書きしません: {output}")
        if not verification_path.is_file():
            raise FileNotFoundError("既存ログの検証記録がないため安全に差し替えできません。")
        previous_verification = json.loads(verification_path.read_text(encoding="utf-8"))
        expected_path = output.relative_to(REPO_ROOT).as_posix()
        if (previous_verification.get("video_id") != data["video_id"]
                or previous_verification.get("output", {}).get("path") != expected_path):
            raise ValueError("既存ログの動画IDまたは保存先が検証記録と一致しません。")
        previous_hash = previous_verification.get("output", {}).get("sha256")
        if not previous_hash or sha256(output) != previous_hash:
            raise ValueError("既存ログのSHA-256が検証記録と一致しません。差し替えを中止します。")
        archive_index = 1
        while True:
            suffix = ".superseded" if archive_index == 1 else f".superseded_{archive_index}"
            archived_output = workdir / f"published{suffix}.screen-ocr.txt"
            archived_verification = workdir / f"verification{suffix}.json"
            if not archived_output.exists() and not archived_verification.exists():
                break
            archive_index += 1
    elif verification_path.exists():
        raise FileExistsError("既存の検証記録があり、保存本文がありません。上書きしません。")
    safe_candidate = workdir / "merged_candidate.anonymized.screen-ocr.txt"
    summary = json.loads((workdir / "merge_summary.json").read_text(encoding="utf-8"))
    candidate_text = safe_candidate.read_text(encoding="utf-8")
    timestamps = [TIMESTAMP.match(line).group(1) for line in candidate_text.splitlines() if TIMESTAMP.match(line)]
    if not timestamps or timestamps != sorted(timestamps):
        raise ValueError("統合候補の時刻が空、または時刻順ではありません。")

    parts = data["parts"]
    layout_path = REPO_ROOT / data["layout"]
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    region = layout["regions"][0]
    range_start_ms = max(parts[0]["start_ms"], region.get("start_ms", parts[0]["start_ms"]))
    range_end_ms = min(parts[-1]["end_ms"], region.get("end_ms", parts[-1]["end_ms"]))
    if range_start_ms >= range_end_ms:
        raise ValueError("区間とレイアウトの有効範囲が重なっていません。")
    source_relative_path = Path(data.get("source_path", "source.mkv"))
    if source_relative_path.is_absolute() or ".." in source_relative_path.parts:
        raise ValueError("映像ソースのパスは作業フォルダー内の相対パスで指定してください。")
    resolved_workdir = workdir.resolve()
    source = (resolved_workdir / source_relative_path).resolve()
    if not source.is_relative_to(resolved_workdir):
        raise ValueError("映像ソースが作業フォルダーの外を指しています。")
    width, height, duration_ms = video_info(source)
    source_stat = source.stat()
    expected_output_hash = hashlib.sha256(candidate_text.encode("utf-8")).hexdigest()
    review_checks = []
    for item in reviewed_frames:
        pts_text, relative_path = item.split("=", 1)
        pts_ms = int(pts_text)
        frame_path = REPO_ROOT / relative_path
        comparison = pixel_compare_frame(source, frame_path, pts_ms, layout["regions"][0]["crop"])
        if not comparison["identical"]:
            raise ValueError(f"元動画とのcrop画素比較に失敗しました: {relative_path}")
        review_checks.append({"pts_ms": pts_ms, "frame": Path(relative_path).as_posix(), **comparison})

    temp_output = output.with_name(output.name + ".tmp")
    temp_verification = verification_path.with_name(verification_path.name + ".tmp")
    if temp_output.exists() or temp_verification.exists():
        raise FileExistsError("公開用の一時ファイルが残っています。上書きしません。")
    with temp_output.open("x", encoding="utf-8", newline="\n") as target:
        target.write(candidate_text)
    output_hash = sha256(temp_output)
    if output_hash != expected_output_hash:
        temp_output.unlink()
        raise ValueError("公開本文と検証済み候補のSHA-256が一致しません。")
    verification = {
        "video_id": data["video_id"],
        "source_url": f"https://www.youtube.com/watch?v={data['video_id']}",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "path": source.relative_to(REPO_ROOT).as_posix(),
            "acquired_at": data.get("source_acquired_at", "不明（取得時刻の記録なし）"),
            "filesystem_modified_at": datetime.fromtimestamp(source_stat.st_mtime).astimezone().isoformat(timespec="seconds"),
            "sha256": sha256(source),
            "size_bytes": source_stat.st_size,
            "resolution": [width, height],
            "duration_ms": duration_ms,
        },
        "processing": {
            "range_ms": [range_start_ms, range_end_ms],
            "range_end_exclusive": True,
            "layout": data["layout"],
            "crop": layout["regions"][0]["crop"],
            "mode": layout["regions"][0]["mode"],
            "dark_on_light": layout["regions"][0]["dark_on_light"],
            "group_dark_ink": layout["regions"][0]["group_dark_ink"],
            "white_panel_min_ratio": layout["regions"][0].get("white_panel_min_ratio"),
            "recognition_language": data["recognition_language"],
            "detector": "ch_PP-OCRv4_det_mobile.onnx",
            "recognizer": ("japan_PP-OCRv4_rec_mobile.onnx"
                           if data["recognition_language"] == "japan"
                           else "ch_PP-OCRv5_rec_mobile.onnx"),
            "runtime": "ONNX Runtime CPU",
            "fps": data.get("fps", parts[0]["fps"]),
            "change_pixels": data["change_pixels"],
            "min_score": data["min_score"],
            "cache_dir": "outputs/shizuku-screen-ocr/models",
            "exclude_exact_text": data.get("exclude_exact_text", []),
            "exclude_regex": data.get("exclude_regex", []),
            "exclude_time_ranges": data.get("exclude_time_ranges", []),
            "exclude_exact_events": data.get("exclude_exact_events", []),
            "speech_line_filter": data.get("speech_line_filter"),
            "manual_uncertain_entries": data.get("manual_uncertain_entries", []),
            "parts": data["parts"],
            "sampled_frames": sum(part["sampled"] for part in data["parts"]),
            "ocr_frames": sum(part["ocr_frames"] for part in data["parts"]),
            "raw_entries_before_boundary_dedup": sum(part["timeline_entries"] for part in data["parts"]),
            "merged_entries": summary["raw_entries"],
            "excluded_entries": summary.get("excluded_entries", 0),
            "published_entries": summary.get("candidate_entries", summary["raw_entries"]),
            "anonymized_alias_count": summary["anonymized_alias_count"],
            "anonymized_occurrences": summary["anonymized_occurrences"],
            "uncertain_entries": summary["uncertain_entries"],
        },
        "frame_checks": {
            "method": "別デコーダで同一時刻の元動画をcropし、指定した全フレームで保存cropと画素比較",
            "frames": review_checks,
            "whole_transcript_manual_reviewed": False,
        },
        "output": {
            "path": output.resolve().relative_to(REPO_ROOT).as_posix(),
            "sha256": output_hash,
        },
        "notes": [
            "画面OCRのAI生成候補で、全本文の人手確認は未実施。低信頼・読み揺れは [要確認] を保持。",
            "表示名は既存 hash_username 方式で匿名化し、対応表は保存していない。",
            *data.get("notes", []),
        ],
    }
    try:
        with temp_verification.open("x", encoding="utf-8", newline="\n") as target:
            json.dump(verification, target, ensure_ascii=False, indent=2)
            target.write("\n")
        if archived_output is not None:
            output.replace(archived_output)
            try:
                verification_path.replace(archived_verification)
            except Exception:
                archived_output.replace(output)
                raise
        try:
            temp_output.replace(output)
            temp_verification.replace(verification_path)
        except Exception:
            if output.exists():
                output.unlink()
            if verification_path.exists():
                verification_path.unlink()
            if archived_output is not None:
                archived_output.replace(output)
                archived_verification.replace(verification_path)
            raise
    except Exception:
        if temp_output.exists():
            temp_output.unlink()
        if temp_verification.exists():
            temp_verification.unlink()
        raise
    return verification


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--publish", action="store_true", help="parts.jsonに記録された新規ログ先へ保存")
    parser.add_argument("--publish-to", type=Path)
    parser.add_argument("--replace-published", action="store_true",
                        help="検証記録と本文ハッシュが一致する既存ログを退避して差し替え")
    parser.add_argument("--rebuild-candidate", action="store_true",
                        help="旧候補を退避し、匿名化候補を再生成")
    parser.add_argument("--reviewed-frame", action="append", default=[],
                        help="画素比較するフレームを pts_ms=リポジトリ相対PNGパス で指定")
    args = parser.parse_args()
    workdir = args.workdir.resolve()
    if not workdir.is_relative_to(REPO_ROOT):
        raise ValueError("作業フォルダーはリポジトリ内に指定してください。")
    if args.publish and args.publish_to is not None:
        raise ValueError("--publish と --publish-to は同時に指定できません。")
    if args.replace_published and not (args.publish or args.publish_to is not None):
        raise ValueError("--replace-published は公開指定と同時に使ってください。")
    if args.rebuild_candidate and (args.publish or args.publish_to is not None or args.replace_published):
        raise ValueError("候補再生成と公開指定は同時に使えません。")
    if args.publish:
        parts_data = json.loads((workdir / "parts.json").read_text(encoding="utf-8"))
        output = REPO_ROOT / parts_data["publish_to"]
    elif args.publish_to is not None:
        output = args.publish_to
    else:
        result = make_candidate(workdir, rebuild=args.rebuild_candidate)
        print(json.dumps(result, ensure_ascii=True))
        print(workdir / "merged_candidate.anonymized.screen-ocr.txt")
        return
    if len(args.reviewed_frame) < 3:
        raise ValueError("冒頭・中盤・終盤の3フレーム以上を指定してください。")
    result = publish_candidate(workdir, output, args.reviewed_frame,
                               replace_existing=args.replace_published)
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()