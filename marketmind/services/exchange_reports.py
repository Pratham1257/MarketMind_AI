"""End-of-day equity directory and exchange bhavcopy imports."""
import csv
import gzip
import io
import json
import logging
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

from marketmind.config import Settings
from marketmind.db import Database

IST = timezone(timedelta(hours=5, minutes=30))
DIRECTORIES = {
    "nse.csv": "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
    "sme.csv": "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv",
    "BSE.json.gz": "https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz",
}


def download(url):
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as response:
        return response.read()


def directory(exchange, read):
    records = {}
    if exchange == "NSE":
        for filename, index, minimum in [("nse.csv", 6, 2000), ("sme.csv", 5, 300)]:
            rows = list(csv.reader(io.StringIO(read(filename).decode("utf-8-sig"))))
            if len(rows) < minimum or rows[0][0].strip() != "SYMBOL":
                raise ValueError("Incomplete NSE directory")
            for row in rows[1:]:
                if row and not row[0].endswith("-RE"):
                    records[row[index].strip()] = (row[0].strip().upper(), row[1].strip())
    else:
        for item in json.loads(gzip.decompress(read("BSE.json.gz"))):
            if (item["segment"] == "BSE_EQ" and item["instrument_type"] not in {"F","G","E","IF","R"}
                    and item.get("isin","").startswith(("INE","IN9"))):
                records[item["isin"]] = (item["trading_symbol"].strip().upper(), item["name"].strip())
        if len(records) < 4000:
            raise ValueError("Incomplete BSE directory")
    return records


def report_url(exchange, day):
    if exchange == "NSE":
        return f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    return f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV"


def parse_report(raw, exchange, day, records):
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            raw = archive.read(archive.namelist()[0])
    result = []
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        if row["Src"] != exchange or row["TradDt"] != str(day):
            raise ValueError("Report source or date mismatch")
        listing = records.get(row["ISIN"])
        if not listing or row["FinInstrmTp"] != "STK":
            continue
        result.append(dict(symbol=listing[0], date=str(day), open=row["OpnPric"],
                           high=row["HghPric"], low=row["LwPric"], close=row["ClsPric"],
                           volume=row["TtlTradgVol"]))
    return result


def refresh(db, exchange, local=False):
    folder = db.path.parent
    records = directory(exchange, lambda name: (folder/name).read_bytes() if local
                        else download(DIRECTORIES[name]))
    companies = [dict(symbol=s, name=n, currency="INR", country="India", security_type="Equity")
                 for s, n in records.values()]
    if len(companies) < db.count_companies(exchange) * 0.9:
        raise ValueError("Unexpected listing count drop")
    db.upsert_companies(exchange, companies, "NSE equity lists" if exchange == "NSE" else "Upstox BSE instruments")
    today = datetime.now(IST).date()
    source = exchange + " bhavcopy"
    with db.connect() as conn:
        known = {r[0] for r in conn.execute(
            "SELECT trading_date FROM prices WHERE exchange=? AND source=? GROUP BY trading_date HAVING count(*)>500",
            (exchange, source))}
    saved = 0
    for offset in range(22):
        day = today - timedelta(days=offset)
        if day.weekday() > 4 or str(day) in known:
            continue
        try:
            raw = (folder/f"{exchange}-{day}.bhav").read_bytes() if local else download(report_url(exchange, day))
            rows = parse_report(raw, exchange, day, records)
            if len(rows) < 500:
                raise ValueError("Incomplete daily file")
            count, rejected = db.upsert_prices(exchange, None, rows, source)
            saved += count
            if rejected:
                logging.warning("%s %s rejected %d rows", exchange, day, rejected)
        except Exception as exc:
            logging.warning("%s %s report unavailable: %s", exchange, day, exc)
    return dict(listings=len(companies), prices_saved=saved)


def start_public_updates(app):
    def worker():
        while True:
            for exchange in app.settings.exchanges:
                if exchange not in ("NSE", "BSE"):
                    continue
                try:
                    result = refresh(app.database, exchange)
                except Exception as exc:
                    logging.exception("Directory refresh failed")
                    result = {"error": str(exc)}
                app.public_status[exchange] = dict(result, checked=datetime.now(IST).isoformat(timespec="minutes"))
            threading.Event().wait(3600)
    threading.Thread(target=worker, daemon=True, name="exchange-reports").start()


if __name__ == "__main__":
    db = Database(Settings.from_env().database_path)
    db.initialize()
    for ex in ("NSE", "BSE"):
        print(ex, refresh(db, ex))
