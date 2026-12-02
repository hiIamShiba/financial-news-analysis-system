import os

import streamlit as st


@st.cache_resource
def get_model_tool():
    from model_manager import SentimentModelManager

    return SentimentModelManager(language="en")


def render_live_analysis(selected_ticker):
    st.title("Live market analysis")
    st.caption("Uses Finnhub quotes, Yahoo Finance history, English FinBERT, and Groq.")
    if not st.sidebar.button("Run Strategic Analysis", type="primary"):
        return

    try:
        import pandas as pd
        from get_stock_trend import get_stock_historical_trend
        from dotenv import load_dotenv
    except ModuleNotFoundError as exc:
        st.warning(f"Live analysis requires the full app dependencies (missing {exc.name}). "
                   "Install src/app/requirements.txt to enable this view.")
        return

    load_dotenv()
    missing_keys = [key for key in ("FINNHUB_API_KEY", "GROQ_API_KEY") if not os.getenv(key)]
    if missing_keys:
        st.warning(f"Configure {', '.join(missing_keys)} to run live analysis.")
        return

    from main_agent import run_financial_agent_analysis

    model_tool = get_model_tool()
    with st.spinner(f"Agent is analyzing {selected_ticker}... Please wait."):

        trend_df = get_stock_historical_trend(selected_ticker, days=45)
        result_data = run_financial_agent_analysis(
            selected_ticker,
            model_tool
        )

        if isinstance(result_data, dict) and "agent_analysis" in result_data:
            report = result_data["agent_analysis"]
            news_list = result_data.get("source_news", [])

            col1, col2, col3, col4 = st.columns(4)
            with col1:
                st.metric("Trading Bias", report.get("trading_bias", "N/A").upper())
            with col2:
                st.metric("Bullish Prob.", f"{report.get('bullish_probability')}%")
            with col3:
                st.metric("Confidence Score", f"{report.get('confidence_score')}/100")
            with col4:
                st.metric("Market Regime", report.get("market_regime", "N/A"))

            st.divider()
            st.subheader(f"📈 Price Trend (Last 45 Days): {selected_ticker}")
            if trend_df is not None and not trend_df.empty:
                st.line_chart(trend_df.set_index('Date'))
            else:
                st.warning(f"Trend data for {selected_ticker} is currently unavailable from API.")

            st.divider()
            st.subheader("📰 Data Retrieval & Sentiment Analysis")
            if news_list:
                df_news = pd.DataFrame(news_list)
                df_news.columns = ["#", "News Content", "Sentiment Label", "Confidence Score"]
                st.dataframe(df_news.set_index("#"), width='stretch')
            else:
                st.warning("No recent news found for this ticker in database.")

            st.subheader("🕵️ Strategic Reasoning (Chain-of-Thought)")
            with st.expander("View Full 12-Step Internal Analysis", expanded=True):
                st.write(report.get("detailed_step_by_step_reasoning"))

            c1, c2 = st.columns(2)
            with c1:
                st.success("📈 Bullish Thesis")
                for point in report.get("bullish_thesis", []):
                    st.write(f"• {point}")
            with c2:
                st.error("📉 Bearish Thesis")
                for point in report.get("bearish_thesis", []):
                    st.write(f"• {point}")

            st.warning("⚠️ Identified Risk Factors")
            risks = report.get("major_risks", [])
            st.write(", ".join(risks) if risks else "None identified.")

            st.divider()
            st.subheader("🎯 Final Analyst Verdict")
            st.info(report.get("final_reasoning"))

        else:
            st.error("Analysis failed. Check provider access and the news snapshot.")
