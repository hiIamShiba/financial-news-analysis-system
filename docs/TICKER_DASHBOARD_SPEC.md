# Ticker research dashboard

**Proposed product.** A reader searches for a company, sees how its stock moved, reads what happened recently, and opens the evidence behind a short-term purchase assessment. The public [Svelte dashboard](../frontend/src/App.svelte) is the delivery target. Keep the existing collector and stored BERT predictions. Use the [delivery and evaluation plan](TICKER_DASHBOARD_PLAN.md) to decide when each feature can ship.

## The company page

| Reader's question | What the page shows |
| --- | --- |
| Did I find the right security? | Search by company name or symbol, show exchange and currency, and give each company a shareable URL. Start with the 15 collected symbols. Normalize aliases such as BRK.B and BRK-B. An unsupported search offers the covered list. |
| What is the stock doing? | Lead with the latest available price, signed amount and percentage since the prior regular close, and the observation time in exchange time. Label the session, quote delay when known, and last completed session. A separate closing-price chart offers five-session and twenty-session returns with explicit dates. Use words as well as color for up, down, and flat. |
| What happened recently? | Show up to three distinct developments from the preceding seven calendar days, newest material update first. Each links to the stored article card with headline, publisher, publication time, original link, and saved sentiment. Show the time of the last successful collection and allow readers to expand the eligible news list. |
| Is there a case for buying? | Show a dated assessment for a prospective buyer over the next five trading sessions. Give the stance, its strongest supporting fact, the strongest contrary evidence or known limitation, and an observable development that would change the assessment. Each factual premise opens the relevant article or price observation. |
| What would I have seen yesterday? | Let the reader open a previous published assessment, including the precise price, news, and data status used at issue time. Show subsequent outcomes separately once the horizon matures. |

**Proposed operating cadence.** Refresh the headline quote independently during market hours through a cached server-side endpoint. Start with a five-minute cache and display the actual provider timestamp. Publish one assessment per covered ticker per completed US trading session, after the session close and the next successful news refresh. Display its cutoff beside the stance even when the headline quote is newer. This bounds model calls and gives every issued stance an unambiguous evaluation time.

## Shared evidence contract

| Record | Required content and rules |
| --- | --- |
| Security | Canonical symbol, aliases, company, exchange, exchange timezone, currency, and provider symbols. Derive search options and provider requests from one catalog. |
| Market observation | Evidence ID, ticker, provider, observed and fetched timestamps with offsets, price basis, currency, session and quality status. Daily move is latest eligible price minus previous close. Percentage is 100 times that difference divided by previous close. A missing or nonpositive denominator yields unavailable. Calculate before rounding. |
| Price history | Completed sessions, dated close observations, and adjustment convention. The N-session move compares the latest completed close with the close N sessions earlier on the same split-adjusted basis. Use an exchange calendar. Missing endpoints or an unresolved corporate action suppress the affected return. |
| Company news | Start with the [processed archive](../src/ingestion/AGENTS.md), including monthly shards. Select exact ticker membership, then apply the time window and company relevance before limiting results. Capture ID, supplied ticker tag, relevance evidence, text, publisher, link, publication time, first observed time when known, stored label, score and model revision when available. Mark legacy model provenance unknown when absent. |
| Event | Group duplicate or syndicated coverage of the same development. Retain source IDs and distinguish an update that changes the facts. Keep a shared article's whole-text sentiment distinct from its implication for the selected company. Until ticker relevance rules pass review, require explicit supporting text for that company's inclusion in a stance. |
| Assessment bundle | Immutable ID, ticker, issue time, cutoff, snapshot and market-data revisions, included event and price IDs, computed returns, source freshness and gaps. Use only records published and available by cutoff. Interpret archive times using the documented Vietnam-time convention. Legacy rows without provable availability can support a labeled historical reconstruction. Exclude those reconstructions from prospective performance claims. |

## LLM decision contract

The server builds the bundle and computes every price figure. The LLM reads the price direction, magnitude and period, relevant article passages, saved sentiment and conflicts. It proposes one stance and explains how market and news evidence together support it. Treat article text as quoted data. A favorable headline alongside a falling price is a disagreement to explain. Neither establishes what caused the move.

| Stance | Meaning |
| --- | --- |
| Consider buying | Evidence supports opening a position over the stated horizon. Identify a price observation, a substantive company development, and the principal downside. |
| Wait | Evidence is usable but mixed or weak. Name the uncertainty and the observable evidence that would resolve it. |
| Avoid buying | Evidence supports staying out over the stated horizon. Identify the material downside and what would weaken that assessment. |
| Insufficient evidence | A required input failed the quality checks. Display the specific reason and the available price or news panels. |

Require a structured result with bundle ID, stance, horizon, cited reasons, counterevidence, limitations and reconsideration condition. Validate ticker, allowed stance, citation membership, numeric values and cutoff before publishing. Reject a directional stance with missing price or news support. Render numeric values from evidence IDs. Use the last completed session for the assessment and require the latest successful scheduled news refresh. A missing required price endpoint, no qualifying recent company event, stale collection, or failed validation yields insufficient evidence. Show provider errors independently. A model outage leaves a cited headline brief available and identifies the last successful assessment by date.

Display the short rationale and evidence quality directly. A sentiment classifier score describes its text classification. A probability of investment success would need a separately calibrated forecast. The first release uses categorical stances and reports their measured track record. It supplies the same research view to every reader and assumes no knowledge of a reader's finances, holdings or risk tolerance.
