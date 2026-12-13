#!/usr/bin/env python3
"""YouTube / yt-dlp アクセスの一元ガード・サーキットブレーカー・監査ログ。

機能:
1. サーキットブレーカー (`outputs/youtube-access/circuit_breaker.json`):
   HTTP 429 / 403 / Bot 検知を検出したら永続ロックを書き出し、
   人間が明示的に解除するまで全関連スクリプトの実行を停止する。
2. 排他ロック (`outputs/youtube-access/process.lock`):
   複数スクリプトが同時に yt-dlp を実行しないよう直列化する。
3. 監査ログ (`outputs/youtube-access/access_log.jsonl`):
   実行日時・スクリプト名・動画ID・経過時間・終了コード・
   レート制限検知・リトライ検知を JSONL へ記録する。
4. 安全オプション生成 (`safe_ytdlp_flags`):
   --sleep-requests / --retry-sleep / --retries / --concurrent-fragments 1 /
   --limit-rate 等の安全な既定値を返す。
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterator, Sequence


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


JST = dt.timezone(dt.timedelta(hours=9))
DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
ACCESS_DIR_REL = Path("outputs/youtube-access")
CIRCUIT_BREAKER_NAME = "circuit_breaker.json"
ACCESS_LOG_NAME = "access_log.jsonl"
LOCK_FILE_NAME = "process.lock"

RATE_LIMIT_RE = re.compile(
    r"(?:"
    r"HTTP Error 429|"
    r"Too Many Requests|"
    r"Sign in to confirm(?:\s+you['’]?re)?\s+not a bot|"
    r"This helps protect our community|"
    r"HTTP Error 403|"
    r"rate.?limit"
    r")",
    re.I,
)
HTTP_STATUS_RE = re.compile(r"HTTP Error (\d{3})", re.I)
RETRY_DETECTED_RE = re.compile(r"(?:Retrying|Got error:.*retrying|fragment.*retry)", re.I)
DNS_ERROR_RE = re.compile(
    r"getaddrinfo failed|\[Errno 11001\]|\[Errno 11002\]|"
    r"temporary failure in name resolution|name or service not known|"
    r"could not resolve host|nodename nor servname provided|socket\.gaierror",
    re.I,
)
# 実際のHTTP応答がない名前解決エラーだけに適用する。HTTP制限は常に即時停止。
DNS_RETRY_DELAYS = (5.0, 15.0)


class RateLimitTrippedError(RuntimeError):
    """サーキットブレーカーが作動中のため YouTube アクセスを拒否するエラー。"""


def now_jst_iso() -> str:
    return dt.datetime.now(JST).isoformat(timespec="seconds")


def _access_dir(repo_root: Path | None = None) -> Path:
    root = repo_root if repo_root is not None else DEFAULT_REPO_ROOT
    return root / ACCESS_DIR_REL


def circuit_breaker_path(repo_root: Path | None = None) -> Path:
    return _access_dir(repo_root) / CIRCUIT_BREAKER_NAME


def access_log_path(repo_root: Path | None = None) -> Path:
    return _access_dir(repo_root) / ACCESS_LOG_NAME


def lock_file_path(repo_root: Path | None = None) -> Path:
    return _access_dir(repo_root) / LOCK_FILE_NAME


def detect_rate_limit(text: str) -> bool:
    return bool(text and RATE_LIMIT_RE.search(text))


def detect_dns_error(text: str) -> bool:
    return bool(text and DNS_ERROR_RE.search(text)
                and not detect_rate_limit(text) and extract_http_status(text) is None)


def extract_http_status(text: str) -> int | None:
    if not text:
        return None
    matches = HTTP_STATUS_RE.findall(text)
    if not matches:
        return None
    try:
        return int(matches[-1])
    except ValueError:
        return None


def read_circuit_breaker(repo_root: Path | None = None) -> dict[str, Any] | None:
    path = circuit_breaker_path(repo_root)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"raw": str(data)}
    except (OSError, json.JSONDecodeError):
        return {"tripped": True, "reason": "unreadable_circuit_breaker_file"}


def assert_not_tripped(repo_root: Path | None = None) -> None:
    state = read_circuit_breaker(repo_root)
    if not state:
        return
    if state.get("tripped", True):
        raise RateLimitTrippedError(
            "YouTube アクセス停止ロック（サーキットブレーカー）が作動中です。\n"
            f"  発生時刻: {state.get('tripped_at', '不明')}\n"
            f"  スクリプト: {state.get('script', '不明')}\n"
            f"  理由: {state.get('reason', '不明')}\n"
            f"  ロックファイル: {circuit_breaker_path(repo_root)}\n"
            "解除するには状況を確認したうえで次を実行してください:\n"
            "  python tools/scripts/youtube_access_guard.py reset"
        )


def trip_circuit_breaker(
    *,
    script: str,
    reason: str,
    video_id: str | None = None,
    status_code: int | None = None,
    repo_root: Path | None = None,
) -> Path:
    path = circuit_breaker_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "tripped": True,
        "tripped_at": now_jst_iso(),
        "script": script,
        "video_id": video_id,
        "status_code": status_code,
        "reason": reason[:500],
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def reset_circuit_breaker(repo_root: Path | None = None) -> bool:
    path = circuit_breaker_path(repo_root)
    if not path.exists():
        return False
    path.unlink()
    return True


def append_access_log(
    entry: dict[str, Any],
    *,
    repo_root: Path | None = None,
) -> Path:
    path = access_log_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp_jst": now_jst_iso(), **entry}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def _sanitize_command(command: Sequence[str]) -> list[str]:
    sanitized: list[str] = []
    skip_next = False
    for token in command:
        if skip_next:
            sanitized.append("<REDACTED>")
            skip_next = False
            continue
        if token in {"--cookies", "--cookies-from-browser", "--password", "-p"}:
            sanitized.append(token)
            skip_next = True
            continue
        sanitized.append(token)
    return sanitized


@contextlib.contextmanager
def acquire_youtube_lock(
    script: str,
    *,
    repo_root: Path | None = None,
    timeout: float = 120.0,
    stale_seconds: float = 7200.0,
) -> Iterator[Path]:
    """複数プロセスによる YouTube / yt-dlp の同時実行を防ぐ排他ロック。"""
    lock_path = lock_file_path(repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, timeout)

    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                meta = json.dumps(
                    {"pid": os.getpid(), "script": script, "acquired_at": now_jst_iso()},
                    ensure_ascii=False,
                )
                os.write(fd, meta.encode("utf-8"))
            finally:
                os.close(fd)
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > stale_seconds:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"別の YouTube 取得処理が実行中のためロックを取得できませんでした: {lock_path}"
                )
            time.sleep(0.25)

    try:
        yield lock_path
    finally:
        lock_path.unlink(missing_ok=True)


def safe_ytdlp_flags(
    *,
    media_download: bool = False,
    sleep_requests: float = 1.5,
    retries: int = 2,
    extractor_retries: int = 2,
    retry_sleep: str = "http:exp=2:20",
    socket_timeout: int = 30,
    rate_limit: str = "2M",
) -> list[str]:
    """ガイド準拠の安全な yt-dlp 共通フラグを返す。"""
    flags = [
        "--sleep-requests",
        str(sleep_requests),
        "--retries",
        str(retries),
        "--extractor-retries",
        str(extractor_retries),
        "--retry-sleep",
        retry_sleep,
        "--socket-timeout",
        str(socket_timeout),
    ]
    if media_download:
        flags += [
            "--concurrent-fragments",
            "1",
            "--fragment-retries",
            str(retries),
            "--limit-rate",
            rate_limit,
        ]
    return flags


def run_ytdlp_guarded(
    command: Sequence[str],
    *,
    script: str,
    action: str,
    video_id: str | None = None,
    repo_root: Path | None = None,
    timeout: int | None = None,
    check_circuit_breaker: bool = True,
    use_lock: bool = True,
    runner: Any = subprocess.run,
    sleep_fn: Any = time.sleep,
    dns_retry_delays: Sequence[float] = DNS_RETRY_DELAYS,
) -> subprocess.CompletedProcess[str]:
    """サーキットブレーカー確認・排他ロック・監査ログ記録付きで yt-dlp を実行する。"""
    if check_circuit_breaker:
        assert_not_tripped(repo_root)

    ctx = acquire_youtube_lock(script, repo_root=repo_root) if use_lock else contextlib.nullcontext()
    with ctx:
        for attempt in range(len(dns_retry_delays) + 1):
            if check_circuit_breaker:
                assert_not_tripped(repo_root)
            start = time.monotonic()
            result = runner(list(command), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
            elapsed = round(time.monotonic() - start, 3)
            combined_err = f"{result.stderr or ''}\n{result.stdout or ''}"
            rate_limited = detect_rate_limit(combined_err)
            status_code = extract_http_status(combined_err)
            dns_error = result.returncode != 0 and detect_dns_error(combined_err)
            next_delay = dns_retry_delays[attempt] if dns_error and attempt < len(dns_retry_delays) else None
            append_access_log({
                "script": script, "action": action, "video_id": video_id,
                "returncode": result.returncode, "status_code": status_code,
                "rate_limited": rate_limited, "dns_error": dns_error,
                "attempt": attempt + 1, "dns_retry_delay_sec": next_delay,
                "retries_detected": len(RETRY_DETECTED_RE.findall(combined_err)),
                "elapsed_sec": elapsed, "command": _sanitize_command(command),
            }, repo_root=repo_root)
            if rate_limited:
                trip_circuit_breaker(script=script,
                                     reason=f"{action} 中にレート制限または Bot 検知を検出しました。",
                                     video_id=video_id, status_code=status_code, repo_root=repo_root)
                raise RateLimitTrippedError(
                    f"YouTube のレート制限 / Bot 検知を検出したため即時停止しました ({action})。")
            if next_delay is None:
                return result
            print(f"DNS名前解決失敗: {next_delay:g}秒後に同じ取得を再試行します ({attempt + 1}/{len(dns_retry_delays)})。", file=sys.stderr)
            sleep_fn(next_delay)
    raise AssertionError("yt-dlp retry loop ended unexpectedly")


def summarize_status(repo_root: Path | None = None, tail: int = 10) -> dict[str, Any]:
    cb = read_circuit_breaker(repo_root)
    log_path = access_log_path(repo_root)
    total = 0
    rate_limit_events = 0
    recent: list[dict[str, Any]] = []
    if log_path.exists():
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        for line in lines:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("rate_limited"):
                rate_limit_events += 1
            recent.append(item)
        recent = recent[-tail:]
    return {
        "circuit_breaker": cb or {"tripped": False},
        "total_logged_requests": total,
        "rate_limit_events": rate_limit_events,
        "recent_events": recent,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="YouTube アクセスガードの状態確認と解除")
    parser.add_argument("command", choices=("status", "reset"), nargs="?", default="status")
    parser.add_argument("--tail", type=int, default=10, help="表示する直近ログ件数")
    args = parser.parse_args(argv)

    if args.command == "reset":
        removed = reset_circuit_breaker()
        print("停止ロックを解除しました。" if removed else "停止ロックは存在しませんでした。")
        return 0

    print(json.dumps(summarize_status(tail=args.tail), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
