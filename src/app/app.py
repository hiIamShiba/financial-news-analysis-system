import streamlit as st

from replay_ui import render_replay


TICKERS = (
    "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "BRK-B",
    "LLY", "V", "JPM", "WMT", "JNJ", "MA", "PG",
)

st.set_page_config(page_title="Financial news research", page_icon="📈", layout="wide")
mode = st.sidebar.radio("View", ["Historical replay", "Live analysis"])
ticker = st.sidebar.selectbox("Company ticker", TICKERS, key="ticker")

if mode == "Historical replay":
    render_replay(ticker)
else:
    from live_ui import render_live_analysis

    render_live_analysis(ticker)

st.divider()
st.caption("Industrial NLP research project. For educational use.")
