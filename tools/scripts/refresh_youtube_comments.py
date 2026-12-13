#!/usr/bin/env python3
"""logs/youtube/ 以下の収録済み動画コメントを慎重なペースで一括更新する。

既定は --apply なしのドライラン（対象一覧とスキップ判定のみ表示）。
--apply を指定すると、既存の check_youtube_timestamps.check_video(..., refresh=True)
を利用して匿名化・バックアップ・0件上書き防止を維持したまま更新する。

ボット判定・HTTP 429 回避のため、ランダムジッター付き待機・バッチ休憩・
進捗ステート保存（再開対応）・レート制限検知時の即時安全停止を備える。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_youtube_timestamps as cyt  # noqa: E402
import youtube_access_guard as yag  # noqa: E402


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


DEFAULT_STATE_PATH = Path("outputs/youtube-comments-refresh/state.json")
RATE_LIMIT_RE = re.compile(
    r"(?:HTTP Error 429|Too Many Requests|Sign in to confirm|not a bot|HTTP Error 403|rate.?limit)",
    re.I,
)
JST = dt.timezone(dt.timedelta(hours=9))


def now_jst_iso() -> str:
    return dt.datetime.now(JST).isoformat(timespec="seconds")


def discover_videos(
    repo: Path,
    *,
    years: Sequence[str] | None = None,
    video_ids: Sequence[str] | None = None,
    newest_first: bool = True,
) -> list[dict[str, str]]:
    """logs/youtube/<年>/<日付_タイトル>/<動画ID>.info.txt を列挙する。"""
    youtube_root = repo / "logs/youtube"
    if not youtube_root.exists():
        return []

    year_filter = set(years) if years else None
    id_filter = set(video_ids) if video_ids else None
    entries: list[dict[str, str]] = []

    for info_path in sorted(youtube_root.glob("*/*/*.info.txt")):
        video_id = info_path.name[:-len(".info.txt")]
        if not cyt.ID_RE.fullmatch(video_id):
            continue
        year_dir = info_path.parent.parent.name
        folder_name = info_path.parent.name
        if year_filter and year_dir not in year_filter:
            continue
        if id_filter and video_id not in id_filter:
            continue
        entries.append(
            {
                "video_id": video_id,
                "year": year_dir,
                "folder": folder_name,
                "rel_dir": info_path.parent.relative_to(repo).as_posix(),
            }
        )

    entries.sort(key=lambda item: (item["folder"], item["video_id"]), reverse=newest_first)
    return entries


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"videos": {}}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"videos": {}}
    if not isinstance(data, dict) or not isinstance(data.get("videos"), dict):
        return {"videos": {}}
    return data


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(state_path)


def is_recently_refreshed(
    state: dict[str, Any],
    video_id: str,
    *,
    min_age_hours: float,
    now: dt.datetime | None = None,
) -> bool:
    if min_age_hours <= 0:
        return False
    rec = state.get("videos", {}).get(video_id)
    if not isinstance(rec, dict):
        return False
    if rec.get("last_status") not in ("updated", "unchanged"):
        return False
    ts_str = rec.get("last_refreshed_at")
    if not isinstance(ts_str, str) or not ts_str:
        return False
    try:
        last_dt = dt.datetime.fromisoformat(ts_str)
    except ValueError:
        return False
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=JST)
    current_dt = now or dt.datetime.now(JST)
    elapsed_hours = (current_dt - last_dt).total_seconds() / 3600.0
    return elapsed_hours < min_age_hours


def is_rate_limit_error(message: str) -> bool:
    return bool(RATE_LIMIT_RE.search(message))


def compute_sleep_seconds(
    min_sleep: float,
    max_sleep: float,
    *,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    lo = max(0.0, float(min_sleep))
    hi = max(lo, float(max_sleep))
    if lo == hi:
        return lo
    return round(rng(lo, hi), 2)


def run_batch(
    repo: Path,
    *,
    apply: bool = False,
    years: Sequence[str] | None = None,
    video_ids: Sequence[str] | None = None,
    newest_first: bool = True,
    limit: int | None = None,
    min_age_hours: float = 24.0,
    min_sleep: float = 12.0,
    max_sleep: float = 25.0,
    batch_size: int = 15,
    batch_sleep: float = 120.0,
    max_consecutive_errors: int = 2,
    continue_on_rate_limit: bool = False,
    state_path: Path | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    refresh_fn: Callable[[Path, str], dict[str, Any]] | None = None,
    rng: Callable[[float, float], float] = random.uniform,
) -> dict[str, Any]:
    resolved_state_path = (
        state_path if state_path is not None else (repo / DEFAULT_STATE_PATH)
    )
    state = load_state(resolved_state_path)
    candidates = discover_videos(
        repo, years=years, video_ids=video_ids, newest_first=newest_first
    )

    targets: list[dict[str, str]] = []
    skipped_recent: list[str] = []
    for item in candidates:
        vid = item["video_id"]
        if is_recently_refreshed(state, vid, min_age_hours=min_age_hours):
            skipped_recent.append(vid)
            continue
        targets.append(item)

    if limit is not None and limit >= 0:
        targets = targets[:limit]

    summary: dict[str, Any] = {
        "mode": "apply" if apply else "dry_run",
        "total_discovered": len(candidates),
        "skipped_recent_count": len(skipped_recent),
        "target_count": len(targets),
        "updated_count": 0,
        "unchanged_count": 0,
        "error_count": 0,
        "stopped_early": False,
        "stop_reason": "",
        "state_path": str(resolved_state_path),
        "results": [],
    }

    if not apply:
        summary["targets"] = [t["video_id"] for t in targets]
        return summary

    def default_refresh(r: Path, vid: str) -> dict[str, Any]:
        return cyt.check_video(r, vid, refresh=True)

    worker = refresh_fn or default_refresh
    consecutive_errors = 0

    for idx, item in enumerate(targets, start=1):
        vid = item["video_id"]
        print(f"[{idx}/{len(targets)}] {vid} ({item['folder']}) ...", flush=True)
        try:
            res = worker(repo, vid)
            changed = bool(res.get("file_changed", False))
            status = "updated" if changed else "unchanged"
            if changed:
                summary["updated_count"] += 1
            else:
                summary["unchanged_count"] += 1
            consecutive_errors = 0

            state["videos"][vid] = {
                "last_refreshed_at": now_jst_iso(),
                "last_status": status,
                "comments_count": res.get("comments_count"),
                "reported_comments_count": res.get("reported_comments_count"),
                "sha256": res.get("sha256"),
                "folder": item["folder"],
            }
            save_state(resolved_state_path, state)
            summary["results"].append({"video_id": vid, "status": status, **res})
            print(
                f"  -> {status} (comments={res.get('comments_count')})",
                flush=True,
            )
        except Exception as exc:
            err_msg = str(exc)
            summary["error_count"] += 1
            consecutive_errors += 1
            rate_limited = isinstance(exc, yag.RateLimitTrippedError) or is_rate_limit_error(err_msg)
            dns_error = not rate_limited and yag.detect_dns_error(err_msg)
            failure_status = "rate_limited" if rate_limited else "dns_error" if dns_error else "error"
            state["videos"][vid] = {
                "last_refreshed_at": now_jst_iso(),
                "last_status": failure_status,
                "error": err_msg,
                "folder": item["folder"],
            }
            save_state(resolved_state_path, state)
            summary["results"].append(
                {
                    "video_id": vid,
                    "status": failure_status,
                    "error": err_msg,
                }
            )
            print(f"  -> ERROR: {err_msg}", file=sys.stderr, flush=True)

            if rate_limited and (not continue_on_rate_limit or isinstance(exc, yag.RateLimitTrippedError)):
                summary["stopped_early"] = True
                summary["stop_reason"] = "rate_limit_detected"
                break
            if max_consecutive_errors > 0 and consecutive_errors >= max_consecutive_errors:
                summary["stopped_early"] = True
                summary["stop_reason"] = f"consecutive_errors_{consecutive_errors}"
                break

        if idx < len(targets):
            if batch_size > 0 and idx % batch_size == 0 and batch_sleep > 0:
                print(
                    f"  バッチ区切り ({idx}件処理済み): {batch_sleep:.0f}秒待機します...",
                    flush=True,
                )
                sleep_fn(batch_sleep)
            else:
                wait_sec = compute_sleep_seconds(min_sleep, max_sleep, rng=rng)
                if wait_sec > 0:
                    sleep_fn(wait_sec)

    return summary


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="logs/youtube/ の収録済み動画コメントを慎重なペースで一括更新する。"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="実際に YouTube からコメントを再取得して .comments.txt を更新する（省略時はドライラン）。",
    )
    parser.add_argument(
        "--year",
        nargs="+",
        help="対象年を絞り込む（例: --year 2026）。",
    )
    parser.add_argument(
        "--video-ids",
        nargs="+",
        help="特定の動画IDのみ対象にする。",
    )
    parser.add_argument(
        "--oldest-first",
        action="store_true",
        help="古い配信から順に処理する（既定は新しい順）。",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="1回の実行で処理する最大動画数（例: --limit 20）。",
    )
    parser.add_argument(
        "--min-age-hours",
        type=float,
        default=24.0,
        help="直近 N 時間以内に更新成功した動画をスキップする（既定: 24.0、0で無効）。",
    )
    parser.add_argument(
        "--min-sleep",
        type=float,
        default=12.0,
        help="動画間の最小待機秒数（既定: 12.0）。",
    )
    parser.add_argument(
        "--max-sleep",
        type=float,
        default=25.0,
        help="動画間の最大待機秒数（既定: 25.0）。",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=15,
        help="長めの休憩を入れる動画本数単位（既定: 15、0で無効）。",
    )
    parser.add_argument(
        "--batch-sleep",
        type=float,
        default=120.0,
        help="バッチ区切りごとの休憩秒数（既定: 120.0）。",
    )
    parser.add_argument(
        "--max-consecutive-errors",
        type=int,
        default=2,
        help="連続エラーがこの回数に達したら安全停止する（既定: 2）。",
    )
    parser.add_argument(
        "--continue-on-rate-limit",
        action="store_true",
        help="429/ボット検知エラーが出ても即時停止しない（非推奨）。",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help=f"進捗ステートJSONのパス（既定: {DEFAULT_STATE_PATH}）。",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    repo = Path(__file__).resolve().parents[2]
    summary = run_batch(
        repo,
        apply=args.apply,
        years=args.year,
        video_ids=args.video_ids,
        newest_first=not args.oldest_first,
        limit=args.limit,
        min_age_hours=args.min_age_hours,
        min_sleep=args.min_sleep,
        max_sleep=args.max_sleep,
        batch_size=args.batch_size,
        batch_sleep=args.batch_sleep,
        max_consecutive_errors=args.max_consecutive_errors,
        continue_on_rate_limit=args.continue_on_rate_limit,
        state_path=args.state_file,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["error_count"] > 0 or summary["stopped_early"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
