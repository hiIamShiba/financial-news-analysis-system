"""Frozen development candidate. Only publication-time snippets enter this module."""

import html
import re
from functools import lru_cache

from evaluation.relevance_policies import INDIRECT, catalog, deployed

VERSION = "snippet_triage.v2"
FALLBACK = "keep"

# Distinguish strong aliases from people, product names and industry exposure.
# The latter trigger uncertainty, never a positive company attribution.
ALIASES = {
    "BRK-B": ("BRK.A", "BRK-A", "BRK/A"),
    "GOOGL": ("Google Cloud",),
    "JPM": ("J.P. Morgan", "JP Morgan Chase"),
}
CONTEXT = {
    "AMZN": ("hyperscaler", "Trainium"),
    "GOOGL": ("hyperscaler", "AI companies", "Gemini"),
    "JPM": ("banks", "banking sector"),
    "LLY": ("GLP-1", "GLP-1s", "Zepbound", "Mounjaro"),
    "MSFT": ("hyperscaler", "AI companies", "Teams outage", "Outlook outage"),
    "NVDA": ("tech stocks", "chip stocks", "GPU makers"),
}
ROUNDUP = re.compile(
    r"\b(?:roundup|rundown|week in review|premarket movers|sector update|final trades|"
    r"company news|stocks (?:to (?:watch|buy)|in focus)|dividend stocks|"
    r"(?:these|top|\d+) (?:\w+ ){0,2}stocks|compares? to other|in focus)\b", re.I
)
EVENT = re.compile(
    r"\b(?:earnings|reports?|rises?|falls?|gains?|drops?|buys?|sells?|slides?|"
    r"contract|revenues?|profit|acquires?|shares|stock price|outage|guidance)\b", re.I
)


@lru_cache(maxsize=None)
def patterns(ticker):
    aliases = catalog()[ticker] + list(ALIASES.get(ticker, ()))
    # Preserve case and boundaries on symbols. V, MA and PG need market context.
    symbol = re.escape(ticker)
    if len(ticker) <= 2:
        symbol = rf"(?:\$|(?:NYSE|NASDAQ):\s*){symbol}"
    names = "|".join(map(re.escape, sorted(aliases, key=len, reverse=True)))
    name = rf"(?<!\w)(?:{names}|{symbol})(?!\w)"
    # Outlook alone usually denotes a forecast.
    indirect = tuple(a for a in INDIRECT.get(ticker, ()) if a != "Outlook") + CONTEXT.get(ticker, ())
    context = "|".join(map(re.escape, indirect)) or r"(?!)"
    return (
        re.compile(name),
        re.compile(rf"(?<!\w)(?:{context})(?!\w)", re.I),
        re.compile(
            rf"(?i:\b(?:former|ex|rival)[ -]+){name}|"
            rf"(?i:\bformer\b[^.?!]{{0,60}}\bat\s+){name}|"
            rf"{name}(?i:(?: and [\w.]+)?\s+veterans?\b)|"
            rf"{name}(?i:[- ]backed)(?!\s*(?:loan|debt|bond|financing)\b)"
            rf"(?:\s*\({re.escape(ticker)}\))?"
        ),
        re.compile(rf"(?i:\bforget\s+){name}"),
    )


def triage(ticker, title, summary):
    name, context, incidental, comparison = patterns(ticker)
    title, summary = html.unescape(title.strip()), html.unescape(summary.strip())
    text = title + "\n" + summary
    if ticker == "V":
        text = re.sub(r"(?i:\b(?:work|student|travel|tourist|immigrant) visa\b)", "", text)
    if ticker == "META":
        text = re.sub(r"\bmeta[- ]analys(?:is|es)\b", "", text, flags=re.I)
    # Remove only the incidental occurrence. A separate role can still qualify.
    clean = incidental.sub(" ", text)
    if clean != text and not name.search(clean):
        return "exclude", "incidental_role_only"
    if comparison.search(title) and not name.search(summary):
        return "defer", "comparison_without_exposure"
    if ROUNDUP.search(title) and not (name.search(title) and EVENT.search(title)):
        return "defer", "incomplete_roundup"
    if not summary or re.search(r"\bnews release$", title, re.I):
        return "defer", "sparse_snippet"
    if name.search(clean):
        return "keep", "company_or_symbol"
    if deployed(ticker, clean, "")[0] == "keep":
        return "keep", "deployed_name_variant"
    if ticker == "AAPL" and re.search(r"\b(?:iPhone|iPad) app\b", text):
        return "exclude", "platform_only"
    if context.search(text):
        return "defer", "indirect_exposure"
    return "exclude", "no_company_evidence"


def decide(ticker, title, summary):
    action, reason = triage(ticker, title, summary)
    return {"action": action, "reason": reason,
            "final": FALLBACK if action == "defer" else action}
