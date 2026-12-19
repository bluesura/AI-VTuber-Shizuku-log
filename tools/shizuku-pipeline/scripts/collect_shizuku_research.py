"""Collect one public official X account via Weir discovery and FxTwitter detail."""
import argparse
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import backfill_x_from_weir as backfill
from reconstruct_x_from_fxtwitter import BASE, NEW_HEADER
from shizulib import JST

HANDLE = "ShizukuResearch"
PROFILE_URL = f"https://api.weirapp.io/v1/x/users/{HANDLE}"
REPLIES_URL = f"{PROFILE_URL}/replies"
SEARCH_URL = "https://api.weirapp.io/v1/x/search"
OUTPUT_DIR = BASE / "logs" / "twitter(x)" / HANDLE
DEFAULT_WORKDIR = BASE / "outputs" / "x_intake" / "shizuku_research_cache"
DEFAULT_THROUGH = date(2026, 12, 2)
HANDLE_RE = re.compile(r"[A-Za-z0-9_]{1,15}")


def use_handle(handle):
    """Point this process at one official account. The default remains ShizukuResearch."""
    global HANDLE, PROFILE_URL, REPLIES_URL, OUTPUT_DIR
    if not isinstance(handle, str) or not HANDLE_RE.fullmatch(handle):
        raise backfill.CollectionError("対象ハンドルの形式が不正です")
    HANDLE = handle
    PROFILE_URL = f"https://api.weirapp.io/v1/x/users/{HANDLE}"
    REPLIES_URL = f"{PROFILE_URL}/replies"
    OUTPUT_DIR = BASE / "logs" / "twitter(x)" / HANDLE


def default_workdir(handle):
    name = "shizuku_research_cache" if handle == "ShizukuResearch" else f"{handle}_cache"
    return BASE / "outputs" / "x_intake" / name


def safe_meta(status, headers):
    values = {"http": status, "at_jst": backfill.now_jst()}
    for label, name in (("credits", "x-credits-charged"), ("remaining", "x-credits-remaining")):
        value = headers.get(name)
        values[label] = int(value) if value and value.isdigit() else None
    if headers.get("Retry-After"):
        values["retry_after"] = headers["Retry-After"]
    return values


def api_headers():
    key = backfill.os.environ.get("WEIR_API_KEY")
    if not key:
        raise backfill.CollectionError("WEIR_API_KEY が実行プロセスに設定されていません")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def load_profile(workdir):
    status, headers, payload = backfill.request_json(PROFILE_URL, headers=api_headers())
    data = payload.get("data") if isinstance(payload, dict) else None
    event = safe_meta(status, headers)
    if status == 200 and isinstance(data, dict):
        event.update({
            "username": data.get("username"),
            "createdAt": data.get("createdAt"),
            "protected": data.get("protected"),
        })
    backfill.write_atomic(
        workdir / "profile.json",
        (json.dumps(event, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    if status != 200 or not isinstance(data, dict):
        raise backfill.CollectionError(f"Weirプロフィールの取得に失敗しました (HTTP {status})")
    if str(data.get("username", "")).casefold() != HANDLE.casefold():
        raise backfill.CollectionError("Weirプロフィールのユーザー名が対象と一致しません")
    if data.get("protected") is not False:
        raise backfill.CollectionError("対象アカウントが公開状態だと確認できません")
    created_at = data.get("createdAt")
    try:
        created = backfill.parse_utc(created_at)
    except (TypeError, ValueError) as exc:
        raise backfill.CollectionError("プロフィールのcreatedAtを確認できません") from exc
    return created


def month_windows(start, end):
    current = start.replace(day=1)
    while current < end:
        next_month = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
        stop = min(next_month, end)
        yield current, stop
        current = stop


def page_query(start, end):
    return f"from:{HANDLE} -filter:retweets since:{start} until:{end}"


def post_hints(item):
    parent = backfill.post_id(item.get("inReplyToId"))
    quoted = item.get("quotedPost")
    quote = backfill.post_id(quoted.get("id")) if isinstance(quoted, dict) else ""
    return {"parent": parent, "quote": quote}


def parse_search_items(items, start, end):
    ids, hints = {}, {}
    excluded = Counter()
    for item in items:
        if not isinstance(item, dict):
            raise backfill.CollectionError("Weir検索結果に不正な投稿があります")
        author = item.get("author")
        if not isinstance(author, dict) or str(author.get("username", "")).casefold() != HANDLE.casefold():
            excluded["other_author"] += 1
            continue
        if item.get("retweetedPost") or str(item.get("type", "")).upper() == "RETWEET":
            excluded["retweet"] += 1
            continue
        pid = backfill.post_id(item.get("id"))
        try:
            created_at = item["createdAt"]
            if not isinstance(created_at, str):
                raise ValueError("createdAt must be text")
            created = backfill.parse_utc(created_at)
        except (KeyError, TypeError, ValueError) as exc:
            raise backfill.CollectionError("Weir検索結果の投稿IDまたは日時が不正です") from exc
        utc_day = created.astimezone(timezone.utc).date()
        if not pid:
            raise backfill.CollectionError("Weir検索結果の投稿IDまたは日時が不正です")
        if not (start <= utc_day < end):
            excluded["outside_query_utc"] += 1
            continue
        ids[pid] = created.isoformat()
        hint = post_hints(item)
        if hint["parent"] or hint["quote"]:
            hints[pid] = hint
    return ids, hints, dict(excluded)


def search_month(workdir, start, end, headers, refresh_completed=False):
    query = page_query(start, end)
    path = workdir / f"search_{start:%Y-%m}.jsonl"
    pages = [event for event in backfill.read_journal(path)
             if event.get("query") == query and event.get("http") == 200 and "next_cursor" in event]
    cursor = pages[-1]["next_cursor"] if pages else None
    if pages and cursor is None:
        if not refresh_completed:
            return pages
        pages = []
        cursor = None
    seen_cursors = {event.get("next_cursor") for event in pages if event.get("next_cursor")}
    while True:
        body = {"query": query, "sort": "latest", "limit": 100}
        if cursor:
            body["cursor"] = cursor

        def save_retry(http, retry_headers, _payload):
            retry_event = safe_meta(http, retry_headers)
            retry_event.update({"query": query, "retry": True})
            backfill.record(path, retry_event)

        status, response_headers, payload = backfill.request_json(
            SEARCH_URL, json.dumps(body).encode("utf-8"), headers, record_retry=save_retry,
        )
        event = safe_meta(status, response_headers)
        event["query"] = query
        if status != 200:
            backfill.record(path, event)
            message = f"Weir検索 HTTP {status}: {start}〜{end} (UTC、終端を含まない)"
            if status == 402:
                raise backfill.CreditsExhausted(message)
            raise backfill.CollectionError(message)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            backfill.record(path, event)
            raise backfill.CollectionError(f"Weir検索応答の形式を確認できません: {start}〜{end}")
        meta = payload.get("meta")
        if not isinstance(meta, dict) or "nextCursor" not in meta:
            backfill.record(path, event)
            raise backfill.CollectionError(f"Weir検索のページ終端を確認できません: {start}〜{end}")
        next_cursor = meta["nextCursor"]
        if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor
                                        or next_cursor in seen_cursors):
            backfill.record(path, event)
            raise backfill.CollectionError(f"Weir検索カーソルが不正または重複しています: {start}〜{end}")
        ids, hints, excluded = parse_search_items(payload["data"], start, end)
        event.update({
            "returned": len(payload["data"]), "ids": ids, "hints": hints,
            "excluded": excluded, "next_cursor": next_cursor,
        })
        backfill.record(path, event)
        pages.append(event)
        print(f"検索 {start:%Y-%m} HTTP 200 returned={event['returned']} ids={len(ids)} "
              f"credits={event['credits']} more={next_cursor is not None}", flush=True)
        if next_cursor is None:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
        backfill.time.sleep(0.5)
    return pages


def collect_recent_replies(workdir, start, end, headers, searched):
    url = f"{REPLIES_URL}?{urlencode({'limit': 20})}"
    status, response_headers, payload = backfill.request_json(url, headers=headers)
    event = safe_meta(status, response_headers)
    if status != 200:
        backfill.record(workdir / "replies.jsonl", event)
        if status == 402:
            raise backfill.CreditsExhausted(f"Weir返信一覧 HTTP 402: {HANDLE}")
        raise backfill.CollectionError(f"Weir返信一覧 HTTP {status}: {HANDLE}")
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        backfill.record(workdir / "replies.jsonl", event)
        raise backfill.CollectionError("Weir返信一覧の形式を確認できません")
    ids, hints, excluded = parse_search_items(payload["data"], start, end)
    reply_ids = {pid: stamp for pid, stamp in ids.items() if hints.get(pid, {}).get("parent")}
    reply_hints = {pid: hints[pid] for pid in reply_ids if pid in hints}
    missing = sorted(reply_ids.keys() - searched)
    event.update({
        "returned": len(payload["data"]), "reply_ids": reply_ids,
        "hints": reply_hints, "missing_from_search": missing,
        "excluded": excluded,
    })
    backfill.record(workdir / "replies.jsonl", event)
    print(f"返信突合: 最新ページ {len(payload['data'])} 件、対象返信 {len(reply_ids)} 件、"
          f"検索漏れ {len(missing)} 件、credits={event['credits']}", flush=True)
    return event


def discoveries(workdir, windows):
    events = []
    for start, _ in windows:
        for event in backfill.read_journal(workdir / f"search_{start:%Y-%m}.jsonl"):
            if event.get("http") == 200 and "ids" in event:
                events.append(event)
    reply_events = backfill.read_journal(workdir / "replies.jsonl")
    for event in reversed(reply_events):
        if event.get("http") == 200 and "reply_ids" in event:
            events.append({"ids": event["reply_ids"], "hints": event.get("hints", {})})
            break
    found = backfill.discoveries(events)
    aggregate = {"ids": {pid: created.isoformat() for pid, (created, _) in found.items()},
                 "hints": {pid: hint for pid, (_, hint) in found.items() if hint}}
    content = (json.dumps(aggregate, ensure_ascii=False) + "\n").encode("utf-8")
    backfill.write_atomic(workdir / "weir.jsonl", content)
    return found


def annual_destination(created):
    year = created.astimezone(JST).year
    return OUTPUT_DIR / f"{year}.txt"


def credit_total(workdir, windows):
    events = [json.loads((workdir / "profile.json").read_text(encoding="utf-8"))]
    for start, _ in windows:
        events.extend(backfill.read_journal(workdir / f"search_{start:%Y-%m}.jsonl"))
    events.extend(backfill.read_journal(workdir / "replies.jsonl"))
    return sum(event.get("credits") or 0 for event in events), any(
        event.get("credits") is None for event in events if event.get("http") == 200
    )


def monthly_counts(rows, windows):
    counts = Counter(backfill.parse_utc(row[1]).astimezone(JST).strftime("%Y-%m") for row in rows)
    for start, _ in windows:
        counts.setdefault(start.strftime("%Y-%m"), 0)
    return counts


def unresolved_states(found, state):
    excluded = {"ready", "retweet"}
    return {pid: state.get(pid, "not_collected") for pid in found if state.get(pid) not in excluded}


def verify_output(found, workdir):
    state = {event["id"]: event["state"] for event in backfill.read_journal(workdir / "fx.jsonl")}
    for path in sorted(OUTPUT_DIR.glob("*.txt")):
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf") or b"\r" in raw:
            raise backfill.CollectionError(f"{path.name}: BOMなしUTF-8 / LF形式ではありません")
        text = raw.decode("utf-8")
        lines = text.splitlines()
        if not lines or lines[0].split("\t") != NEW_HEADER:
            raise backfill.CollectionError(f"{path.name}: 20列ヘッダーが一致しません")
        rows = [line.split("\t") for line in lines[1:] if line]
        if any(len(row) != 20 or row[2] != HANDLE or row[18] not in backfill.FX_SOURCE_METHODS for row in rows):
            raise backfill.CollectionError(f"{path.name}: 列数・投稿者・source_methodに不正があります")
        dates = [backfill.parse_utc(row[1]) for row in rows]
        if dates != sorted(dates, reverse=True) or len({row[0] for row in rows}) != len(rows):
            raise backfill.CollectionError(f"{path.name}: 降順または一意なpost_idを確認できません")
    return state, unresolved_states(found, state)


def run(args):
    workdir = args.workdir.resolve()
    if backfill.RAW_X_DIR == workdir or backfill.RAW_X_DIR in workdir.parents:
        raise backfill.CollectionError("作業キャッシュをXログのフォルダ内に指定できません")
    workdir.mkdir(parents=True, exist_ok=True)

    created = load_profile(workdir)
    if args.profile_only:
        profile = json.loads((workdir / "profile.json").read_text(encoding="utf-8"))
        print(f"アカウント: @{HANDLE} / 作成日 {profile['createdAt']} / "
              f"protected={profile['protected']} / credits={profile['credits']} / "
              f"remaining={profile['remaining']}")
        return 0
    since = created.date().replace(day=1)
    until = args.through + timedelta(days=1)
    if since >= until:
        raise backfill.CollectionError("プロフィール作成月が収集終端より後です")
    windows = list(month_windows(since, until))
    headers = api_headers()
    for start, end in windows:
        search_month(workdir, start, end, headers, refresh_completed=end == until)
    searched = {pid for start, _ in windows
                for event in backfill.read_journal(workdir / f"search_{start:%Y-%m}.jsonl")
                if event.get("http") == 200
                for pid in event.get("ids", {})}
    collect_recent_replies(workdir, since, until, headers, searched)
    found = discoveries(workdir, windows)

    known, _ = backfill.inventory(HANDLE)
    collect_args = argparse.Namespace(workdir=workdir)
    backfill.collect(collect_args, known, found, handle=HANDLE)
    known, _ = backfill.inventory(HANDLE)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    backfill.merge(collect_args, known, handle=HANDLE)

    state, unresolved = verify_output(found, workdir)
    added = [event["row"] for event in backfill.read_journal(workdir / "fx.jsonl")
             if event.get("state") == "ready"]
    months = monthly_counts(added, windows)
    years = Counter(month[:4] for month in months for _ in range(months[month]))
    charged, missing_credit = credit_total(workdir, windows)
    profile = json.loads((workdir / "profile.json").read_text(encoding="utf-8"))
    print(f"アカウント: @{HANDLE} / 作成日 {profile['createdAt']} / protected={profile['protected']}")
    print("収録件数 (JST):")
    for month, count in sorted(months.items()):
        print(f"  {month}: {count}")
    print("年別件数: " + (" ".join(f"{year}={count}" for year, count in sorted(years.items())) or "0"))
    print(f"Weir消費クレジット: {charged}" + (" (一部応答の請求ヘッダー不明)" if missing_credit else ""))
    print(f"FxTwitter状態: ready={sum(value == 'ready' for value in state.values())} / "
          f"unresolved={len(unresolved)}")
    if unresolved:
        print("未確定IDはキャッシュのfx.jsonlで状態を確認してください。")
        return 2
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handle", default=HANDLE,
                        help="収集する公開公式アカウント（既定: ShizukuResearch）")
    parser.add_argument("--through", type=date.fromisoformat, default=DEFAULT_THROUGH,
                        help="JSTの最終対象日（既定: 2026-12-02、当日を含む）")
    parser.add_argument("--workdir", type=Path, default=None,
                        help="再開可能な匿名化済みキャッシュの場所")
    parser.add_argument("--profile-only", action="store_true",
                        help="プロフィール確認だけを行い、検索・投稿取得はしない")
    args = parser.parse_args(argv)
    try:
        use_handle(args.handle)
        if args.workdir is None:
            args.workdir = default_workdir(HANDLE)
        return run(args)
    except (backfill.CollectionError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"停止: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, backfill.CreditsExhausted) else 1


if __name__ == "__main__":
    sys.exit(main())
