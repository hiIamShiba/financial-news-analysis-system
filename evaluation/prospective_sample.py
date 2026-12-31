"""Build the prospective relevance population from recorded primary-feed observations."""

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from evaluation import relevance_compare as bench
from evaluation.news_sample import DATA
from evaluation.relevance_refine import LOCK, LOCK_SHA256, policy_digest
from src.ingestion.capped_news import normalized
from src.ingestion.run_report import read_history
from src.ingestion.snapshot import COLLECTION_RUNS_PATH, RAW, read_snapshot

DAY = timedelta(days=1)


def protocol():
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if bench.digest(lock) != LOCK_SHA256 or policy_digest() != lock["policy_sha256"]:
        raise ValueError("The frozen policy or evaluation protocol changed")
    if lock["sample"]["sample_sha256"] != bench.fingerprint(bench.read_sheet(DATA, "labels.csv").values()):
        raise ValueError("Development exclusion list changed")
    return lock["acceptance_plan"]


def utc(value):
    ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError("Capture timestamp requires an offset")
    return ts.astimezone(timezone.utc)


def window(history, plan, now):
    # The new marker first shipped after lock publication. Start after the first
    # completed capture. A late start never backdates the evaluation to the push.
    runs = [r for r in history if r.get("direct_capture", {}).get("version") == 1
            and r.get("classification", {}).get("state") in ("passed", "skipped")
            and r.get("started_at") and r.get("finished_at")
            and utc(r["finished_at"]) <= now]
    if not runs:
        return {"state": "awaiting_first_capture"}, {}
    if any(utc(r["finished_at"]) < utc(r["started_at"]) for r in runs):
        raise ValueError("Capture finished before its start")
    first = min(utc(r["finished_at"]) for r in runs)
    start = first.date() + DAY
    end = start + plan["days"] * DAY
    observed = {}
    for run in runs:
        stamp = utc(run["started_at"])
        if start <= stamp.date() < end:
            if stamp in observed:
                raise ValueError("Duplicate capture start")
            observed[stamp] = run["direct_capture"]["articles"]
    days = {t.date() for t in observed}
    missing = [str(start + i * DAY) for i in range(plan["days"])
               if start + i * DAY < now.date() and start + i * DAY not in days]
    state = "collecting" if now.date() < end else ("incomplete" if missing else "ready")
    return {"state": state, "first_capture_finished": first.isoformat(),
            "start_utc": str(start), "end_exclusive_utc": str(end), "captured_days": len(days),
            "missing_days": missing, "captured_articles": sum(observed.values())}, observed


def select(archive, observed, development, plan):
    """Keep the earliest observed version per story, then sample IDs before expanding tags."""
    counts, excluded = Counter(), Counter()
    candidates = []
    for key, row in archive.items():
        direct = row.get("first_direct")
        if not direct or not row.get("first_observed_at"):
            continue
        stamp = utc(row["first_observed_at"])
        if stamp not in observed:
            continue
        counts[stamp] += 1
        if direct["text_sha256"] != bench.digest([row["title"], row["summary"]]):
            raise ValueError(f"Original text required for {key}")
        tags = direct["tickers"]
        if (not tags or tags != sorted(set(tags)) or not set(tags) <= set(row["affected_tickers"])
                or not set(tags) <= bench.catalog().keys() or set(tags) & row.get("ticker_evidence", {}).keys()):
            raise ValueError(f"Contradictory primary tags for {key}")
        candidates.append((stamp, key))
    if any(counts[t] != n for t, n in observed.items()):
        raise ValueError("Capture counts disagree with the archive. Check missing timestamps or shards.")

    seen_ids = {r["article_id"] for r in development}
    seen_heads = {normalized(r["title"]) for r in development}
    links = {archive[k]["link"] for k in seen_ids if k in archive and archive[k].get("link")}
    eligible = {}
    for stamp, key in sorted(candidates):
        row = archive[key]
        head, url = normalized(row["title"]), row.get("link", "")
        if not head or key in seen_ids or head in seen_heads or (url and url in links):
            excluded["overlap_duplicate_or_blank"] += 1
            continue
        seen_heads.add(head)
        if url:
            links.add(url)
        eligible[key] = dict(article_id=key, title=row["title"], summary=row["summary"],
                             publisher=row["publisher"], link=url, publication_vn=row["pubDate"],
                             observed_at=stamp.isoformat(), tickers=row["first_direct"]["tickers"])
    if len(eligible) < plan["articles"]:
        raise ValueError(f"Insufficient eligible stories: {len(eligible)} of {plan['articles']}")

    def rank(key):
        return hashlib.sha256(f"{plan['seed']}/{key}".encode()).digest()

    selected = sorted(eligible, key=rank)[:plan["articles"]]
    pairs = {}
    for key in selected:
        story = eligible[key]
        for ticker in story["tickers"]:
            pair = f"{key}/{ticker}"
            pairs[pair] = dict(story, pair_id=pair, ticker=ticker)
    return pairs, {"eligible": len(eligible), "excluded": dict(excluded), "selected": len(selected),
                   "pairs": len(pairs), "population_sha256": bench.digest(eligible),
                   "sample_sha256": bench.digest(pairs)}


def current(status_only=False):
    plan = protocol()
    status, observed = window(read_history(COLLECTION_RUNS_PATH), plan, datetime.now(timezone.utc))
    if status_only:
        return status
    if status["state"] != "ready":
        raise ValueError(f"Prospective study unavailable: {status}")
    development = list(bench.read_sheet(DATA, "labels.csv").values())
    pairs, manifest = select(read_snapshot(RAW), observed, development, plan)
    return pairs, dict(manifest, window=status, lock_sha256=LOCK_SHA256)
