"""Apply FinBERT to new or edited article text and refresh ticker metadata."""
import argparse

if __package__:
    from .collect_news import ROOT, RAW, read_snapshot, write_snapshot
else:
    from collect_news import ROOT, RAW, read_snapshot, write_snapshot

OUTPUT = ROOT / "data/processed/news_with_sentiment.json"
LOCAL_MODEL = ROOT / "model/finbert_fine_tuned"
PUBLISHED_MODEL = "PhongTuThe/finbert-financial-sentiment"
REVISION = "5d87bdaec1c997dd8d8feb0750343191b06131af"


def update(articles, previous, classify, model_id):
    pending = []
    for key, row in articles.items():
        old = previous.get(key, {})
        if (old.get("title") == row["title"] and old.get("summary") == row["summary"]
                and old.get("sentiment") in {"Positive", "Negative", "Neutral"}
                and isinstance(old.get("sentiment_score"), (int, float))):
            for field in ("sentiment", "sentiment_score", "sentiment_model"):
                if field in old:
                    row[field] = old[field]
        else:
            pending.append(key)
    if pending:
        texts = [f"{articles[key]['title']}. {articles[key]['summary']}" for key in pending]
        predictions = classify(texts)
        for key, prediction in zip(pending, predictions, strict=True):
            label = prediction["label"].capitalize()
            if label not in {"Positive", "Negative", "Neutral"}:
                raise ValueError(f"Unknown sentiment label {label!r}")
            articles[key].update(sentiment=label, sentiment_score=prediction["score"],
                                 sentiment_model=model_id)
    return len(pending)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", action="store_true", help="Use the pinned public project checkpoint")
    args = parser.parse_args()
    articles = read_snapshot(RAW)
    previous = read_snapshot(OUTPUT) if OUTPUT.exists() else {}
    model = PUBLISHED_MODEL if args.published else str(LOCAL_MODEL)
    model_id = f"{PUBLISHED_MODEL}@{REVISION}" if args.published else LOCAL_MODEL.name

    def classify(texts):
        import torch
        from transformers import pipeline
        on_gpu = torch.cuda.is_available()
        classifier = pipeline("text-classification", model=model,
                              revision=REVISION if args.published else None, device=0 if on_gpu else -1)
        # Group similar lengths so a long summary does not pad every short headline.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        results = [None] * len(texts)
        for start in range(0, len(order), 256):
            batch = order[start:start + 256]
            scores = classifier([texts[i] for i in batch], batch_size=16, truncation=True, max_length=512)
            for index, score in zip(batch, scores, strict=True):
                results[index] = score
        return results

    count = update(articles, previous, classify, model_id)
    write_snapshot(OUTPUT, articles)
    print(f"Classified {count} articles; {len(articles)} IDs in the processed snapshot")


if __name__ == "__main__":
    main()
