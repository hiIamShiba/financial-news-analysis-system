"""Development-only decisions. Policies receive just the supplied tag and snippet."""

import html
import re
from functools import lru_cache

from src.app.company_brief import METHOD_VERSION, _company_matches
from src.app.securities import load_securities

ACCEPT = "accept_all.v1"
CANDIDATE = "snippet_triage.v1"
POLICIES = (ACCEPT, METHOD_VERSION, CANDIDATE)

# Prefer a review to assigning a company impact on the basis of a product or person alone.
INDIRECT = {
    "AAPL": ("iPhone", "iPad"),
    "AMZN": ("AWS", "Prime Video"),
    "BRK-B": ("Warren Buffett", "Greg Abel"),
    "GOOGL": ("Waymo", "YouTube"),
    "META": ("Instagram", "WhatsApp"),
    "MSFT": ("Azure", "Outlook"),
    "NVDA": ("Jensen Huang", "CUDA"),
    "TSLA": ("Cybertruck", "Cybercab"),
}
ROUNDUP = re.compile(
    r"\b(?:roundup|rundown|week in review|premarket movers|sector update|"
    r"stocks to (?:watch|buy)|final trades|company news|stocks in focus)\b", re.I
)
EVENT = re.compile(r"\b(?:earnings|reports?|rises?|falls?|gains?|drops?|buys?|sells?)\b", re.I)


@lru_cache(maxsize=1)
def catalog():
    return {entry["ticker"]: entry["aliases"] for entry in load_securities()}


@lru_cache(maxsize=None)
def patterns(ticker):
    # Ambiguous short bare symbols (V, MA, PG) use the deployed cashtag/exchange rules.
    names = [*catalog()[ticker]]
    if len(ticker) > 2:
        names.append(ticker)
    if ticker == "BRK-B":
        names.extend(("BRK.A", "BRK-A"))
    name = r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)"
    incidental = (
        rf"(?:\b(?:former|ex|like|forget|rival)[ -]+{name}|"
        rf"{name}(?:[- ]backed|\s+veterans?\b)|"
        rf"\bformer\b[^.?!]{{0,60}}\bat\s+{name})"
    )
    return re.compile(name), re.compile(incidental, re.I)


def deployed(ticker, title, summary):
    for field, text in (("headline", title), ("summary", summary)):
        if _company_matches(ticker, text.strip()):
            return "keep", field + "_match"
    return "exclude", "no_match"


def candidate(ticker, title, summary):
    name, incidental = patterns(ticker)
    headline = html.unescape(title)
    text = headline + "\n" + html.unescape(summary)
    if incidental.search(text):
        return "defer", "possible_incidental_mention"
    if (ROUNDUP.search(headline) or re.search(r"\bin focus\b", headline, re.I)) and not EVENT.search(text):
        return "defer", "roundup_without_clear_event"
    action, reason = deployed(ticker, title, summary)
    if action == "keep":
        return action, reason
    if name.search(text):
        return "keep", "catalog_alias"
    for alias in INDIRECT.get(ticker, ()):
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", text):
            return "defer", "indirect_reference"
    return "exclude", "no_match"


def decide(ticker, title, summary):
    baseline = deployed(ticker, title, summary)
    choices = [(ACCEPT, ("keep", "supplied_tag")), (METHOD_VERSION, baseline),
               (CANDIDATE, candidate(ticker, title, summary))]
    return {
        policy: {"action": action, "reason": reason,
                 "final": baseline[0] if action == "defer" else action}
        for policy, (action, reason) in choices
    }
