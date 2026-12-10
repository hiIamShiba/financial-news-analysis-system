"""Run the daily pipeline in a fresh checkout; enable pushes only after rehearsal."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


REPOSITORY = "https://github.com/hiIamShiba/financial-news-analysis-system.git"
REPORT = ".finnhub-cache/run-report.json"
HISTORY = "data/raw/collection_runs.jsonl"


def collect(checkout, publish):
    def run(*args):
        subprocess.run(args, cwd=checkout, check=True)

    run(sys.executable, "src/ingestion/collect_news.py", "--report", REPORT)
    run(sys.executable, "src/ingestion/sentiment_inference.py", "--published",
        "--report", REPORT, "--history", HISTORY)
    refresh = ["--refresh-session"] if os.environ.get("REFRESH_SESSION") == "1" else []
    run(sys.executable, "src/app/publish_research.py", "--collection-report", REPORT, *refresh,
        "--market-provider", "yfinance", "--allow-public-stance", "--llm-delay-seconds", "65",
        "--publish-dir", "data/published", "--shadow-dir", ".finnhub-cache/shadow")
    telemetry = checkout / ".finnhub-cache/shadow/telemetry/pipeline_runs.jsonl"
    if telemetry.exists():
        record = json.loads(telemetry.read_text(encoding="utf-8").splitlines()[-1])
        if record["missing_sessions"]:
            raise RuntimeError(f"Missing research sessions: {record['missing_sessions']}")

    run("git", "add", "--", "data/raw/bert_news_db*.json", "data/raw/finnhub_through.txt",
        HISTORY, "data/processed/news_with_sentiment*.json")
    if (checkout / "data/published/research/v1").is_dir():
        run("git", "add", "--", "data/published/research/v1")
    run("git", "diff", "--cached", "--stat")
    if publish and subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=checkout):
        run("git", "-c", "user.name=News Collector", "-c", "user.email=news-collector@users.noreply.github.com",
            "commit", "-m", "Refresh Finnhub company news")
        run("git", "push", "origin", "HEAD:main")


def main():
    mode = os.environ.get("PUBLISH_MODE", "preview")
    if mode not in {"preview", "push"}:
        raise ValueError("PUBLISH_MODE must be preview or push")
    with tempfile.TemporaryDirectory() as temp:
        checkout = Path(temp) / "repository"
        subprocess.run(["git", "clone", "--depth=1", "--branch", "main", REPOSITORY, str(checkout)],
                       check=True)
        if mode == "push":
            key = Path(temp) / "deploy-key"
            key.touch(mode=0o600)
            key.write_bytes(Path("/secrets/github/key").read_bytes())
            os.environ["GIT_SSH_COMMAND"] = f"ssh -i {key} -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes"
            subprocess.run(["git", "remote", "set-url", "--push", "origin",
                            "git@github.com:hiIamShiba/financial-news-analysis-system.git"],
                           cwd=checkout, check=True)
        collect(checkout, mode == "push")


if __name__ == "__main__":
    main()
