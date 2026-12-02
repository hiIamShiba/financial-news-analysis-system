"""Build cited summaries directly from the selected replay articles."""

from collections.abc import Iterable


MAX_STATEMENTS = 3


def summarize_news(articles: Iterable[dict]) -> list[dict]:
    """Cite up to three distinct headlines or descriptions in selection order."""
    citations_by_text = {}
    for article in articles:
        title = (article.get("title") or "").strip()
        text = title or (article.get("summary") or "").strip()
        if text:
            citations_by_text.setdefault(text, []).append(article["news_id"])

    statements = [
        {"text": text, "news_ids": news_ids}
        for text, news_ids in citations_by_text.items()
    ]
    return statements[:MAX_STATEMENTS]
