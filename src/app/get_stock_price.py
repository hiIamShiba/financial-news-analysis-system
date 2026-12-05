"""Real-time stock quote formatter backed by the shared security catalog and market adapter."""

from __future__ import annotations

import os
from datetime import datetime, timezone

try:
    from src.app.dashboard_market import compute_daily_move
    from src.app.securities import TICKERS_LIST, get_security
except ImportError:
    from dashboard_market import compute_daily_move
    from securities import TICKERS_LIST, get_security


def get_realtime_stock_price(ticker_input):
    """Fetch real-time stock data from Finnhub and format an English summary block."""
    raw_input = str(ticker_input or "").strip().upper()
    security = get_security(raw_input)
    if security is None:
        return f"ERROR: {raw_input} is not in supported tickers list."

    ticker = security["ticker"]
    provider_symbol = security["provider_symbols"]["finnhub"]

    try:
        import finnhub  # Lazy import so offline CI runs without finnhub-python.
        from dotenv import load_dotenv
    except ModuleNotFoundError as exc:
        return f"SYSTEM_ERROR: Missing live quote dependency ({exc.name})."

    load_dotenv()
    finnhub_api_key = os.getenv("FINNHUB_API_KEY")
    finnhub_client = finnhub.Client(api_key=finnhub_api_key)

    try:
        quote = finnhub_client.quote(provider_symbol)
        if quote is None or not quote.get("c"):
            return (
                f"DATA_ERROR: Could not retrieve price for "
                f"{ticker}. The market might be closed "
                f"or API limit reached."
            )

        move = compute_daily_move(quote.get("c"), quote.get("pc"))
        if move["status"] != "ok":
            return (
                f"DATA_ERROR: Could not retrieve price for "
                f"{ticker}. Previous close was unavailable or nonpositive."
            )

        price_change = move["change"]
        percent_change = move["change_pct"]

        trend = (
            "BULLISH/UP"
            if price_change > 0
            else "BEARISH/DOWN"
            if price_change < 0
            else "NEUTRAL/FLAT"
        )

        retrieved_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        price_block = f"### REAL-TIME MARKET DATA: {ticker} ###\n"
        price_block += f"- Retrieval Timestamp: {retrieved_utc} (UTC)\n"
        price_block += f"- Current Price: ${quote['c']}\n"
        price_block += f"- Market Trend: {trend}\n"
        price_block += (
            f"- Price Change: "
            f"{'+' if price_change > 0 else ''}"
            f"{price_change} "
            f"({percent_change}%)\n"
        )
        price_block += f"- Day High: ${quote.get('h')}\n"
        price_block += f"- Day Low: ${quote.get('l')}\n"
        price_block += f"- Open Price: ${quote.get('o')}\n"
        price_block += f"- Previous Close: ${quote.get('pc')}\n"
        return price_block
    except Exception as exc:
        return f"SYSTEM_ERROR: Finnhub API failed with message: {exc}"


if __name__ == "__main__":
    print(f"Supported Tickers: {', '.join(TICKERS_LIST)}")
    user_choice = input("Enter Ticker to fetch: ").upper()
    print("\n--- Fetching market data... ---")
    stock_info = get_realtime_stock_price(user_choice)
    print("\n[OUTPUT FOR AGENT]:")
    print(stock_info)
