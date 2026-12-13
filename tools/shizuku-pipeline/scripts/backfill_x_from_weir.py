"""Weirでしずくの未収録投稿を調べ、FxTwitterで確定する独立した収集ツール。

リポジトリルートから実行する。
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py inventory
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py audit --stage 1
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py audit --stage 2
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py audit --stage 3
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py audit-search --stage 3
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py audit-collect --stage 3
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py audit-summary
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py search --priority-only
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py collect
  python tools/shizuku-pipeline/scripts/backfill_x_from_weir.py merge

search は WEIR_API_KEY が必要。引数なしの範囲指定では2023年初から調べる。
同じ --workdir の記録で search と collect を再開できる。
"""
import argparse
import csv
import io
import json
import os
import re
import socket
import sys
import time
from collections import Counter
from datetime import date, datetime, time as clock_time, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from reconstruct_x_from_fxtwitter import (
    BASE, NEW_HEADER, RAW_X_DIR, URL_RE, anonymize_handle, anonymize_text, extract_fx_body,
    extract_fx_media, load_whitelist, sanitize_cell,
)
from shizulib import JST, SHIZUKU_X_HANDLE, X_EMPTY_RECORDS, x_log_files, x_status_id

HANDLE = SHIZUKU_X_HANDLE
PRIORITY_START = date(2023, 4, 1)
PRIORITY_END = date(2023, 12, 1)
DAY = timedelta(days=1)
WEIR_SEARCH = "https://api.weirapp.io/v1/x/search"
FX_API = "https://api.fxtwitter.com/2"
OUTPUT = BASE / "outputs" / "x-weir-backfill"
AUDIT_OUTPUT = BASE / "outputs" / "x_intake" / "weir_audit_cache"
AUDIT_START = date(2023, 1, 1)
AUDIT_END = date(2026, 12, 3)
STAGE_RANGES = {
    1: ((PRIORITY_START, PRIORITY_END),),
    2: ((AUDIT_START, PRIORITY_START), (PRIORITY_END, date(2026, 1, 1))),
    3: ((date(2026, 1, 1), AUDIT_END),),
}
WEEKLY_THRESHOLD = 100
FX_SOURCE_METHODS = {"weir+fx", "google+fx"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(NoRedirect())


class CollectionError(Exception):
    pass


class CreditsExhausted(CollectionError):
    pass


class UnverifiedPost(ValueError):
    pass


def now_jst():
    return datetime.now(JST).isoformat(timespec="milliseconds")


def post_id(value):
    value = str(value)
    return value if re.fullmatch(r"[0-9]+", value) else ""


def parse_utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("日時にタイムゾーンがありません")
    return parsed


def inventory(handle=None):
    handle = handle or HANDLE
    known = set()
    target_dates = {}
    for path in x_log_files(RAW_X_DIR):
        source = path.read_bytes().decode("utf-8-sig")
        if source.strip() in X_EMPTY_RECORDS:
            continue
        lines = source.split("\n")
        header = lines[0].rstrip("\r").split("\t")
        target_file = RAW_X_DIR / handle in path.parents
        if target_file and header != NEW_HEADER:
            raise CollectionError(f"{path.name}: 対象TSVのヘッダーが20列仕様と一致しません")
        if not {"post_id", "URL"}.intersection(header):
            continue
        for number, line in enumerate(lines[1:], 2):
            if not line.strip():
                continue
            cells = next(csv.reader([line.rstrip("\r")], delimiter="\t", strict=True))
            row = dict(zip(header, cells))
            pid = post_id(row.get("post_id")) or x_status_id(row.get("URL", ""))
            if not pid or pid in known or len(cells) != len(header):
                raise CollectionError(f"{path.name}:{number}: TSVの列数または投稿IDが不正です")
            known.add(pid)
            if target_file:
                if row["author"] != handle:
                    raise CollectionError(f"{path.name}:{number}: 投稿者が一致しません")
                target_dates[pid] = parse_utc(row["date_utc"])
    return known, target_dates


def month_windows(start, end):
    while start < end:
        next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        stop = min(next_month, end)
        yield start, stop
        start = stop


def search_windows(start, end, priority_only):
    first = max(start, PRIORITY_START - DAY)
    last = min(end, PRIORITY_END)
    if first < last:
        yield from month_windows(first, last)
        # 月検索の再確認。各月内を最大7日で区切る。
        for begin, stop in month_windows(max(first, PRIORITY_START), last):
            if (stop - begin).days <= 7:
                continue
            while begin < stop:
                week_end = min(begin + timedelta(days=7), stop)
                yield begin, week_end
                begin = week_end
    if not priority_only:
        if first >= last:
            yield from month_windows(start, end)
        else:
            yield from month_windows(start, first)
            yield from month_windows(last, end)


def retry_delay(value, received):
    if value and value.isdigit():
        return int(value)
    if value:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - received)
        except (TypeError, ValueError):
            pass
    return 60


def request_json(url, data=None, headers=None, record_retry=None):
    request = Request(url, data=data, headers={
        "Accept": "application/json", "User-Agent": "ShizukuArchive-X-backfill/1.0", **(headers or {})
    })
    dns_retry_count = 0
    dns_retry_delays = (5, 15)
    for attempt in range(8):
        while True:
            try:
                response = OPENER.open(request, timeout=60)
                break
            except HTTPError as exc:
                response = exc
                break
            except (URLError, TimeoutError) as exc:
                if (isinstance(exc, URLError) and isinstance(exc.reason, socket.gaierror)
                        and dns_retry_count < len(dns_retry_delays)):
                    delay = dns_retry_delays[dns_retry_count]
                    dns_retry_count += 1
                    print(f"DNS名前解決失敗: {delay}秒後に再試行 ({dns_retry_count}/2)", flush=True)
                    time.sleep(delay)
                    continue
                raise CollectionError(f"通信失敗 ({type(exc).__name__}): {url}") from exc
        with response:
            status = response.code
            try:
                payload = json.load(response)
            except (ValueError, UnicodeError):
                payload = None
            if status not in {429, 503, 504} or attempt >= (7 if status == 429 else 3):
                return status, response.headers, payload
            retry_after = response.headers.get("Retry-After")
            if record_retry:
                record_retry(status, response.headers, payload)
        delay = retry_delay(retry_after, time.time())
        print(f"HTTP {status}: {delay:.0f}秒待機", flush=True)
        time.sleep(delay)


def read_journal(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def record(path, event):
    previous = path.read_bytes() if path.exists() else b""
    line = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
    write_atomic(path, previous + line)


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def query_for(start, end):
    return f"from:{HANDLE} -filter:retweets since:{start} until:{end}"


def window_query(start, end, inclusive_until=False):
    # Weir includes the whole UTC date in until:. Older cache entries used
    # one extra day in the query and filtered it out after receiving the page.
    return query_for(start, end - DAY if inclusive_until else end)


def window_pages(events, start, end):
    return [e for e in events if "next_cursor" in e and e["http"] == 200
            and "refresh_since" not in e
            and e["query"] == window_query(start, end, "utc_end" in e)
            and e.get("utc_end", end.isoformat()) == end.isoformat()]


def page_event(query, status, headers, payload):
    event = {"query": query, "at_jst": now_jst(), "http": status}
    for label, name in (("credits", "x-credits-charged"), ("remaining", "x-credits-remaining"),
                        ("rate_remaining", "ratelimit-remaining")):
        value = headers.get(name)
        event[label] = int(value) if value and value.isdigit() else None
    if headers.get("Retry-After"):
        event["retry_after"] = headers["Retry-After"]
    if status != 200 and isinstance(payload, dict):
        error = payload.get("error") or {}
        event["error_code"] = error.get("code")
        details = error.get("details") or {}
        for name in ("reason", "available", "required", "freeCreditsRenewAt"):
            if name in details:
                event[name] = details[name]
    return event


def search(args, known, jobs=None, refresh_since=None):
    api_key = os.environ.get("WEIR_API_KEY")
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    staged = jobs is not None
    if jobs is None:
        jobs = [(start, end, args.workdir / "weir.jsonl")
                for start, end in search_windows(args.since, args.until, args.priority_only)]
    for start, end, path in jobs:
        events = read_journal(path)
        if refresh_since is None:
            pages = window_pages(events, start, end)
        else:
            pages = [e for e in events if e.get("refresh_since") == refresh_since and "next_cursor" in e]
        cursor = pages[-1]["next_cursor"] if pages else None
        if pages and cursor is None:
            continue
        if not api_key:
            raise CollectionError("WEIR_API_KEY が実行プロセスに設定されていません")
        cursors = {page["next_cursor"] for page in pages}
        utc_end = pages[0].get("utc_end") if pages else end.isoformat() if staged else None
        query = window_query(start, end, utc_end is not None)

        def response_event(status, response_headers, payload):
            event = page_event(query, status, response_headers, payload)
            if utc_end is not None:
                event["utc_end"] = utc_end
            if refresh_since is not None:
                event["refresh_since"] = refresh_since
            return event

        while True:
            body = {"query": query, "sort": "latest", "limit": 20}
            if refresh_since is not None:
                cutoff = datetime.combine(AUDIT_END, clock_time.min, tzinfo=JST)
                body.update(since=refresh_since, until=cutoff.astimezone(timezone.utc).isoformat())
            if cursor:
                body["cursor"] = cursor
            status, response_headers, payload = request_json(
                WEIR_SEARCH, json.dumps(body).encode("utf-8"), headers,
                record_retry=lambda http, headers, payload: record(path, response_event(http, headers, payload)),
            )
            event = response_event(status, response_headers, payload)
            if status != 200:
                record(path, event)
                message = f"Weir HTTP {status}: {start}〜{end}（UTC、終端を含まない）"
                if status == 402:
                    raise CreditsExhausted(message)
                raise CollectionError(message)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                record(path, event)
                raise CollectionError(f"Weir 検索結果の形式を確認できません: {start}〜{end}")
            data = payload["data"]
            meta = payload.get("meta")
            if not isinstance(meta, dict) or "nextCursor" not in meta:
                record(path, event)
                raise CollectionError(f"Weir ページの終端を確認できません: {start}〜{end}")
            next_cursor = meta["nextCursor"]
            if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor or next_cursor in cursors):
                record(path, event)
                raise CollectionError(f"Weir カーソルが不正または重複しています: {start}〜{end}")
            ids = {}
            hints = {}
            excluded = Counter()
            for item in data:
                pid = post_id(item.get("id")) if isinstance(item, dict) else ""
                try:
                    if not pid:
                        raise ValueError("投稿IDを確認できません")
                    created = item["createdAt"]
                    created_at = parse_utc(created)
                    utc_date = created_at.astimezone(timezone.utc).date()
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    record(path, event)
                    raise CollectionError(f"Weir 投稿日時またはIDが不正です: {start}〜{end}") from exc
                if (item.get("author") or {}).get("username", "").lower() != HANDLE.lower():
                    excluded["other_author"] += 1
                    continue
                if item.get("retweetedPost") or str(item.get("type", "")).upper() == "RETWEET":
                    excluded["retweet"] += 1
                    continue
                if not (start <= utc_date < end):
                    excluded["outside_query_utc"] += 1
                    continue
                if refresh_since is not None and not (parse_utc(refresh_since) <= created_at < cutoff):
                    excluded["outside_refresh"] += 1
                    continue
                ids[pid] = created
                parent = post_id(item.get("inReplyToId"))
                quote = post_id((item.get("quotedPost") or {}).get("id"))
                if parent or quote:
                    hints[pid] = {"parent": parent, "quote": quote}
            event.update(next_cursor=next_cursor, returned=len(data), ids=ids, hints=hints, excluded=excluded)
            if event["credits"] is None:
                event["estimated_credits"] = 1 + len(data)
            record(path, event)
            print(f"{start}..{end} HTTP {status} returned={len(data)} "
                  f"in_scope={len(ids)} unknown={len(ids.keys() - known)} "
                  f"credits={event['credits']} remaining={event['remaining']} next={next_cursor is not None}",
                  flush=True)
            if next_cursor is None:
                break
            cursors.add(next_cursor)
            cursor = next_cursor
            time.sleep(0.5)


def fx_request(endpoint, pid, calls):
    def save_call(status, headers, payload):
        code = payload.get("code") if isinstance(payload, dict) else None
        calls.append({"endpoint": endpoint, "http": status, "code": code, "at_jst": now_jst()})
        return code

    status, headers, payload = request_json(f"{FX_API}/{endpoint}/{pid}", record_retry=save_call)
    code = save_call(status, headers, payload)
    unavailable = {401, 403, 404, 410}
    if status in unavailable or (status == 200 and code in unavailable):
        return None
    if status != 200 or code != 200:
        raise CollectionError(f"FxTwitter {endpoint} {pid}: HTTP {status}, JSON code {code!r}")
    return payload


def screen_name(tweet):
    return (tweet.get("author") or {}).get("screen_name") or ""


def reply_relation(tweet):
    parent = tweet.get("replying_to")
    if isinstance(parent, dict):
        return post_id(parent.get("status")), parent.get("screen_name") or ""
    return post_id(tweet.get("replying_to_status")), parent or ""


def complete_reply(pid, parent_id, parent_name, search_parent, calls, handle=None):
    handle = handle or HANDLE
    for endpoint in ("thread", "conversation"):
        payload = fx_request(endpoint, pid, calls)
        if payload is None:
            continue
        items = [payload.get("status"), *(payload.get("thread") or []), *(payload.get("replies") or [])]
        statuses = {post_id(item.get("id")): item for item in items
                    if isinstance(item, dict) and item.get("type") == "status"}
        focal = statuses.get(pid)
        if focal and screen_name(focal).lower() == handle.lower():
            found_id, found_name = reply_relation(focal)
            if not parent_id or not found_id or found_id == parent_id:
                parent_id = parent_id or found_id
                parent_name = parent_name or found_name
        if not parent_id and search_parent in statuses:
            candidate_name = screen_name(statuses[search_parent])
            if candidate_name and (not parent_name or candidate_name.lower() == parent_name.lower()):
                parent_id, parent_name = search_parent, candidate_name
        if parent_id and not parent_name and parent_id in statuses:
            parent_name = screen_name(statuses[parent_id])
        if parent_id and parent_name:
            break
    return parent_id, parent_name


def build_row(pid, discovered, hint, tweet, whitelist, calls, handle=None, source_method="weir+fx"):
    handle = handle or HANDLE
    if source_method not in FX_SOURCE_METHODS:
        raise UnverifiedPost("未定義の取得経路です")
    if source_method == "weir+fx" and discovered is None:
        raise UnverifiedPost("Weirの発見時の投稿日時がありません")
    created_timestamp = tweet.get("created_timestamp")
    if type(created_timestamp) is not int:
        raise UnverifiedPost("投稿日時がありません")
    created = datetime.fromtimestamp(created_timestamp, timezone.utc)
    if discovered is not None and int(discovered.timestamp()) != created_timestamp:
        raise UnverifiedPost("Weirと投稿日時が一致しません")
    successful_call = next((call for call in calls if call.get("http") == 200 and call.get("code") == 200), calls[0])
    snapshot = successful_call["at_jst"][:10]
    text, urls = extract_fx_body(tweet)
    text = anonymize_text(text, whitelist)
    urls = [anonymize_text(url, whitelist) for url in urls]
    urls = list(dict.fromkeys(url for url in urls if urlsplit(url).scheme in {"http", "https"}))

    quote = tweet.get("quote") or {}
    quote_id = post_id(quote.get("id"))
    quote_name = screen_name(quote)
    quote_text = ""
    if quote_name.lower() in whitelist:
        quote_text = anonymize_text(extract_fx_body(quote)[0], whitelist)

    parent_id, parent_name = reply_relation(tweet)
    search_parent = hint.get("parent", "")
    is_reply = bool(parent_id or parent_name or search_parent)
    if is_reply and not (parent_id and parent_name):
        parent_id, parent_name = complete_reply(pid, parent_id, parent_name, search_parent, calls, handle)
    if quote_id or hint.get("quote"):
        kind = "QUOTE_RETWEET"
    elif is_reply:
        kind = "REPLY"
    else:
        kind = "CONTEXT_TWEET"

    counts = [tweet.get(key) for key in ("likes", "reposts", "replies", "views")]
    metrics = [str(count) if type(count) is int and count >= 0 else "" for count in counts]
    flags = []
    if is_reply and not parent_id:
        flags.append("missing_parent")
    if any(not metric for metric in metrics[:3]):
        flags.append("count_uncertain")
    if any(urlsplit(url).hostname == "t.co" or "…" in url
           for url in (*urls, *URL_RE.findall(quote_text))):
        flags.append("short_url")
    media = [anonymize_text(url, whitelist) for url in extract_fx_media(tweet)]
    row = [
        pid, created.isoformat(timespec="milliseconds").replace("+00:00", "Z"), handle, kind,
        text, " ".join(urls), quote_id, anonymize_handle(quote_name, whitelist), quote_text,
        parent_id, anonymize_handle(parent_name, whitelist),
        " ".join(url for url in media if urlsplit(url).scheme in {"http", "https"}),
        *metrics, snapshot, snapshot if any(metrics) else "", source_method, "|".join(flags),
    ]
    return [sanitize_cell(cell) for cell in row]


def discoveries(pages):
    found = {}
    for page in pages:
        for pid, value in page.get("ids", {}).items():
            created = parse_utc(value)
            if pid in found and found[pid][0] != created:
                raise CollectionError(f"Weir {pid}: 複数ページで投稿日時が一致しません")
            hint = page.get("hints", {}).get(pid, {})
            if pid not in found or hint:
                found[pid] = (created, hint)
    return found


def collect(args, known, found=None, *, handle=None, source_method="weir+fx", retry_unavailable=False):
    handle = handle or HANDLE
    if source_method not in FX_SOURCE_METHODS:
        raise CollectionError("未定義の取得経路です")
    if found is None:
        found = discoveries(read_journal(args.workdir / "weir.jsonl"))
    path = args.workdir / "fx.jsonl"
    states = {event["id"]: event["state"] for event in read_journal(path)}
    retryable = {"error", "unavailable"} if retry_unavailable else {"error"}
    done = {pid for pid, state in states.items() if state not in retryable}
    pending = sorted(found.keys() - known - done, key=lambda pid: (found[pid][0] is None, found[pid][0], pid))
    whitelist = load_whitelist()
    if handle.lower() not in whitelist:
        raise CollectionError("X匿名化ホワイトリストを確認できません")
    for index, pid in enumerate(pending, 1):
        created, hint = found[pid]
        event = {"id": pid, "calls": []}
        try:
            payload = fx_request("status", pid, event["calls"])
            tweet = payload.get("status") if payload is not None else None
            if tweet is None or tweet.get("type") == "tombstone":
                event["state"] = "unavailable"
            elif tweet.get("reposted_by") or str(tweet.get("type", "")).upper() == "RETWEET":
                event["state"] = "retweet"
            elif (tweet.get("type") != "status" or tweet.get("provider") != "twitter"
                  or post_id(tweet.get("id")) != pid or screen_name(tweet).lower() != handle.lower()):
                event["state"] = "identity_mismatch"
            elif (tweet.get("author") or {}).get("protected") is True:
                event["state"] = "protected"
            else:
                event["row"] = build_row(pid, created, hint, tweet, whitelist, event["calls"], handle, source_method)
                event["state"] = "ready"
                missing = []
                if event["row"][9] and not event["row"][10]:
                    missing.append("reply_to_author")
                if hint.get("quote") and not event["row"][6]:
                    missing.append("quote_post_id")
                if event["row"][6] and not event["row"][7]:
                    missing.append("quote_author")
                if missing:
                    event["missing"] = missing
        except (ValueError, OverflowError) as exc:
            event["state"] = "error"
            event["reason"] = str(exc) if isinstance(exc, UnverifiedPost) else "取得したフィールドを検証できません"
        except CollectionError:
            record(path, {**event, "state": "error"})
            raise
        record(path, event)
        print(f"FxTwitter {index}/{len(pending)} {pid} {event['state']} "
              + " ".join(f"{call['endpoint']}={call['http']}/{call['code']}" for call in event["calls"]),
              flush=True)
        time.sleep(0.4)


def destination(created, handle=None):
    handle = handle or HANDLE
    year = created.year
    if handle == SHIZUKU_X_HANDLE and year == 2026:
        name = "202601-05.txt" if created.month <= 5 else "202606-12.txt"
    else:
        name = f"{year}.txt"
    return RAW_X_DIR / handle / name


def merge(args, known, *, handle=None, only_ids=None):
    handle = handle or HANDLE
    grouped = {}
    whitelist = load_whitelist()
    for event in read_journal(args.workdir / "fx.jsonl"):
        if (event["state"] != "ready" or event["id"] in known
                or (only_ids is not None and event["id"] not in only_ids)):
            continue
        cells = event["row"]
        if (len(cells) != len(NEW_HEADER) or cells[0] != event["id"] or not post_id(cells[0])
                or cells[2] != handle or cells[3] not in {"CONTEXT_TWEET", "QUOTE_RETWEET", "REPLY"}
                or cells[18] not in FX_SOURCE_METHODS or any(re.search(r"[\t\r\n]", cell) for cell in cells)):
            raise CollectionError(f"{event['id']}: 追加行がTSVの仕様と一致しません")
        if (any(anonymize_handle(cells[i], whitelist) != cells[i] for i in (7, 10))
                or (cells[8] and cells[7].lower() not in whitelist)):
            raise CollectionError(f"{event['id']}: 引用先・返信先の匿名化を確認できません")
        created = parse_utc(cells[1]).astimezone(JST)
        grouped.setdefault(destination(created, handle), []).append(cells)
        known.add(event["id"])

    plans = {}
    for path, additions in grouped.items():
        before = path.read_bytes() if path.exists() else None
        source = (before or b"").decode("utf-8")
        if source.strip() in X_EMPTY_RECORDS:
            lines = []
        else:
            if "\r" in source or source.split("\n", 1)[0].split("\t") != NEW_HEADER:
                raise CollectionError(f"{path.name}: 既存TSVがBOMなしUTF-8 / LF / 20列の仕様と一致しません")
            lines = source.rstrip("\n").split("\n")[1:]
        buffer = io.StringIO(newline="")
        csv.writer(buffer, delimiter="\t", lineterminator="\n").writerows(additions)
        lines.extend(buffer.getvalue().rstrip("\n").split("\n"))
        lines.sort(key=lambda line: parse_utc(line.split("\t", 2)[1]), reverse=True)
        checked = set()
        for row in csv.reader(lines, delimiter="\t", strict=True):
            if len(row) != len(NEW_HEADER) or not post_id(row[0]) or row[0] in checked or row[2] != handle:
                raise CollectionError(f"{path.name}: マージ結果の列数、投稿IDまたは投稿者が不正です")
            checked.add(row[0])
        after = ("\t".join(NEW_HEADER) + "\n" + "\n".join(lines) + "\n").encode("utf-8")
        plans[path] = before, after

    for path, (before, after) in plans.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(after)
        try:
            current = path.read_bytes() if path.exists() else None
            if current != before:
                raise CollectionError(f"{path.name}: マージ準備中に変更されました")
            temp.replace(path)
            if path.read_bytes() != after:
                raise CollectionError(f"{path.name}: マージの書き込み検証に失敗しました")
        finally:
            temp.unlink(missing_ok=True)
        months = Counter(parse_utc(row[1]).astimezone(JST).strftime("%Y-%m") for row in grouped[path])
        print(f"{path.name}: " + " ".join(f"{month} +{count}" for month, count in sorted(months.items())))
    print(f"追加 {sum(map(len, grouped.values()))} 件")


def summarize(args, target_dates):
    pages = read_journal(args.workdir / "weir.jsonl")
    found = discoveries(pages)
    state = {event["id"]: event["state"] for event in read_journal(args.workdir / "fx.jsonl")}
    finished = {page["query"] for page in pages if "next_cursor" in page and page["next_cursor"] is None}
    windows = list(search_windows(args.since, args.until, args.priority_only))
    planned = {f"from:{HANDLE} -filter:retweets since:{start} until:{end}" for start, end in windows}
    print(f"完了検索区間 {len(finished & planned)}/{len(windows)} / 記録済みAPI応答 {len(pages)}")
    print("Weir credits: "
          f"{sum(p['credits'] if p['credits'] is not None else p.get('estimated_credits', 0) for p in pages)}")
    print("年月\t収録済み\t検索一致\t検索時は未収録\tFx確定\tFx未確定")
    since = max(args.since, PRIORITY_START) if args.priority_only else args.since
    until = min(args.until, PRIORITY_END) if args.priority_only else args.until
    for start, _ in month_windows(since, until):
        month = start.strftime("%Y-%m")
        known_month = {pid for pid, dt in target_dates.items() if dt.astimezone(JST).isoformat()[:7] == month}
        found_month = {pid for pid, (dt, _) in found.items() if dt.astimezone(JST).isoformat()[:7] == month}
        new_month = {pid for pid in found_month if pid not in known_month or pid in state}
        ready = sum(state.get(pid) == "ready" for pid in new_month)
        print(f"{month}\t{len(known_month - new_month)}\t{len(found_month - new_month)}"
              f"\t{len(new_month)}\t{ready}\t{len(new_month) - ready}")


def stage_dir(root, stage):
    return root / f"stage{stage}"


def scope(dt, stage):
    day = dt.astimezone(JST).date()
    return any(start <= day < end for start, end in STAGE_RANGES[stage])


def month_key(dt):
    return dt.strftime("%Y-%m")


def recheck_days(root, stage):
    manifest = stage_dir(root, stage) / "recheck-days.json"
    if not manifest.is_file():
        return []
    values = json.loads(manifest.read_text(encoding="utf-8"))
    return sorted({date.fromisoformat(value) for value in values}, reverse=True)


def audit_jobs(root, stage, baseline):
    # Each UTC day belongs to one query window. Adjacent stages share border
    # results by post ID and actual JST timestamp, without another API call.
    ranges = STAGE_RANGES[stage]
    rechecks = recheck_days(root, stage)
    if stage == 2:
        ranges = ranges[::-1]  # Check the low-activity years before the busy March 2023 queries.
    for first, last in ranges:
        if first == AUDIT_START:
            yield first - DAY, first, stage_dir(root, stage) / "2023-01.jsonl"
        if stage == 1:
            yield first - DAY, first, stage_dir(root, stage) / "2023-04.jsonl"
        months = list(month_windows(first, last))
        if stage == 3:
            months.reverse()  # Check recent posts first if the budget runs out.
        for start, end in months:
            month = month_key(start)
            path = stage_dir(root, stage) / f"{month}.jsonl"
            if end == PRIORITY_START:
                end -= DAY  # March 31 UTC is in the Stage 1 boundary query.
            span = timedelta(days=7) if baseline.get(month, 0) >= WEEKLY_THRESHOLD else end - start
            windows = []
            while start < end:
                stop = min(start + span, end)
                windows.append((start, stop, path))
                start = stop
            for begin, stop, monthly_path in reversed(windows) if stage == 3 else windows:
                yield begin, stop, monthly_path
                if stop - begin > DAY:
                    for day in rechecks:
                        if begin <= day < stop:
                            yield day, day + DAY, monthly_path


def migrate_stage1_cache(root, baseline):
    if root != AUDIT_OUTPUT or not (OUTPUT / "weir.jsonl").is_file():
        return
    marker = root / "legacy-stage1-imported"
    if marker.exists():
        return
    paths = {query_for(start, end): path for start, end, path in audit_jobs(root, 1, baseline)}
    for event in read_journal(OUTPUT / "weir.jsonl"):
        query = event["query"]
        if query in paths:
            path = paths[query]
        else:
            begin = query.split(" since:", 1)[1].split()[0]
            if not PRIORITY_START <= date.fromisoformat(begin) < PRIORITY_END:
                continue
            path = stage_dir(root, 1) / f"{begin[:7]}.jsonl"
        if event not in read_journal(path):
            record(path, event)
    write_atomic(marker, b"Imported legacy Weir search results\n")


def audit_pages(root, stage):
    return [page for path in sorted(stage_dir(root, stage).glob("????-??.jsonl"))
            for page in read_journal(path)]


def latest_snapshot(events):
    original = window_pages(events, AUDIT_END - 2 * DAY, AUDIT_END)
    if not original or original[-1]["next_cursor"] is not None:
        return None
    by_refresh = {}
    for event in events:
        if "refresh_since" in event and "next_cursor" in event:
            by_refresh.setdefault(event["refresh_since"], []).append(event)
    complete = [original, *(pages for pages in by_refresh.values() if pages[-1]["next_cursor"] is None)]
    return max(parse_utc(pages[0]["at_jst"]) for pages in complete)


def audit_summary(root, baseline, target_dates, show_months=True):
    pages = {stage: audit_pages(root, stage) for stage in STAGE_RANGES}
    found = discoveries([page for group in pages.values() for page in group])
    covered = set()
    pending_days = set()
    pending = ["stage\t検索開始 (UTC)\t検索終端 (UTC、含まない)\t取得済みページ"]
    for stage in STAGE_RANGES:
        for start, end, _ in audit_jobs(root, stage, baseline):
            window = window_pages(pages[stage], start, end)
            if window and window[-1]["next_cursor"] is None:
                covered.update(start + i * DAY for i in range((end - start).days))
            else:
                pending.append(f"{stage}\t{start}\t{end}\t{len(window)}")
                pending_days.update(start + i * DAY for i in range((end - start).days))
    covered.difference_update(pending_days)
    latest = latest_snapshot(pages[3])
    cutoff = datetime.combine(AUDIT_END, clock_time.min, tzinfo=JST)
    late_gap = latest is not None and latest < cutoff
    if late_gap:
        start = latest.astimezone(timezone.utc).isoformat(timespec="seconds")
        end = cutoff.astimezone(timezone.utc).isoformat(timespec="seconds")
        pending.append(f"3\t{start}\t{end}\t0")

    lines = ["stage\t月\t検索完了 (JST)\t初回収録数\tWeirで取得した有効ID\t追加済み\t未確定"]
    totals = []
    for stage, ranges in STAGE_RANGES.items():
        fx = {e["id"]: e for e in read_journal(stage_dir(root, stage) / "fx.jsonl")}
        added = complete = months = 0
        for first, last in ranges:
            for start, end in month_windows(first, last):
                month = month_key(start)
                month_ids = {pid for pid, (dt, _) in found.items()
                             if month_key(dt.astimezone(JST)) == month and scope(dt, stage)}
                committed = sum(pid in target_dates and e["state"] == "ready"
                                for pid, e in fx.items() if pid in month_ids)
                unresolved = sum(pid not in target_dates and fx.get(pid, {}).get("state") != "retweet"
                                 for pid in month_ids)
                required = {start - DAY + i * DAY for i in range((end - start).days + 1)}
                missing = len(required - covered)
                gaps = [f"UTC {missing}日分の検索終端未確認"] if missing else []
                late = stage == 3 and end == AUDIT_END and late_gap
                if late:
                    stamp = latest.astimezone(JST).strftime("%m-%d %H:%M:%S")
                    gaps.append(f"{stamp} JST 以降の差分未確認")
                status = f"未完了（{'、'.join(gaps)}）" if gaps else "完了"
                lines.append(f"{stage}\t{month}\t{status}\t{baseline.get(month, 0)}"
                             f"\t{len(month_ids)}\t{committed}\t{unresolved}")
                added += committed
                complete += not gaps
                months += 1
        charged = sum(p.get("credits") or 0 for p in pages[stage])
        estimated = sum(p.get("estimated_credits", 0) for p in pages[stage] if p.get("credits") is None)
        remaining = [p for p in pages[stage] if p.get("remaining") is not None]
        last_balance = max(remaining, key=lambda p: p["at_jst"])["remaining"] if remaining else None
        stop = [p for p in pages[stage] if p["http"] == 402]
        ren = max(stop, key=lambda p: p["at_jst"]) if stop else {}
        totals.append(f"Stage {stage}: {complete}/{months}月完了、追加 {added}件、消費 {charged}"
                      + (f" + 推計 {estimated}" if estimated else "")
                      + (f"、最後の残数ヘッダー {last_balance}" if last_balance is not None else "")
                      + (f"、HTTP 402記録あり ({ren.get('reason', '不明')})" if stop else ""))
    for name, report in (("summary.tsv", lines), ("pending.tsv", pending), ("stage-summary.txt", totals)):
        write_atomic(root / name, ("\n".join(report) + "\n").encode("utf-8"))
    print("\n".join(totals + [""] + lines if show_months else totals))


def search_stage(args, known, baseline):
    root = args.workdir
    stage = args.stage
    jobs = list(audit_jobs(root, stage, baseline))
    stage_pages = {number: audit_pages(root, number) for number in STAGE_RANGES}
    previous = [page for pages in stage_pages.values() for page in pages]
    latest = max(reversed(previous), key=lambda page: page["at_jst"], default=None)
    if latest and latest["http"] in {429, 503, 504}:
        received = parse_utc(latest["at_jst"]).timestamp()
        delay = received + retry_delay(latest.get("retry_after"), received) - time.time()
        windows = (window_pages(stage_pages[stage], start, end) for start, end, _ in jobs)
        if delay > 0 and any(not pages or pages[-1]["next_cursor"] is not None for pages in windows):
            print(f"前回のHTTP {latest['http']}の待機を再開: {delay:.0f}秒", flush=True)
            time.sleep(delay)
    search(args, known, jobs)


def refresh_latest(args, known):
    start = AUDIT_END - 2 * DAY
    path = stage_dir(args.workdir, 3) / f"{month_key(AUDIT_END - DAY)}.jsonl"
    latest = latest_snapshot(read_journal(path))
    if latest is None:
        raise CollectionError("直近月の初回検索を完了してから差分を検索してください")
    since = latest.astimezone(timezone.utc).isoformat(timespec="seconds")
    cutoff = datetime.combine(AUDIT_END, clock_time.min, tzinfo=JST)
    if parse_utc(since) < cutoff:
        search(args, known, [(start, AUDIT_END, path)], refresh_since=since)


def finish_stage(root, stage, collect_new):
    pages = [page for number in STAGE_RANGES for page in audit_pages(root, number)]
    found = {pid: (dt, hint) for pid, (dt, hint) in discoveries(pages).items() if scope(dt, stage)}
    stage_args = argparse.Namespace(workdir=stage_dir(root, stage))
    try:
        if collect_new:
            known, _ = inventory()
            collect(stage_args, known, found)
    finally:
        known, _ = inventory()
        merge(stage_args, known)


def audit(args, known, target_dates):
    root = args.workdir
    snapshot = root / "baseline-months.json"
    if not snapshot.exists():
        counts = Counter(month_key(dt.astimezone(JST)) for dt in target_dates.values())
        content = json.dumps(dict(sorted(counts.items())), indent=2) + "\n"
        write_atomic(snapshot, content.encode("utf-8"))
    baseline = json.loads(snapshot.read_text(encoding="utf-8"))
    migrate_stage1_cache(root, baseline)
    if args.step == "audit-summary":
        audit_summary(root, baseline, target_dates)
        return 0
    if args.step == "audit-latest":
        refresh_latest(args, known)
        return 0
    error = None
    if args.step != "audit-collect":
        try:
            search_stage(args, known, baseline)
        except (CollectionError, KeyboardInterrupt) as exc:
            error = exc
            print(f"Weir検索停止: {exc or '中断'}", file=sys.stderr, flush=True)
    try:
        if args.step != "audit-search":
            finish_stage(root, args.stage, not isinstance(error, KeyboardInterrupt))
    finally:
        _, target_dates = inventory()
        audit_summary(root, baseline, target_dates, show_months=False)
    return 2 if isinstance(error, CreditsExhausted) else int(error is not None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    audit_steps = {"audit", "audit-search", "audit-collect"}
    parser.add_argument("step", choices=("inventory", "search", "collect", "merge", "summary", "audit",
                                         "audit-search", "audit-collect", "audit-summary", "audit-latest"))
    parser.add_argument("--since", type=date.fromisoformat, default=date(2023, 1, 1))
    parser.add_argument("--until", type=date.fromisoformat, default=datetime.now(JST).date() + DAY,
                        help="UTCの検索終端。この日は含みません")
    parser.add_argument("--priority-only", action="store_true")
    parser.add_argument("--stage", type=int, choices=STAGE_RANGES)
    parser.add_argument("--workdir", type=Path,
                        help="検索ページと取得結果の再開記録")
    args = parser.parse_args()
    if (args.step in audit_steps) != (args.stage is not None):
        parser.error("audit / audit-search / audit-collect には --stage が必要です")
    if args.since >= args.until:
        parser.error("--since は --until より前にしてください")
    staged = args.step in audit_steps or args.step in {"audit-summary", "audit-latest"}
    args.workdir = (BASE / (args.workdir or (AUDIT_OUTPUT if staged else OUTPUT))).resolve()
    if args.workdir == RAW_X_DIR or RAW_X_DIR in args.workdir.parents:
        parser.error("収録済みXログのフォルダを作業先には指定できません")
    try:
        known, target_dates = inventory()
        if staged:
            return audit(args, known, target_dates)
        if args.step == "inventory":
            counts = Counter(dt.astimezone(JST).strftime("%Y-%m") for dt in target_dates.values())
            for start, _ in month_windows(args.since, args.until):
                month = start.strftime("%Y-%m")
                print(f"{month}\t{counts[month]}")
            print(f"{HANDLE}: {len(target_dates)} unique post IDs")
        elif args.step == "search":
            search(args, known)
        elif args.step == "collect":
            collect(args, known)
        elif args.step == "merge":
            merge(args, known)
        else:
            summarize(args, target_dates)
    except (CollectionError, OSError, ValueError, csv.Error) as exc:
        print(f"停止: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
