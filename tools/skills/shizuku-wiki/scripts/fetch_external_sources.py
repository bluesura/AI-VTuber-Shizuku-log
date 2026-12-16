#!/usr/bin/env python3
"""Wikidata と日本語Wikipediaの現行データを認証不要の公開APIから取得・保存する。

読み取り専用スクリプト。取得した JSON、サマリー Markdown、.wikitext は
既定で Git 管理外の ``outputs/shizuku-wiki/external/`` に保存する。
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


WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_JA_API_URL = "https://ja.wikipedia.org/w/api.php"
DEFAULT_OUTPUT_DIR = Path("outputs/shizuku-wiki/external")
JST = dt.timezone(dt.timedelta(hours=9))
USER_AGENT = (
    "ShizukuWikiSync/1.0 "
    "(https://github.com/Bluesura/AI-VTuber-Shizuku-log; ExternalWikiSync)"
)

DEFAULT_WIKIDATA_IDS: tuple[str, ...] = ("Q117713196",)
DEFAULT_WIKIPEDIA_JA_TITLES: tuple[str, ...] = (
    "しずく (AIVtuber)",
    "AITuber",
)

INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class ExternalFetchError(RuntimeError):
    """外部Wiki・データベース取得処理を安全に継続できない場合のエラー。"""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def safe_filename(name: str) -> str:
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", name).strip()
    cleaned = cleaned.replace(" ", "_")
    return cleaned or "untitled"


def _decode_response_bytes(raw: bytes, encoding_header: str | None) -> str:
    if encoding_header and "gzip" in encoding_header.lower():
        raw = gzip.decompress(raw)
    return raw.decode("utf-8")


def default_http_get_json(url: str, timeout: float = 30.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        text = _decode_response_bytes(raw, resp.headers.get("Content-Encoding"))
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ExternalFetchError("APIレスポンスがJSONオブジェクトではありません。")
    return data


def request_json_with_retry(
    url: str,
    *,
    http_get_json: Callable[[str], dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_retries: int = 2,
) -> dict[str, Any]:
    getter = http_get_json or default_http_get_json
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            data = getter(url)
            if "error" in data:
                err = data["error"]
                if isinstance(err, dict):
                    code = err.get("code", "api-error")
                    info = err.get("info", "")
                    raise ExternalFetchError(f"APIエラー ({code}): {info}")
                raise ExternalFetchError(f"APIエラー: {err}")
            return data
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait_sec = float(retry_after) if (retry_after and retry_after.isdigit()) else (2.0 * (attempt + 1))
                sleep_fn(wait_sec)
                continue
            raise ExternalFetchError(f"HTTP {exc.code} エラー: {url}") from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
            last_exc = exc
            if attempt < max_retries:
                sleep_fn(2.0 * (attempt + 1))
                continue
            raise ExternalFetchError(f"通信エラー: {exc}") from exc
    raise ExternalFetchError(f"取得に失敗しました: {last_exc}")


def fetch_wikidata_entities(
    entity_ids: Sequence[str],
    *,
    api_url: str = WIKIDATA_API_URL,
    http_get_json: Callable[[str], dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, dict[str, Any]]:
    ids_clean = [eid.strip() for eid in entity_ids if eid.strip()]
    if not ids_clean:
        return {}
    params = urllib.parse.urlencode(
        {
            "action": "wbgetentities",
            "ids": "|".join(ids_clean),
            "format": "json",
            "formatversion": "2",
        }
    )
    url = f"{api_url}?{params}"
    data = request_json_with_retry(url, http_get_json=http_get_json, sleep_fn=sleep_fn)
    entities = data.get("entities")
    if not isinstance(entities, dict):
        raise ExternalFetchError("Wikidata APIレスポンスに entities がありません。")
    return entities


def _format_datavalue(datavalue: dict[str, Any] | None) -> str:
    if not isinstance(datavalue, dict):
        return "(不明)"
    dtype = datavalue.get("type")
    val = datavalue.get("value")
    if dtype == "string":
        return str(val)
    if dtype == "wikibase-entityid" and isinstance(val, dict):
        return str(val.get("id") or val)
    if dtype == "time" and isinstance(val, dict):
        return str(val.get("time") or val)
    if dtype == "quantity" and isinstance(val, dict):
        amount = str(val.get("amount", ""))
        if amount.startswith("+"):
            amount = amount[1:]
        unit = str(val.get("unit", ""))
        if unit and unit != "1":
            return f"{amount} ({unit.rsplit('/', 1)[-1]})"
        return amount
    if dtype == "monolingualtext" and isinstance(val, dict):
        return f"[{val.get('language', '')}] {val.get('text', '')}"
    return json.dumps(val, ensure_ascii=False)


def render_wikidata_summary(entity_id: str, entity: dict[str, Any]) -> str:
    if entity.get("missing") is True or "missing" in entity and not entity.get("claims"):
        return f"# Wikidata {entity_id}\n\n* 状態: 未作成または存在しないエンティティ (`missing`)\n"

    labels = entity.get("labels", {})
    descriptions = entity.get("descriptions", {})
    aliases = entity.get("aliases", {})
    claims = entity.get("claims", {})
    sitelinks = entity.get("sitelinks", {})

    lines: list[str] = [
        f"# Wikidata {entity_id}",
        "",
        f"- URL: https://www.wikidata.org/wiki/{entity_id}",
        f"- 最終リビジョンID: {entity.get('lastrevid', '不明')}",
        f"- 更新日時: {entity.get('modified', '不明')}",
        "",
        "## Labels & Descriptions",
        "",
        "| 言語 | Label | Description | Aliases |",
        "|---|---|---|---|",
    ]
    langs = sorted(set(labels.keys()) | set(descriptions.keys()) | set(aliases.keys()) | {"ja", "en"})
    for lang in langs:
        lbl = labels.get(lang, {}).get("value", "（未設定）")
        desc = descriptions.get(lang, {}).get("value", "（未設定）")
        al_list = [a.get("value", "") for a in aliases.get(lang, []) if isinstance(a, dict)]
        al_str = ", ".join(al_list) if al_list else "—"
        lines.append(f"| `{lang}` | {lbl} | {desc} | {al_str} |")

    lines.extend(["", "## Claims (Statements)", ""])
    if isinstance(claims, dict) and claims:
        lines.append("| Property | Value | Rank | Qualifiers / References |")
        lines.append("|---|---|---|---|")
        for prop_id, stmts in sorted(claims.items()):
            if not isinstance(stmts, list):
                continue
            for stmt in stmts:
                if not isinstance(stmt, dict):
                    continue
                mainsnak = stmt.get("mainsnak", {})
                snaktype = mainsnak.get("snaktype", "value")
                if snaktype == "value":
                    val_str = _format_datavalue(mainsnak.get("datavalue"))
                else:
                    val_str = f"({snaktype})"
                rank = stmt.get("rank", "normal")
                quals = stmt.get("qualifiers", {})
                q_parts: list[str] = []
                if isinstance(quals, dict):
                    for qp, qlist in sorted(quals.items()):
                        if isinstance(qlist, list):
                            for qitem in qlist:
                                if isinstance(qitem, dict):
                                    q_parts.append(f"{qp}={_format_datavalue(qitem.get('datavalue'))}")
                refs = stmt.get("references", [])
                ref_count = len(refs) if isinstance(refs, list) else 0
                meta = ", ".join(q_parts) if q_parts else "—"
                if ref_count:
                    meta = f"{meta} (refs: {ref_count})" if meta != "—" else f"refs: {ref_count}"
                lines.append(f"| `{prop_id}` | {val_str} | {rank} | {meta} |")
    else:
        lines.append("- Claim なし")

    lines.extend(["", "## Sitelinks", ""])
    if isinstance(sitelinks, dict) and sitelinks:
        for site, sinfo in sorted(sitelinks.items()):
            if isinstance(sinfo, dict):
                lines.append(f"- `{site}`: {sinfo.get('title', '')}")
    else:
        lines.append("- Sitelink なし")

    return "\n".join(lines) + "\n"


def fetch_wikipedia_pages(
    titles: Sequence[str],
    *,
    api_url: str = WIKIPEDIA_JA_API_URL,
    http_get_json: Callable[[str], dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    clean_titles = [t.strip() for t in titles if t.strip()]
    if not clean_titles:
        return []
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "prop": "revisions",
            "rvprop": "ids|timestamp|content",
            "rvslots": "main",
            "titles": "|".join(clean_titles),
            "format": "json",
            "formatversion": "2",
        }
    )
    url = f"{api_url}?{params}"
    data = request_json_with_retry(url, http_get_json=http_get_json, sleep_fn=sleep_fn)
    query = data.get("query")
    if not isinstance(query, dict) or not isinstance(query.get("pages"), list):
        raise ExternalFetchError("Wikipedia APIレスポンスに query.pages がありません。")

    results: list[dict[str, Any]] = []
    for page in query["pages"]:
        if not isinstance(page, dict):
            continue
        title = str(page.get("title", ""))
        missing = bool(page.get("missing"))
        revs = page.get("revisions") or []
        rev0 = revs[0] if revs and isinstance(revs[0], dict) else {}
        slot_main = rev0.get("slots", {}).get("main", {}) if isinstance(rev0.get("slots"), dict) else {}
        content = slot_main.get("content")
        if content is None and isinstance(rev0.get("content"), str):
            content = rev0.get("content")
        wikitext = str(content) if isinstance(content, str) else ""
        results.append(
            {
                "title": title,
                "pageid": page.get("pageid"),
                "missing": missing,
                "revid": rev0.get("revid"),
                "timestamp": rev0.get("timestamp"),
                "sha256": sha256_text(wikitext) if not missing else None,
                "chars": len(wikitext),
                "wikitext": wikitext,
            }
        )
    return results


def save_external_outputs(
    output_dir: Path,
    *,
    wikidata_entities: dict[str, dict[str, Any]],
    wikipedia_pages: list[dict[str, Any]],
    fetched_at: dt.datetime | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    now = fetched_at or dt.datetime.now(JST)

    wd_records: list[dict[str, Any]] = []
    for eid, entity in sorted(wikidata_entities.items()):
        fname_base = f"wikidata_{safe_filename(eid)}"
        json_path = output_dir / f"{fname_base}.json"
        md_path = output_dir / f"{fname_base}.md"
        json_path.write_text(json.dumps(entity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        md_path.write_text(render_wikidata_summary(eid, entity), encoding="utf-8")
        wd_records.append(
            {
                "id": eid,
                "lastrevid": entity.get("lastrevid"),
                "modified": entity.get("modified"),
                "missing": bool(entity.get("missing")),
                "json_file": json_path.name,
                "summary_file": md_path.name,
            }
        )

    wp_records: list[dict[str, Any]] = []
    for page in sorted(wikipedia_pages, key=lambda p: p["title"]):
        title = page["title"]
        fname = f"wikipedia_ja_{safe_filename(title)}.wikitext"
        fpath = output_dir / fname
        if page["missing"]:
            if fpath.exists():
                fpath.unlink()
            file_written: str | None = None
        else:
            fpath.write_text(page["wikitext"], encoding="utf-8")
            file_written = fname
        wp_records.append(
            {
                "title": title,
                "pageid": page.get("pageid"),
                "revid": page.get("revid"),
                "timestamp": page.get("timestamp"),
                "missing": page["missing"],
                "chars": page["chars"],
                "sha256": page["sha256"],
                "wikitext_file": file_written,
            }
        )

    snapshot = {
        "fetched_at": now.isoformat(),
        "wikidata": wd_records,
        "wikipedia_ja": wp_records,
    }
    (output_dir / "snapshot.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    idx_lines = [
        "# 外部Wiki・Wikidata 取得一覧",
        "",
        f"- 取得日時: {now.isoformat()}",
        "",
        "## Wikidata",
        "",
        "| ID | LastRevID | 更新日時 | 状態 | サマリー |",
        "|---|---|---|---|---|",
    ]
    for r in wd_records:
        st = "未作成" if r["missing"] else "取得済み"
        idx_lines.append(
            f"| `{r['id']}` | {r['lastrevid'] or '—'} | {r['modified'] or '—'} | {st} | `{r['summary_file']}` |"
        )
    idx_lines.extend(
        [
            "",
            "## 日本語Wikipedia",
            "",
            "| ページ名 | RevID | 更新日時 | 状態 | 文字数 | ファイル |",
            "|---|---|---|---|---|---|",
        ]
    )
    for r in wp_records:
        st = "未作成" if r["missing"] else "取得済み"
        idx_lines.append(
            f"| {r['title']} | {r['revid'] or '—'} | {r['timestamp'] or '—'} | {st} | {r['chars']} | `{r['wikitext_file'] or '—'}` |"
        )
    (output_dir / "index.md").write_text("\n".join(idx_lines) + "\n", encoding="utf-8")
    return snapshot


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Wikidata と日本語Wikipediaの現行データを公開APIから取得します。"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"保存先ディレクトリ (既定: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--wikidata-ids",
        nargs="+",
        default=list(DEFAULT_WIKIDATA_IDS),
        help="取得するWikidataエンティティID",
    )
    parser.add_argument(
        "--wikipedia-titles",
        nargs="+",
        default=list(DEFAULT_WIKIPEDIA_JA_TITLES),
        help="取得する日本語Wikipediaページ名",
    )
    parser.add_argument("--skip-wikidata", action="store_true", help="Wikidata取得をスキップ")
    parser.add_argument("--skip-wikipedia", action="store_true", help="Wikipedia取得をスキップ")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    wd_entities: dict[str, dict[str, Any]] = {}
    wp_pages: list[dict[str, Any]] = []

    if not args.skip_wikidata:
        wd_entities = fetch_wikidata_entities(args.wikidata_ids)
    if not args.skip_wikipedia:
        wp_pages = fetch_wikipedia_pages(args.wikipedia_titles)

    snapshot = save_external_outputs(
        args.output_dir,
        wikidata_entities=wd_entities,
        wikipedia_pages=wp_pages,
    )
    print(
        f"取得完了: Wikidata {len(snapshot['wikidata'])}件, "
        f"日本語Wikipedia {len(snapshot['wikipedia_ja'])}件 -> {args.output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
