import os

import streamlit as st


@st.cache_resource
def get_model_tool():
    from model_manager import SentimentModelManager

    return SentimentModelManager(language="en")


def _format_return_metric(market: dict, horizon: str) -> tuple[str, str]:
    ret = (market.get("returns") or {}).get(horizon) or {}
    pct = ret.get("pct")
    if pct is None:
        return "Unavailable", "Missing endpoint"
    obs_by_id = {o["id"]: o for o in (market.get("observations") or [])}
    start_date = (obs_by_id.get(ret.get("start_id")) or {}).get("session_date", "?")
    end_date = (obs_by_id.get(ret.get("end_id")) or {}).get("session_date", "?")
    direction = "Up" if pct > 0 else "Down" if pct < 0 else "Flat"
    return f"{direction} {abs(pct):.2f}% ({pct:+.2f}%)", f"{start_date} to {end_date}"


def _format_citations(evidence_ids: list[str], obs_ids: set[str]) -> str:
    links = []
    for eid in evidence_ids or []:
        if eid in obs_ids:
            links.append(f"[{eid}](#obs-{eid})")
        else:
            links.append(f"[Article {eid}](#article-{eid})")
    return " ".join(links)


def render_live_analysis(selected_ticker):
    st.title("Live market analysis")
    st.caption("Uses Finnhub quotes, Yahoo Finance history, English FinBERT, and Groq.")
    if not st.sidebar.button("Run Strategic Analysis", type="primary"):
        return

    try:
        import pandas as pd
        from get_stock_trend import get_stock_historical_trend
        from dotenv import load_dotenv
        from main_agent import run_financial_agent_analysis
    except ModuleNotFoundError as exc:
        st.warning(
            f"Live analysis requires the full app dependencies (missing {exc.name}). "
            "Install src/app/requirements.txt to enable this view."
        )
        return

    load_dotenv()
    missing_keys = [key for key in ("FINNHUB_API_KEY", "GROQ_API_KEY") if not os.getenv(key)]
    if missing_keys:
        st.warning(f"Configure {', '.join(missing_keys)} to run live analysis.")
        return

    model_tool = get_model_tool()
    with st.spinner(f"Agent is analyzing {selected_ticker}... Please wait."):
        trend_df = get_stock_historical_trend(selected_ticker, days=45)
        result_data = run_financial_agent_analysis(
            selected_ticker,
            model_tool,
        )

    if not isinstance(result_data, dict) or "error" in result_data:
        err = result_data.get("error") if isinstance(result_data, dict) else "Unknown error"
        st.error(f"Analysis failed: {err}")
        return

    bundle = result_data.get("bundle") or {}
    assessment = result_data.get("assessment")
    status = result_data.get("assessment_status", "unavailable")
    market = bundle.get("market") or {}
    news_list = result_data.get("source_news") or []
    observations = market.get("observations") or []
    obs_ids = {str(o["id"]) for o in observations}

    stance_label = assessment["stance"] if assessment else status.capitalize()
    ret_5_val, ret_5_dates = _format_return_metric(market, "5")
    ret_20_val, ret_20_dates = _format_return_metric(market, "20")

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Assessment Stance", stance_label)
    with col2:
        st.metric("5-Session Return", ret_5_val, delta=ret_5_dates)
    with col3:
        st.metric("20-Session Return", ret_20_val, delta=ret_20_dates)
    with col4:
        st.metric("Cutoff", str(bundle.get("cutoff", "N/A"))[:19])

    if status == "unavailable" or assessment is None:
        st.warning(
            "Model assessment is currently unavailable or withheld. "
            "Market observations and the cited company news brief remain visible below."
        )

    st.divider()
    st.subheader(f"Price Trend (Last 45 Days): {selected_ticker}")
    if trend_df is not None and not trend_df.empty:
        st.line_chart(trend_df.set_index("Date"))
    elif observations:
        obs_df = pd.DataFrame([{"Date": o["session_date"], "Price": o["close"]} for o in observations])
        st.line_chart(obs_df.set_index("Date"))
    else:
        st.warning(f"Trend data for {selected_ticker} is currently unavailable from API.")

    if observations:
        with st.expander("Frozen Market Observations", expanded=False):
            for obs in observations[-5:]:
                st.markdown(
                    f"<span id='obs-{obs['id']}'></span>"
                    f"**{obs['id']}** · {obs['session_date']} · "
                    f"{obs['close']} {obs.get('currency', 'USD')} ({obs.get('basis', 'close')})",
                    unsafe_allow_html=True,
                )

    st.divider()
    st.subheader("Recent Developments & Sentiment")
    events = bundle.get("events") or []
    if events:
        for evt in events:
            links = " ".join(f"[Article {aid}](#article-{aid})" for aid in evt.get("article_ids", []))
            badge = " [Update]" if evt.get("is_update") else ""
            st.markdown(f"- {evt['text']}{badge}  {links}")

    if news_list:
        df_news = pd.DataFrame([
            {
                "#": row["index"],
                "ID": row.get("id", ""),
                "Headline": row.get("title", row.get("content", "")),
                "Sentiment": row.get("sentiment", ""),
                "Confidence": row.get("confidence", 0.0),
                "Published": row.get("published_at", ""),
            }
            for row in news_list
        ])
        st.dataframe(df_news.set_index("#"), width="stretch")

        for art in bundle.get("articles") or []:
            with st.container(border=True):
                st.subheader(art["title"], anchor=f"article-{art['id']}")
                sent = art.get("sentiment") or {}
                st.caption(
                    f"{art.get('published_at')} · {art.get('publisher')} · "
                    f"Sentiment: {sent.get('label')} ({float(sent.get('score') or 0):.0%})"
                )
                if art.get("summary"):
                    st.text(art["summary"])
                if str(art.get("url") or "").startswith(("https://", "http://")):
                    st.link_button("Open article", art["url"])
    else:
        st.warning("No qualifying recent news found for this ticker within the 7-day window.")

    if assessment:
        st.divider()
        st.subheader("Validated 5-Session Assessment")
        st.markdown("**Supporting Reasons**")
        for reason in assessment.get("reasons", []):
            cites = _format_citations(reason.get("evidence_ids", []), obs_ids)
            st.markdown(f"- {reason['text']}  {cites}")

        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Counterevidence**")
            for item in assessment.get("counterevidence", []):
                cites = _format_citations(item.get("evidence_ids", []), obs_ids)
                st.markdown(f"- {item['text']}  {cites}")
            if not assessment.get("counterevidence"):
                st.write("None recorded.")
        with c2:
            st.markdown("**Known Limitations**")
            for lim in assessment.get("limitations", []):
                st.markdown(f"- {lim}")

        st.info(f"**Reconsideration condition:** {assessment.get('reconsideration', '')}")
