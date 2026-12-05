"""Historical closing-price trend helper backed by the shared security catalog."""

from __future__ import annotations

from datetime import datetime, timedelta

try:
    from src.app.dashboard_market import get_ny_timezone, get_session_market
    from src.app.securities import get_security
except ImportError:
    from dashboard_market import get_ny_timezone, get_session_market
    from securities import get_security


def get_stock_historical_trend(ticker, days=30):
    """Fetch split-adjusted daily close prices for the Streamlit live chart."""
    try:
        import pandas as pd  # Lazy import so offline CI runs without pandas/yfinance.
        import yfinance as yf
    except ModuleNotFoundError as exc:
        print(f"Missing live trend dependency ({exc.name}).")
        return None

    security = get_security(ticker)
    yf_symbol = security["provider_symbols"]["yfinance"] if security is not None else str(ticker).strip().upper()
    canonical = security["ticker"] if security is not None else yf_symbol

    try:
        now_ny = datetime.now(get_ny_timezone())
        start_cutoff = (now_ny.date() - timedelta(days=days)).isoformat()

        if security is not None and days <= 50:
            snapshot = get_session_market(
                canonical,
                now_ny.date().isoformat(),
                now_ny.isoformat(),
                provider="yfinance",
            )
            observations = [
                obs for obs in snapshot.get("observations", [])
                if obs["session_date"] >= start_cutoff
            ]
            if not observations:
                print(f"No data found for {canonical} using Yahoo Finance.")
                return None
            return pd.DataFrame(
                [{"Date": obs["session_date"], "Price": obs["close"]} for obs in observations]
            )

        stock = yf.Ticker(yf_symbol)
        end_date = now_ny.date() + timedelta(days=1)
        start_date = now_ny.date() - timedelta(days=days)
        df_history = stock.history(start=start_date, end=end_date, auto_adjust=False)

        if df_history.empty:
            print(f"No data found for {canonical} using Yahoo Finance.")
            return None

        df_history = df_history.reset_index()
        df_history = df_history[["Date", "Close"]]
        df_history.columns = ["Date", "Price"]
        df_history["Date"] = df_history["Date"].dt.strftime("%Y-%m-%d")
        return df_history
    except Exception as exc:
        print(f"Yahoo Finance Error for {canonical}: {exc}")
        return None


if __name__ == "__main__":
    test_df = get_stock_historical_trend("AAPL")
    if test_df is not None:
        print(test_df.tail())
