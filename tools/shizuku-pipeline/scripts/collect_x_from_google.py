"""Google検索を補助的な投稿ID発見経路として利用する（検索自体は手動/AIブラウザ）。"""
import argparse
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import backfill_x_from_weir as backfill


HANDLES = (backfill.SHIZUKU_X_HANDLE, "cumulo_autumn", "ShizukuResearch", "ShizukuAILabs")
DEFAULT_WORKDIR = backfill.BASE / "outputs" / "x_intake" / "google_cache"
STATUS_PATH = re.compile(r"/([a-zA-Z0-9_]+)/status/([0-9]+)(?:/(?:photo|video)/[0-9]+)?/?")
X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
QUERY_VARIANTS = ("profile", "status", "unfiltered", "keyword")
UNFILTERED_VARIANTS = {"unfiltered", "keyword"}


def google_query(handle, period, since=None, until=None, legacy=False, variant="profile"):
    domain = "twitter.com" if legacy else "x.com"
    if variant not in QUERY_VARIANTS:
        raise ValueError(f"不明な検索式: {variant}")
    # /status/ に絞ると、環境やインデックス次第で実在する投稿も表示されない。
    query = f"site:https://{domain}/{handle}"
    if variant == "status":
        query += "/status/"
    elif variant == "keyword":
        # URLパスの索引が機能しない環境でも検索結果が出ることを実測。
        # 他アカウントによる言及も含むので、parse_ids と FxTwitter の本人照合は必須。
        query = f'site:{domain} "{handle}"'
    params = {"q": query}
    if variant in UNFILTERED_VARIANTS:
        pass  # 検索索引の対照確認。指定期間の検索完了には数えない。
    elif period == "range":
        query += f" after:{since.isoformat()} before:{until.isoformat()}"
        params["q"] = query
    else:
        params["tbs"] = {"week": "qdr:w", "month": "qdr:m"}[period]
    return query, "https://www.google.com/search?" + urlencode(params)


def parse_ids(text, handle):
    """URLまたはIDのみ受理し、検索スニペットや第三者URLは保存しない。"""
    ids = set()
    for number, line in enumerate(text.splitlines(), 1):
        value = line.strip()
        if not value:
            continue
        if backfill.post_id(value):
            ids.add(value)
            continue
        try:
            url = urlsplit(value)
            match = STATUS_PATH.fullmatch(url.path)
            valid = (url.scheme in {"https", "http"} and url.hostname in X_HOSTS
                     and url.username is None and url.password is None and url.port is None
                     and match and match[1].casefold() == handle.casefold())
        except ValueError:
            valid = False
        if not valid:
            raise backfill.CollectionError(f"入力 {number} 行目: 対象アカウントの直接投稿URLまたは数値IDではありません")
        ids.add(match[2])
    return ids


def read_ids(path, handle):
    return parse_ids(path.read_text(encoding="utf-8-sig"), handle)


def workdir_for(root, handle):
    workdir = (root / handle).resolve()
    raw = backfill.RAW_X_DIR.resolve()
    if workdir == raw or raw in workdir.parents:
        raise backfill.CollectionError("作業先を収録済みXログのフォルダ内に指定できません")
    return workdir


def report(ids, weir_ids, known, events):
    latest = {event["id"]: event["state"] for event in events}
    remaining = ids - known
    states = Counter(latest.get(pid, "not_collected") for pid in remaining)
    result = {
        "google_found": len(ids), "already_recorded": len(ids & known),
        "new_candidates": len(remaining), "fx_states": dict(sorted(states.items())),
    }
    if weir_ids is not None:
        result.update(weir_found=len(weir_ids), overlap=len(ids & weir_ids),
                      google_only=len(ids - weir_ids), google_only_new=len(ids - weir_ids - known))
    return result


def run(args):
    query, url = google_query(args.handle, args.period, args.since, args.until, args.legacy, args.variant)
    workdir = workdir_for(args.workdir, args.handle)
    journal = workdir / "google_checks.jsonl"
    event = {"at_jst": backfill.now_jst(), "handle": args.handle, "query": query,
             "search_url": url, "period": "unfiltered" if args.variant in UNFILTERED_VARIANTS else args.period,
             "requested_period": args.period, "query_variant": args.variant, "search_state": args.search_state}
    if args.search_state == "blocked":
        backfill.record(journal, event)
        print("Google検索は未確認（アクセス制限等）。0件とは判定しません。")
        return 2

    ids = read_ids(args.input, args.handle)
    weir_ids = read_ids(args.weir_ids, args.handle) if args.weir_ids is not None else None
    known, _ = backfill.inventory(args.handle)
    event["ids"] = sorted(ids)
    if weir_ids is not None:
        event["weir_ids"] = sorted(weir_ids)
    event["initial"] = report(ids, weir_ids, known, [])
    if not ids:
        # 表示された検索結果0件は観測値。索引の取りこぼしと実在しないことを区別する。
        event["search_state"] = "inconclusive"
        event["observed_candidates"] = 0
        event["reason"] = "no_direct_post_urls_observed"
    backfill.record(journal, event)
    if not ids:
        backfill.record(workdir / "google_results.jsonl", {
            "at_jst": backfill.now_jst(), "query": query, "query_variant": args.variant,
            "period": event["period"], "ids": [], **event["initial"],
            "applied": False, "added": 0, "collection_state": "inconclusive",
        })
        print("Google表示候補=0件（索引の取りこぼしを否定できないため未確認扱い。別検索式・期間なしで照合してください）。")
        return 2
    args.workdir = workdir

    # Weirの発見日時とは異なり、Googleの表示日付は投稿日時とみなさない。
    found = {pid: (None, {}) for pid in ids}
    error = None
    try:
        backfill.collect(args, known, found, handle=args.handle, source_method="google+fx",
                         retry_unavailable=args.retry_unavailable)
    except backfill.CollectionError as exc:
        error = exc
    result = report(ids, weir_ids, known, backfill.read_journal(workdir / "fx.jsonl"))
    print(f"Google発見={result['google_found']} 収録済み={result['already_recorded']} "
          f"未収録候補={result['new_candidates']}")
    if weir_ids is not None:
        print(f"Weir提示ID={result['weir_found']} 両方={result['overlap']} "
              f"Googleのみ={result['google_only']}（未収録={result['google_only_new']}）")
    else:
        print("Weirの当該回のID一覧なし: 経路間の重複数・Googleのみの件数は未算出")
    print("FxTwitter状態: " + (" ".join(f"{key}={value}" for key, value in result["fx_states"].items()) or "対象なし"))

    added = 0
    if args.apply and error is None:
        before, _ = backfill.inventory(args.handle)
        after = set(before)
        backfill.merge(args, after, handle=args.handle, only_ids=ids)
        verified, _ = backfill.inventory(args.handle)
        if verified != after:
            raise backfill.CollectionError("追加後の収録済みID集合が一致しません")
        added = len(verified - before)
    print(f"新規追加={added}" + ("（--apply 未指定: ログ変更なし）" if not args.apply else ""))
    backfill.record(workdir / "google_results.jsonl", {
        "at_jst": backfill.now_jst(), "query": query, "query_variant": args.variant,
        "period": event["period"], "ids": sorted(ids), **result,
        "applied": args.apply and error is None, "added": added,
        "collection_state": "failed" if error else "checked",
    })
    if error:
        raise error
    unresolved = set(result["fx_states"]) - {"ready", "retweet"}
    return 2 if unresolved else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("queries", "collect"))
    parser.add_argument("--handle", choices=HANDLES)
    parser.add_argument("--period", choices=("week", "month", "range"), default="week")
    parser.add_argument("--since", type=date.fromisoformat)
    parser.add_argument("--until", type=date.fromisoformat)
    parser.add_argument("--legacy", action="store_true", help="旧twitter.comを検索する")
    parser.add_argument("--variant", choices=QUERY_VARIANTS, default="profile",
                        help="profile: アカウントURL前方一致（既定）、status: 個別投稿パス限定、unfiltered: 期間なしの対照検索、keyword: ドメイン＋ハンドルの期間なし検索")
    parser.add_argument("--input", type=Path, help="Googleの検索結果で確認した直接URLまたは投稿ID（1行1件）")
    parser.add_argument("--weir-ids", type=Path, help="比較対象のWeir取得ID一覧（任意、1行1件）")
    parser.add_argument("--search-state", choices=("checked", "blocked"), default="checked")
    parser.add_argument("--apply", action="store_true", help="確認済み投稿をTSVに追加する")
    parser.add_argument("--retry-unavailable", action="store_true", help="前回取得不可のIDも再確認する")
    parser.add_argument("--workdir", type=Path, default=DEFAULT_WORKDIR)
    args = parser.parse_args(argv)
    if args.period == "range":
        if not args.since or not args.until or args.since >= args.until:
            parser.error("rangeには --since < --until が必要です")
    elif args.since or args.until:
        parser.error("--since / --until は --period range 専用です")
    if args.step == "queries":
        for handle in (args.handle,) if args.handle else HANDLES:
            _, url = google_query(handle, args.period, args.since, args.until, args.legacy, args.variant)
            print(f"{handle}\t{url}")
        return 0
    if not args.handle:
        parser.error("collectには --handle が必要です")
    if args.search_state == "checked" and args.input is None:
        parser.error("collectには --input が必要です（表示候補0件なら空ファイル、未確認として記録）")
    if args.search_state == "blocked" and (args.input or args.weir_ids or args.apply):
        parser.error("blockedには --input / --weir-ids / --apply を指定できません")
    try:
        return run(args)
    except (backfill.CollectionError, OSError, ValueError) as exc:
        print(f"停止: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
