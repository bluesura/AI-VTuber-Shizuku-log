#!/usr/bin/env python3
"""投稿前の目次1案を標準入力から検査する。ファイルへの保存や通信は行わない。"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

from build_timeline import fmt, to_sec


TIME = re.compile(r"(?<![\d:])[-−]?\d+(?:[:：]\d+)+(?![\d:])")
VALID_TIME = re.compile(r"(?:\d{1,3}:)?[0-5]\d:[0-5]\d", re.ASCII)
RANGE = re.compile(r"[\]〕»]?\s*[〜～~–—-]\s*[\[〔«]?")
GROUP = re.compile(r"【[^】]+】")


def read_duration(info: Path) -> int | None:
    with info.open(encoding="utf-8-sig") as source:
        for line in source:
            if line.startswith("【説明】"):
                break
            match = re.fullmatch(r"再生時間\s*[:：]\s*\[?([\d:]+)\]?", line.strip())
            if match and VALID_TIME.fullmatch(match[1]):
                return to_sec(match[1])
    return None


def check_times(text: str, duration: int | None, grouped: bool) -> list[str]:
    errors = []
    starts = {}
    previous = None
    for number, line in enumerate(text.splitlines(), 1):
        if grouped and GROUP.fullmatch(line.strip()):
            previous = None
        interval_start = None
        for match in TIME.finditer(line):
            stamp = match[0]
            if not VALID_TIME.fullmatch(stamp):
                errors.append(f"{number}行目: 時刻の書式を確認 {stamp}")
                interval_start = None
                continue
            seconds = to_sec(stamp)
            # 連続した区間の境界は「前の終了＝次の開始」でよい。
            is_end = interval_start is not None and bool(
                RANGE.fullmatch(line[interval_start.end():match.start()])
            )
            if duration is not None and (seconds > duration or (seconds == duration and not is_end)):
                errors.append(f"{number}行目: 動画尺 {fmt(duration)} の範囲外 {stamp}")
            if is_end:
                if seconds <= to_sec(interval_start[0]):
                    errors.append(f"{number}行目: 区間の前後を確認 {interval_start[0]}〜{stamp}")
                interval_start = None
                continue
            if seconds in starts:
                errors.append(f"{number}行目: {starts[seconds]}行目と開始時刻が重複 {stamp}")
            if previous is not None and seconds < previous:
                errors.append(f"{number}行目: 時刻が逆行 {fmt(previous)} → {stamp}")
            starts.setdefault(seconds, number)
            previous = seconds
            interval_start = match
    if not starts:
        errors.append("有効な開始時刻がありません。")
    return errors


def mobile_preview(text: str, width: int) -> list[str]:
    """文字幅から表示行を概算する。全角は2桁、結合文字は0桁とする。"""
    rows = []
    for line in text.splitlines():
        row = ""
        used = 0
        for char in line:
            size = 2 if unicodedata.east_asian_width(char) in "WF" else 1
            if unicodedata.category(char) in {"Mn", "Me", "Cf"}:
                size = 0
            if used + size > width:
                rows.append(row)
                row = ""
                used = 0
            row += char
            used += size
        rows.append(row)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    length = parser.add_mutually_exclusive_group()
    length.add_argument("--info", type=Path, help="対象動画の .info.txt")
    length.add_argument("--duration", help="動画尺 MM:SS または H:MM:SS")
    parser.add_argument("--grouped", action="store_true", help="【見出し】だけの行で時系列の検査を区切る")
    parser.add_argument("--preview", type=int, metavar="幅", help="半角換算の桁数で折り返しを試す（例 40）")
    args = parser.parse_args()
    if args.preview is not None and args.preview < 2:
        parser.error("プレビュー幅は2以上を指定してください。")
    duration = None
    if args.duration:
        if not VALID_TIME.fullmatch(args.duration):
            parser.error("動画尺は MM:SS または H:MM:SS で指定してください。")
        duration = to_sec(args.duration)
    if args.info:
        try:
            duration = read_duration(args.info)
        except (OSError, UnicodeError) as exc:
            parser.error(str(exc))

    text = sys.stdin.read().rstrip("\n")
    errors = check_times(text, duration, args.grouped)
    print(f"{len(text)}文字 / 動画尺: {fmt(duration) if duration is not None else '未確認（尺の検査を省略）'}")
    if len(text) > 8000:
        errors.append("8,000文字を超えています。節の境目で親・返信に分けてください。")
    for error in errors:
        print(error)
    if args.preview:
        print(f"スマホ表示の目安（半角{args.preview}桁）")
        for index, row in enumerate(mobile_preview(text, args.preview)):
            if index == 3:
                print("── ここまでが冒頭3行の目安 ──")
            print(row)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
