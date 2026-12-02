import json
import re
from datetime import date
from pathlib import Path

import streamlit as st

from news_store import get_news
from replay_summary import summarize_news


EXAMPLE_PATH = Path(__file__).resolve().parents[2] / "evaluation/examples/parallel.json"


def plain_markdown(text):
    """Keep punctuation in publisher text from creating links or formatting."""
    return re.sub(r"([\\`*_{}\[\]()<>#$!|~])", r"\\\1", text)


def show_language_example():
    if not EXAMPLE_PATH.is_file():
        return

    with st.expander("English and Vietnamese sentiment example"):
        for row in json.loads(EXAMPLE_PATH.read_text(encoding="utf-8")):
            st.markdown(f"**{row['language'].upper()} · {row['predicted_label']}**")
            st.text(row["text"])
            st.caption(f"{row['model']} · revision {row['revision']}")


def render_replay(ticker):
    cutoff = st.sidebar.date_input(
        "Published through", value=date(2026, 5, 12), key="as_of",
        help="Includes the whole day on the snapshot's recorded calendar.",
    )
    st.title("Historical news replay")
    st.caption(f"{ticker} · Through {cutoff:%d %B %Y} · Up to 10 articles, latest first")
    articles = get_news(ticker, cutoff)
    if articles:
        st.header("In the headlines")
        for claim in summarize_news(articles):
            sources = " ".join(
                f"[Source {news_id}](#article-{news_id})" for news_id in claim["news_ids"]
            )
            st.markdown(f"{plain_markdown(claim['text'])}  {sources}")

        st.header("Source articles")
        for article in articles:
            with st.container(border=True):
                st.subheader(plain_markdown(article["title"]), anchor=f"article-{article['news_id']}")
                st.caption(
                    f"{article['pubDate']} · {article['publisher']} · "
                    f"FinBERT sentiment: {article['sentiment']} ({article['sentiment_score']:.0%})"
                )
                if article["summary"]:
                    st.text(article["summary"])
                if article["link"].startswith(("https://", "http://")):
                    st.link_button("Open article", article["link"])
    else:
        st.info(f"No articles in the snapshot for {ticker} through {cutoff:%d %B %Y}.")

    show_language_example()
