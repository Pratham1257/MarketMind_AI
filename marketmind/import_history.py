"""Import locally downloaded Yahoo Finance daily chart JSON into MarketMind."""
import json
from datetime import datetime, timedelta, timezone

from marketmind.config import Settings
from marketmind.db import Database

SECTORS = {
    "Energy": "RELIANCE ONGC", "Technology": "TCS INFY WIPRO",
    "Banking": "HDFCBANK ICICIBANK SBIN AXISBANK",
    "Consumer staples": "ITC HINDUNILVR", "Industrials": "LT",
    "Healthcare": "SUNPHARMA DRREDDY", "Telecommunications": "BHARTIARTL",
    "Automobiles": "MARUTI", "Consumer discretionary": "TITAN",
    "Utilities": "NTPC POWERGRID", "Materials": "TATASTEEL",
}
IST = timezone(timedelta(hours=5, minutes=30))


def main():
    db = Database(Settings.from_env().database_path)
    db.initialize()
    for exchange, suffix in (("NSE", "NS"), ("BSE", "BO")):
        for sector, symbols in SECTORS.items():
            for symbol in symbols.split():
                ticker = f"{symbol}.{suffix}"
                path = db.path.parent / f"{ticker}.json"
                if not path.exists():
                    print("Missing", ticker)
                    continue
                chart = json.loads(path.read_bytes())["chart"]["result"][0]
                meta = chart["meta"]
                if (meta["symbol"], meta["fullExchangeName"], meta["currency"]) != (ticker, exchange, "INR"):
                    raise ValueError(ticker)
                quotes = chart["indicators"]["quote"][0]
                adjusted = chart["indicators"]["adjclose"][0]["adjclose"]
                rows = []
                for i, ts in enumerate(chart["timestamp"]):
                    day = datetime.fromtimestamp(ts, IST).date().isoformat()
                    rows.append(dict(date=day, adjusted_close=adjusted[i],
                                     **{k: quotes[k][i] for k in ("open","high","low","close","volume")}))
                source = f"Yahoo Finance ({ticker})"
                db.upsert_companies(exchange, [dict(symbol=symbol, name=meta["longName"],
                    currency="INR", country="India", security_type="Equity", sector=sector)],
                    source, full_listing=False)
                saved, rejected = db.upsert_prices(exchange, symbol, rows, source)
                print(ticker, saved, rejected, rows[-1]["date"])


if __name__ == "__main__":
    main()
