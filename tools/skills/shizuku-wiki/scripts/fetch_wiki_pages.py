#!/usr/bin/env python3
"""Shizuku Fandom Wiki の現行ページソースを MediaWiki API 経由で取得・保存する。

認証不要の読み取り専用スクリプト。取得した JSON とページ別 .wikitext は
既定で Git 管理外の ``outputs/shizuku-wiki/pages/`` に保存する。
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


API_URL = "https://shizuku.fandom.com/api.php"
DEFAULT_OUTPUT_DIR = Path("outputs/shizuku-wiki/pages")
DEFAULT_BATCH_SIZE = 50
JST = dt.timezone(dt.timedelta(hours=9))
USER_AGENT = (
    "ShizukuWikiSync/1.0 "
    "(https://github.com/Bluesura/AI-VTuber-Shizuku-log; MediaWiki API)"
)

DEFAULT_JA_TITLES: tuple[str, ...] = (
    "しずく",
    "しずくのなつやすみ",
    "はじめての方へ",
    "ハッシュタグ",
    "ファン活動",
    "メインページ",
    "メディア露出",
    "公式リンク",
    "動画・配信",
    "年表",
    "目的別ガイド",
    "編集者の方へ",
    "Shizuku Lab",
)

DEFAULT_EN_TITLES: tuple[str, ...] = (
    "Fan_Activities",
    "For_Editors",
    "Hashtags",
    "Media_Coverage",
    "Official_Links",
    "Purpose_Guide",
    "Shizuku",
    "Shizuku_Lab_(EN)",
    "Start_Here",
    "Timeline",
    "Videos_and_Streams",
)

DEFAULT_TITLES: tuple[str, ...] = DEFAULT_JA_TITLES + DEFAULT_EN_TITLES

INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class FetchError(RuntimeError):
    """Wiki 取得処理を安全に継続できない場合のエラー。"""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sanitize_filename(title: str) -> str:
    """ページタイトルを Windows/macOS/Linux 互換の安全なファイル名に変換する。"""
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", title.strip())
    cleaned = cleaned.rstrip(". ")
    return cleaned or "untitled"


def chunked(items: Sequence[str], size: int) -> list[list[str]]:
    if size <= 0:
        raise ValueError("batch size must be positive")
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def _decode_response_bytes(raw: bytes, content_encoding: str | None) -> bytes:
    if (content_encoding or "").strip().lower() == "gzip":
        return gzip.decompress(raw)
    return raw


def _default_get_json(url: str, timeout: int = 45) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
        method="GET",
    )
    try:
        for attempt, delay in enumerate((5, 15, None), 1):
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    raw = _decode_response_bytes(
                        response.read(),
                        response.headers.get("Content-Encoding") if response.headers else None,
                    )
                    payload = json.loads(raw.decode("utf-8"))
                break
            except urllib.error.HTTPError:
                raise  # 403/429等は名前解決障害とは別。従来どおり即時停止。
            except urllib.error.URLError as exc:
                if not isinstance(exc.reason, socket.gaierror) or delay is None:
                    raise
                print(f"Fandom API DNS名前解決失敗: {delay}秒後に再試行 ({attempt}/2)", file=sys.stderr)
                time.sleep(delay)
    except urllib.error.HTTPError as exc:
        hint = ""
        if exc.code == 403:
            hint = " (Cloudflare/WAF 等によりアクセスが拒否された可能性があります)"
        elif exc.code == 429:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            hint = f" (レート制限。Retry-After={retry_after})" if retry_after else " (レート制限)"
        raise FetchError(f"Fandom API が HTTP {exc.code} を返しました。{hint}") from exc
    except urllib.error.URLError as exc:
        raise FetchError(f"Fandom API への接続に失敗しました: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise FetchError("Fandom API の応答を JSON として解釈できませんでした。") from exc

    if not isinstance(payload, dict):
        raise FetchError("Fandom API の応答形式が不正です。")
    if "error" in payload:
        err = payload["error"]
        code = err.get("code", "unknown") if isinstance(err, dict) else "unknown"
        info = err.get("info", str(err)) if isinstance(err, dict) else str(err)
        raise FetchError(f"Fandom API エラー ({code}): {info}")
    return payload


def build_api_url(api_url: str, params: dict[str, Any]) -> str:
    common = {
        "format": "json",
        "formatversion": "2",
    }
    query = urllib.parse.urlencode({**common, **params})
    return f"{api_url}?{query}"


def list_all_page_titles(
    api_url: str = API_URL,
    *,
    namespace: int = 0,
    get_json: Callable[[str], dict[str, Any]] = _default_get_json,
) -> list[str]:
    """指定名前空間の全ページタイトルを MediaWiki allpages API から取得する。"""
    titles: list[str] = []
    apcontinue: str | None = None
    while True:
        params: dict[str, Any] = {
            "action": "query",
            "list": "allpages",
            "apnamespace": str(namespace),
            "aplimit": "max",
        }
        if apcontinue:
            params["apcontinue"] = apcontinue
        payload = get_json(build_api_url(api_url, params))
        query = payload.get("query", {})
        for item in query.get("allpages", []):
            title = item.get("title")
            if isinstance(title, str) and title:
                titles.append(title)
        cont = payload.get("continue")
        if isinstance(cont, dict) and isinstance(cont.get("apcontinue"), str):
            apcontinue = cont["apcontinue"]
        else:
            break
    return titles


def fetch_pages_by_titles(
    titles: Sequence[str],
    *,
    api_url: str = API_URL,
    batch_size: int = DEFAULT_BATCH_SIZE,
    redirects: bool = True,
    maxlag: int = 5,
    get_json: Callable[[str], dict[str, Any]] = _default_get_json,
) -> dict[str, Any]:
    """指定タイトル群の最新リビジョンと Wikitext を取得して統合 JSON を返す。"""
    unique_titles = list(dict.fromkeys(t.strip() for t in titles if t.strip()))
    if not unique_titles:
        raise FetchError("取得対象のページタイトルが指定されていません。")

    all_pages: list[dict[str, Any]] = []
    all_normalized: list[dict[str, Any]] = []
    all_redirects: list[dict[str, Any]] = []

    for batch in chunked(unique_titles, batch_size):
        params: dict[str, Any] = {
            "action": "query",
            "prop": "revisions",
            "rvprop": "ids|timestamp|content",
            "rvslots": "main",
            "titles": "|".join(batch),
        }
        # MediaWiki は複数ページを指定したクエリでの rvlimit を拒否する。
        # 複数ページでは省略すると各ページの最新リビジョンが返る。
        if len(batch) == 1:
            params["rvlimit"] = "1"
        if redirects:
            params["redirects"] = "1"
        if maxlag > 0:
            params["maxlag"] = str(maxlag)
        payload = get_json(build_api_url(api_url, params))
        query = payload.get("query", {})
        if isinstance(query.get("normalized"), list):
            all_normalized.extend(query["normalized"])
        if isinstance(query.get("redirects"), list):
            all_redirects.extend(query["redirects"])
        if isinstance(query.get("pages"), list):
            all_pages.extend(query["pages"])

    now_jst = dt.datetime.now(JST).isoformat(timespec="seconds")
    result: dict[str, Any] = {
        "fetched_at_jst": now_jst,
        "api_url": api_url,
        "requested_titles": unique_titles,
        "query": {
            "pages": all_pages,
        },
    }
    if all_normalized:
        result["query"]["normalized"] = all_normalized
    if all_redirects:
        result["query"]["redirects"] = all_redirects
    return result


def extract_page_records(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """統合 JSON からページごとのメタデータと Wikitext を抽出する。"""
    records: list[dict[str, Any]] = []
    pages = snapshot.get("query", {}).get("pages", [])
    for page in pages:
        if not isinstance(page, dict):
            continue
        title = str(page.get("title", ""))
        missing = bool(page.get("missing", False))
        revisions = page.get("revisions") or []
        rev0 = revisions[0] if revisions and isinstance(revisions[0], dict) else {}
        slot_main = (
            rev0.get("slots", {}).get("main", {})
            if isinstance(rev0.get("slots"), dict)
            else {}
        )
        content = slot_main.get("content", "")
        if not isinstance(content, str):
            content = ""
        revid = rev0.get("revid")
        timestamp = rev0.get("timestamp", "")
        records.append(
            {
                "title": title,
                "pageid": page.get("pageid"),
                "missing": missing,
                "revid": revid,
                "timestamp": timestamp,
                "sha256": sha256_text(content) if not missing else "",
                "length": len(content),
                "content": content,
            }
        )
    return records


def save_outputs(
    snapshot: dict[str, Any],
    output_dir: Path,
    *,
    json_only: bool = False,
) -> dict[str, Any]:
    """取得結果を snapshot.json、個別 .wikitext、index.md として保存する。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = output_dir / "snapshot.json"
    snapshot_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    records = extract_page_records(snapshot)
    written_files: list[str] = []
    used_names: set[str] = set()

    if not json_only:
        index_lines = [
            "# Shizuku Fandom Wiki スナップショット一覧",
            "",
            f"- 取得日時 (JST): `{snapshot.get('fetched_at_jst', '')}`",
            f"- 取得元 API: `{snapshot.get('api_url', API_URL)}`",
            "",
            "| ページ名 | 状態 | revid | 更新日時 (UTC) | 文字数 | ファイル |",
            "|---|---|---:|---|---:|---|",
        ]
        for rec in records:
            title = rec["title"]
            if rec["missing"]:
                index_lines.append(f"| {title} | 未作成 (missing) | - | - | 0 | - |")
                continue

            base_name = sanitize_filename(title)
            stem = base_name
            suffix = 2
            while stem.lower() in used_names:
                stem = f"{base_name}_{suffix}"
                suffix += 1
            used_names.add(stem.lower())

            filename = f"{stem}.wikitext"
            file_path = output_dir / filename
            file_path.write_text(rec["content"], encoding="utf-8")
            written_files.append(filename)

            revid_str = str(rec["revid"]) if rec["revid"] is not None else "-"
            ts_str = str(rec["timestamp"] or "-")
            index_lines.append(
                f"| {title} | 取得済み | {revid_str} | {ts_str} | {rec['length']} | `{filename}` |"
            )

        written_set = set(written_files)
        removed_files: list[str] = []
        for existing in sorted(output_dir.glob("*.wikitext")):
            if existing.name not in written_set:
                existing.unlink()
                removed_files.append(existing.name)

        (output_dir / "index.md").write_text(
            "\n".join(index_lines) + "\n",
            encoding="utf-8",
        )
    else:
        removed_files = []

    return {
        "output_dir": str(output_dir),
        "snapshot_json": str(snapshot_path),
        "page_count": len(records),
        "saved_wikitext_count": len(written_files),
        "removed_stale_files": removed_files,
        "missing_titles": [r["title"] for r in records if r["missing"]],
    }


def resolve_preset_titles(lang: str) -> tuple[str, ...]:
    if lang == "ja":
        return DEFAULT_JA_TITLES
    if lang == "en":
        return DEFAULT_EN_TITLES
    return DEFAULT_TITLES


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Shizuku Fandom Wiki の各ページを MediaWiki API から取得して保存する。"
    )
    parser.add_argument(
        "--titles",
        nargs="+",
        help="取得するページ名（複数指定可）。省略時は既定の主要ページ（日英計24ページ）を取得。",
    )
    parser.add_argument(
        "--lang",
        choices=("all", "ja", "en"),
        default="all",
        help="既定プリセットの対象言語（既定: all / 日本語13＋英語11）。",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="メイン名前空間の全ページ一覧を API で取得してダウンロードする。",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"保存先ディレクトリ（既定: {DEFAULT_OUTPUT_DIR}）。",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"1回の API リクエストで取得する最大ページ数（既定: {DEFAULT_BATCH_SIZE}）。",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="snapshot.json のみ保存し、個別の .wikitext / index.md を出力しない。",
    )
    parser.add_argument(
        "--no-redirects",
        action="store_true",
        help="リダイレクト解決（redirects=1）を無効化する。",
    )
    parser.add_argument(
        "--maxlag",
        type=int,
        default=5,
        help="MediaWiki maxlag 秒数（既定: 5、0で無効）。",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.all:
            titles: Sequence[str] = list_all_page_titles()
        elif args.titles:
            titles = args.titles
        else:
            titles = resolve_preset_titles(args.lang)

        snapshot = fetch_pages_by_titles(
            titles,
            batch_size=args.batch_size,
            redirects=not args.no_redirects,
            maxlag=args.maxlag,
        )
        summary = save_outputs(snapshot, args.output_dir, json_only=args.json_only)
    except FetchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"取得完了: {summary['page_count']}ページ処理 / "
        f".wikitext {summary['saved_wikitext_count']}件保存 -> {summary['snapshot_json']}"
    )
    if summary["missing_titles"]:
        print(f"未作成ページ: {', '.join(summary['missing_titles'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
