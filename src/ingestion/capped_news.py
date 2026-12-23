"""Recover company headlines from peer feeds on a saturated UTC news day."""
import html
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

from src.app.securities import finnhub_symbol

# Company names and US Finnhub feeds to check. Short or ambiguous bare symbols
# require a cashtag or exchange prefix. Common nouns use company-specific context.
PROFILES = {
    "AAPL": (r"Apple(?: Inc\.?| Computer)?|AAPL", "MSFT GOOGL DELL QCOM TSM"),
    "MSFT": (r"Microsoft|MSFT", "AAPL GOOGL AMZN ORCL IBM NVDA"),
    "NVDA": (r"NVIDIA|NVDA", "AMD INTC AVGO TSM ARM MU DELL HPE QCOM CRWV SMCI ASML ORCL NVDL NVDS"),
    "GOOGL": (r"Alphabet|Google|GOOGL|GOOG", "MSFT META AMZN AAPL ORCL"),
    "AMZN": (r"Amazon(?:\.com)?|AMZN", "WMT TGT SHOP MSFT GOOGL FDX UPS"),
    "META": (r"Meta Platforms|Facebook|Meta(?= (?:shares|stock|CEO|invests|launches|earnings))", "GOOGL SNAP PINS TTD MSFT AAPL"),
    "TSLA": (r"Tesla|TSLA", "GM F RIVN LCID NIO STLA"),
    "BRK-B": (r"Berkshire Hathaway|Berkshire(?=[’']s)|BRK[.\-]B", "CB PGR TRV UNP CSX AXP OXY"),
    "LLY": (r"Eli Lilly|Lilly(?=[’']s| (?:shares|stock|drug|earnings))|LLY", "NVO AMGN PFE MRK JNJ"),
    "V": (r"Visa Inc\.?|Visa(?=[’']s| (?:and Mastercard|shares|stock|earnings|payments|card network))", "MA AXP COF PYPL FIS GPN"),
    "JPM": (r"JPMorgan(?: Chase)?|J\.P\. Morgan|JPM", "BAC C WFC GS MS"),
    "WMT": (r"Walmart|Wal-Mart|WMT", "TGT COST AMZN KR DG"),
    "JNJ": (r"Johnson (?:&|and) Johnson|J&J|JNJ", "MRK PFE ABBV LLY MDT"),
    "MA": (r"Mastercard|Master Card", "V AXP COF PYPL FIS GPN"),
    "PG": (r"Procter (?:&|and) Gamble|P&G", "CL KMB CHD UL EL"),
}


def matches_company(symbol, title):
    title = html.unescape(title)
    name, _ = PROFILES[symbol]
    pattern = rf"(?<!\w)(?:{name}|(?:\$|(?:NYSE|NASDAQ):\s*){re.escape(symbol)})(?!\w)"
    # Discard common headline formulas that mention a company only as a foil.
    title = re.sub(rf"\b(?:forget|like|instead of|outperforming|don['’]t need|it['’]s not)\s+(?:{name})(?!\w)"
                   rf"|\b(?:{name})[- ]style\b", "", title, flags=re.I)
    title = re.sub(rf"\bworried about (?:{name})\?(.+?)\binstead\b", r"\1", title, flags=re.I)
    return bool(re.search(pattern, title, re.I))


def normalized(text):
    return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", html.unescape(text)).casefold()).strip()


def similar(head, summary, other_head, other_summary):
    cutoff = .65 if len(summary) >= 100 and summary == other_summary else .97
    match = SequenceMatcher(None, head, other_head)
    return match.quick_ratio() >= cutoff and match.ratio() >= cutoff


class StoryIndex:
    """Look up a canonical ID for stories from one UTC publication day."""
    def __init__(self):
        self.links = {}
        self.headlines = {}
        self.publishers = defaultdict(list)

    def add(self, key, row):
        head = normalized(row["title"])
        if head:
            self.headlines.setdefault(head, key)
        if row["link"]:
            self.links.setdefault(row["link"], key)
        self.publishers[row["publisher"]].append((key, head, normalized(row["summary"])))

    def match(self, row):
        head = normalized(row["title"])
        exact = self.links.get(row["link"]) or self.headlines.get(head)
        if exact or not head:
            return exact
        summary = normalized(row["summary"])
        return next((key for key, h, s in self.publishers.get(row["publisher"], ())
                     if similar(head, summary, h, s)), None)


def recover(articles, symbol, day, day_ids, known_urls, peer_rows, *, observed_at=None):
    """Reuse archived rows first, then add distinct peer stories and their evidence."""
    feeds = defaultdict(set)
    candidates = {}
    for key in sorted(day_ids):
        row = articles[key]
        if matches_company(symbol, row["title"]):
            candidates[key] = row
            evidence = row.get("ticker_evidence", {})
            feeds[key].update(finnhub_symbol(s) for s in row["affected_tickers"] if s not in evidence)
            for entry in evidence.values():
                feeds[key].update(entry["finnhub_source_symbols"])

    for source, key, row in peer_rows:
        if matches_company(symbol, row["title"]):
            candidates.setdefault(key, row)
            feeds[key].add(source)

    archived = StoryIndex()
    tagged = StoryIndex()
    for key in sorted(day_ids):
        row = articles[key]
        archived.add(key, row)
        if symbol in row["affected_tickers"]:
            tagged.add(key, row)

    added = linked = 0
    for key, candidate in candidates.items():
        if key in articles and key not in day_ids:
            continue
        if tagged.match(candidate):
            continue
        target = key if key in articles else archived.match(candidate)
        if target is None:
            if candidate["link"] and candidate["link"] in known_urls:
                continue
            target = key
            if observed_at and not candidate.get("first_observed_at"):
                candidate = {**candidate, "first_observed_at": observed_at}
            articles[target] = candidate
            day_ids.add(target)
            archived.add(target, candidate)
            known_urls.add(candidate["link"])
            added += 1
        else:
            if not matches_company(symbol, articles[target]["title"]) or tagged.match(articles[target]):
                continue
            linked += 1

        row = articles[target]
        row["affected_tickers"].append(symbol)
        row.setdefault("ticker_evidence", {})[symbol] = {
            "method": "headline", "finnhub_source_symbols": sorted(feeds[key])}
        tagged.add(target, row)
    print(f"{symbol} {day}: recovered {added} new IDs and {linked} existing articles", flush=True)
    return added, linked
