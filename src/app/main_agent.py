"""Live financial research agent built on the Version 1 bundle and validation contract."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime
from pathlib import Path

if __package__:
    from .assessment_pipeline import (
        DEFAULT_GROQ_MODEL,
        build_bundle,
        generate_shadow_assessment,
        to_public_bundle,
    )
    from .company_brief import build_company_brief
    from .news_store import NY_TZ, VN_TZ, parse_snapshot_timestamp
else:
    _APP_ROOT = Path(__file__).resolve().parent
    if str(_APP_ROOT) not in sys.path:
        sys.path.insert(0, str(_APP_ROOT))
    from assessment_pipeline import (
        DEFAULT_GROQ_MODEL,
        build_bundle,
        generate_shadow_assessment,
        to_public_bundle,
    )
    from company_brief import build_company_brief
    from news_store import NY_TZ, VN_TZ, parse_snapshot_timestamp


COMPANY_NAMES = {
    "AAPL": "Apple Inc.",
    "MSFT": "Microsoft Corporation",
    "NVDA": "NVIDIA Corporation",
    "GOOGL": "Alphabet Inc.",
    "AMZN": "Amazon.com Inc.",
    "META": "Meta Platforms, Inc.",
    "TSLA": "Tesla, Inc.",
    "BRK-B": "Berkshire Hathaway Inc.",
    "LLY": "Eli Lilly and Company",
    "V": "Visa Inc.",
    "JPM": "JPMorgan Chase & Co.",
    "WMT": "Walmart Inc.",
    "JNJ": "Johnson & Johnson",
    "MA": "Mastercard Incorporated",
    "PG": "Procter & Gamble Co.",
}


def _load_company_names() -> dict[str, str]:
    try:
        if __package__:
            from .securities import load_securities
        else:
            from securities import load_securities
        catalog = load_securities()
        if isinstance(catalog, dict) and catalog:
            return {k: str(v.get("name") or k) for k, v in catalog.items()}
        if isinstance(catalog, list) and catalog:
            return {str(v["ticker"]): str(v.get("name") or v["ticker"]) for v in catalog if "ticker" in v}
    except Exception:
        pass
    return dict(COMPANY_NAMES)


def _default_market_unavailable(ticker: str, session_date_str: str, as_of_str: str, reason: str) -> dict:
    return {
        "ticker": ticker,
        "session_date": session_date_str,
        "as_of": as_of_str,
        "status": "unavailable",
        "observations": [],
        "returns": {
            "5": {"pct": None, "start_id": None, "end_id": None},
            "20": {"pct": None, "start_id": None, "end_id": None},
        },
        "gaps": [{"code": "market_provider_unavailable", "reason": reason}],
        "revision": "unavailable",
    }


def _resolve_market_snapshot(ticker: str, session_date_str: str, as_of_str: str) -> dict:
    try:
        if __package__:
            from .dashboard_market import get_session_market
        else:
            from dashboard_market import get_session_market
        return get_session_market(ticker, session_date_str, as_of_str)
    except Exception as exc:
        return _default_market_unavailable(ticker, session_date_str, as_of_str, str(exc))


def _format_legacy_analysis(ticker: str, company_name: str, bundle: dict, assessment: dict | None, status: str) -> dict:
    if assessment is None:
        return {
            "ticker": ticker,
            "company_name": company_name,
            "trading_bias": "UNAVAILABLE",
            "market_regime": "Unavailable" if status == "unavailable" else "Withheld",
            "detailed_step_by_step_reasoning": (
                "LLM assessment unavailable; cited market observations and news brief remain available."
            ),
            "bullish_thesis": [],
            "bearish_thesis": [],
            "major_risks": [g.get("reason", g.get("code", "")) for g in bundle.get("gaps", [])],
            "final_reasoning": "Model output unavailable or withheld. Review cited market and news evidence directly.",
        }

    reasons_text = [r["text"] for r in assessment.get("reasons", [])]
    counter_text = [c["text"] for c in assessment.get("counterevidence", [])]
    limitations = list(assessment.get("limitations", []))
    stance = assessment["stance"]

    return {
        "ticker": ticker,
        "company_name": company_name,
        "trading_bias": stance,
        "market_regime": f"{bundle.get('market', {}).get('status', 'ok').upper()}",
        "detailed_step_by_step_reasoning": "\n\n".join([
            f"Stance: {stance} ({assessment.get('horizon_sessions', 5)}-session horizon)",
            "Supporting reasons:\n- " + "\n- ".join(reasons_text) if reasons_text else "",
            "Counterevidence:\n- " + "\n- ".join(counter_text) if counter_text else "",
            "Limitations:\n- " + "\n- ".join(limitations) if limitations else "",
            f"Reconsideration: {assessment.get('reconsideration', '')}",
        ]),
        "bullish_thesis": reasons_text if stance == "Consider buying" else counter_text,
        "bearish_thesis": counter_text if stance == "Consider buying" else reasons_text,
        "major_risks": limitations,
        "final_reasoning": assessment.get("reconsideration", ""),
    }


def _reclassify_articles_if_requested(brief: dict, model_tool) -> dict:
    """Optionally refresh stored sentiment predictions with an injected live model_tool."""
    articles = brief.get("articles") or []
    if model_tool is None or not articles:
        return brief
    try:
        docs = [f"{art['title']}\n{art['summary']}" for art in articles]
        preds = model_tool.get_sentiment(docs)
        for art, pred in zip(articles, preds):
            art["sentiment"] = {
                "label": str(pred.get("label") or art["sentiment"]["label"]).capitalize(),
                "score": round(float(pred.get("score") or art["sentiment"]["score"]), 6),
                "model": "live_model_tool",
                "scope": art["sentiment"].get("scope", "whole_article"),
            }
    except Exception:
        pass
    return brief


def run_financial_agent_analysis(
    ticker: str,
    model_tool=None,
    *,
    session_date: date | str | None = None,
    cutoff: datetime | str | None = None,
    market_snapshot: dict | None = None,
    snapshot: dict | None = None,
    snapshot_path: Path | str | None = None,
    collection_runs_path: Path | str | None = None,
    collection_status: dict | None = None,
    llm_client=None,
    model_id: str = DEFAULT_GROQ_MODEL,
    api_key: str | None = None,
    allow_public_stance: bool = True,
) -> dict:
    """Run the structured research brief and validated assessment pipeline for one ticker."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ModuleNotFoundError:
        pass

    canonical = ticker.strip().upper()
    catalog = _load_company_names()
    if canonical not in catalog:
        return {"error": f"Ticker {canonical} is not supported."}

    now_vn = datetime.now(VN_TZ)
    target_session = (
        session_date.isoformat()
        if isinstance(session_date, date)
        else (str(session_date).strip() if session_date else datetime.now(NY_TZ).date().isoformat())
    )
    cutoff_iso = (
        parse_snapshot_timestamp(cutoff, default_tz=VN_TZ).isoformat()
        if cutoff is not None
        else now_vn.isoformat()
    )

    resolved_market = (
        market_snapshot
        if market_snapshot is not None
        else _resolve_market_snapshot(canonical, target_session, cutoff_iso)
    )
    brief = build_company_brief(
        canonical,
        target_session,
        cutoff_iso,
        snapshot=snapshot,
        snapshot_path=snapshot_path,
        collection_runs_path=collection_runs_path,
        collection_status=collection_status,
    )
    brief = _reclassify_articles_if_requested(brief, model_tool)

    bundle = build_bundle(resolved_market, brief)
    shadow = generate_shadow_assessment(
        bundle,
        llm_client=llm_client,
        model_id=model_id,
        api_key=api_key or os.getenv("GROQ_API_KEY"),
    )
    bundle["shadow"] = shadow

    if shadow["status"] == "outage":
        bundle["gaps"].append({
            "code": "model_outage",
            "reason": shadow.get("error") or "Assessment provider unavailable.",
        })
        bundle["assessment_status"] = "unavailable"
        bundle["assessment"] = None
    else:
        bundle["assessment"] = shadow["validated"]
        bundle["assessment_status"] = "published" if allow_public_stance else "withheld"

    public_bundle = to_public_bundle(bundle, allow_public_stance=allow_public_stance)
    assessment = public_bundle.get("assessment")
    status = public_bundle.get("assessment_status", "unavailable")

    source_news = [
        {
            "index": idx,
            "id": art["id"],
            "title": art["title"],
            "content": f"{art['title']}\n{art['summary']}".strip(),
            "sentiment": str(art["sentiment"]["label"]).upper(),
            "confidence": round(float(art["sentiment"]["score"]), 4),
            "publisher": art["publisher"],
            "published_at": art["published_at"],
            "url": art["url"],
        }
        for idx, art in enumerate(public_bundle.get("articles", []), start=1)
    ]

    agent_analysis = _format_legacy_analysis(
        canonical,
        catalog[canonical],
        public_bundle,
        assessment,
        status,
    )

    return {
        "agent_analysis": agent_analysis,
        "source_news": source_news,
        "bundle": public_bundle,
        "assessment": assessment,
        "assessment_status": status,
        "shadow": shadow,
    }


if __name__ == "__main__":
    ticker_input = input("Enter Ticker: ").strip().upper()
    full_output = run_financial_agent_analysis(ticker_input)
    if "error" in full_output:
        print(full_output["error"])
    else:
        assessment = full_output.get("assessment")
        stance = assessment.get("stance") if assessment else full_output.get("assessment_status")
        print(f"\nSTANCE: {str(stance).upper()}")
        print(f"NEWS ANALYZED: {len(full_output['source_news'])}")
        print("-" * 30)
        print(full_output["agent_analysis"].get("detailed_step_by_step_reasoning"))
