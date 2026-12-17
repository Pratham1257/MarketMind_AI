from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS companies (
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    name TEXT NOT NULL,
    currency TEXT,
    country TEXT,
    security_type TEXT,
    sector TEXT,
    industry TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,
    source_updated_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    PRIMARY KEY (exchange, symbol)
);
CREATE INDEX IF NOT EXISTS idx_companies_name ON companies(name);
CREATE INDEX IF NOT EXISTS idx_companies_sector ON companies(exchange, sector);

CREATE TABLE IF NOT EXISTS prices (
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    adjusted_close REAL,
    volume INTEGER NOT NULL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (exchange, symbol, trading_date),
    FOREIGN KEY (exchange, symbol) REFERENCES companies(exchange, symbol)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_prices_date ON prices(exchange, trading_date);

CREATE TABLE IF NOT EXISTS benchmark_prices (
    exchange TEXT NOT NULL,
    ticker TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    adjusted_close REAL,
    volume INTEGER NOT NULL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (exchange, ticker, trading_date)
);
CREATE INDEX IF NOT EXISTS idx_benchmark_prices_date
    ON benchmark_prices(exchange, ticker, trading_date);

CREATE TABLE IF NOT EXISTS fundamentals (
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    sector TEXT,
    industry TEXT,
    market_cap REAL,
    pe_ratio REAL,
    pb_ratio REAL,
    eps REAL,
    revenue REAL,
    net_income REAL,
    source TEXT NOT NULL,
    data_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (exchange, symbol, as_of_date),
    FOREIGN KEY (exchange, symbol) REFERENCES companies(exchange, symbol)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS financial_statements (
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    statement_type TEXT NOT NULL,
    period_type TEXT NOT NULL,
    period_end TEXT NOT NULL,
    currency TEXT,
    source TEXT NOT NULL,
    data_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (exchange, symbol, statement_type, period_type, period_end),
    FOREIGN KEY (exchange, symbol) REFERENCES companies(exchange, symbol)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS announcements (
    announcement_id TEXT PRIMARY KEY,
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    published_at TEXT,
    title TEXT NOT NULL,
    summary TEXT,
    url TEXT,
    publisher TEXT,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    FOREIGN KEY (exchange, symbol) REFERENCES companies(exchange, symbol)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_announcements_symbol_date
    ON announcements(exchange, symbol, published_at);

CREATE TABLE IF NOT EXISTS earnings_events (
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    report_date TEXT NOT NULL,
    fiscal_period_end TEXT NOT NULL DEFAULT '',
    before_after_market TEXT,
    currency TEXT,
    actual REAL,
    estimate REAL,
    difference REAL,
    surprise_pct REAL,
    source TEXT NOT NULL,
    data_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (exchange, symbol, report_date, fiscal_period_end),
    FOREIGN KEY (exchange, symbol) REFERENCES companies(exchange, symbol)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_earnings_events_symbol_date
    ON earnings_events(exchange, symbol, report_date);

CREATE TABLE IF NOT EXISTS ipo_events (
    source TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    name TEXT NOT NULL,
    board TEXT,
    sector TEXT,
    industry TEXT,
    status TEXT,
    stage TEXT,
    is_listed INTEGER,
    symbol TEXT,
    exchange TEXT,
    currency TEXT,
    open_date TEXT,
    close_date TEXT,
    allotment_date TEXT,
    listing_date TEXT,
    price_min REAL,
    price_max REAL,
    issue_price REAL,
    issue_size REAL,
    lot_size INTEGER,
    subscription_total REAL,
    gmp_price REAL,
    gmp_percentage REAL,
    gmp_updated_at TEXT,
    listing_price REAL,
    listing_gain_pct REAL,
    current_price REAL,
    current_gain_pct REAL,
    web_url TEXT,
    data_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (source, provider_id)
);
CREATE INDEX IF NOT EXISTS idx_ipo_events_dates
    ON ipo_events(source, open_date, listing_date);
CREATE INDEX IF NOT EXISTS idx_ipo_events_status
    ON ipo_events(source, status);

CREATE TABLE IF NOT EXISTS ipo_metric_history (
    source TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    metric_type TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    metric_value REAL,
    data_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (
        source, provider_id, metric_type, observed_at, category
    ),
    FOREIGN KEY (source, provider_id) REFERENCES ipo_events(source, provider_id)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_ipo_metric_history_date
    ON ipo_metric_history(source, provider_id, metric_type, observed_at);

CREATE TABLE IF NOT EXISTS sync_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    companies_seen INTEGER NOT NULL DEFAULT 0,
    rows_saved INTEGER NOT NULL DEFAULT 0,
    rows_rejected INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_runs_started ON sync_runs(started_at DESC);

CREATE TABLE IF NOT EXISTS provider_usage (
    usage_date TEXT NOT NULL,
    source TEXT NOT NULL,
    api_call_credits INTEGER NOT NULL DEFAULT 0,
    daily_budget INTEGER NOT NULL,
    PRIMARY KEY (usage_date, source)
);

CREATE TABLE IF NOT EXISTS refresh_state (
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    dataset TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    PRIMARY KEY (exchange, symbol, dataset),
    FOREIGN KEY (exchange, symbol) REFERENCES companies(exchange, symbol)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS global_refresh_state (
    source TEXT NOT NULL,
    dataset TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    PRIMARY KEY (source, dataset)
);
"""

DATA_SOURCE = "EOD Historical Data (EODHD)"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _required_number(value: Any) -> float | None:
    parsed = _number(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def _valid_date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(SCHEMA)
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(provider_usage)"
                ).fetchall()
            }
            if "request_count" in columns:
                connection.execute(
                    "ALTER TABLE provider_usage "
                    "RENAME COLUMN request_count TO api_call_credits"
                )
                today = datetime.now(timezone.utc).date().isoformat()
                legacy_sources = connection.execute(
                    """
                    SELECT source, MAX(daily_budget) AS daily_budget
                    FROM provider_usage GROUP BY source
                    """
                ).fetchall()
                for row in legacy_sources:
                    connection.execute(
                        """
                        INSERT INTO provider_usage (
                            usage_date, source, api_call_credits, daily_budget
                        ) VALUES (?, ?, ?, ?)
                        ON CONFLICT(usage_date, source) DO UPDATE SET
                            api_call_credits = MAX(
                                provider_usage.api_call_credits,
                                excluded.api_call_credits
                            ),
                            daily_budget = excluded.daily_budget
                        """,
                        (today, row["source"], row["daily_budget"], row["daily_budget"]),
                    )

    def upsert_companies(
        self, exchange: str, rows: list[dict[str, Any]], source: str = DATA_SOURCE,
        *, full_listing: bool = True,
    ) -> int:
        now = utc_now()
        normalized: list[tuple[Any, ...]] = []
        for row in rows:
            symbol = str(row.get("symbol", "")).strip().upper()
            name = str(row.get("name", "")).strip()
            if not symbol or not name:
                continue
            normalized.append(
                (
                    exchange.upper(),
                    symbol,
                    name,
                    row.get("currency"),
                    row.get("country"),
                    row.get("security_type"),
                    row.get("sector"),
                    row.get("industry"),
                    source,
                    row.get("source_updated_at"),
                    now,
                    now,
                )
            )
        if not normalized:
            return 0

        with self.connect() as connection:
            if full_listing:
                connection.execute(
                    "UPDATE companies SET active = 0 WHERE exchange = ?",
                    (exchange.upper(),),
                )
            connection.executemany(
                """
                INSERT INTO companies (
                    exchange, symbol, name, currency, country, security_type,
                    sector, industry, source, source_updated_at, first_seen_at,
                    last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(exchange, symbol) DO UPDATE SET
                    name = excluded.name,
                    currency = excluded.currency,
                    country = excluded.country,
                    security_type = excluded.security_type,
                    sector = COALESCE(excluded.sector, companies.sector),
                    industry = COALESCE(excluded.industry, companies.industry),
                    active = 1,
                    source = excluded.source,
                    source_updated_at = excluded.source_updated_at,
                    last_seen_at = excluded.last_seen_at
                """,
                normalized,
            )
        return len(normalized)

    def upsert_prices(
        self, exchange: str, symbol: str | None, rows: list[dict[str, Any]],
        source: str = DATA_SOURCE,
    ) -> tuple[int, int]:
        normalized: list[tuple[Any, ...]] = []
        rejected = 0
        for row in rows:
            trading_date = _valid_date(row.get("date"))
            open_price = _required_number(row.get("open"))
            high = _required_number(row.get("high"))
            low = _required_number(row.get("low"))
            close = _required_number(row.get("close"))
            volume = _number(row.get("volume"))
            adjusted_close = _required_number(row.get("adjusted_close"))
            if (
                trading_date is None
                or None in (open_price, high, low, close, volume)
                or volume < 0
                or not volume.is_integer()
                or low > min(open_price, close)
                or high < max(open_price, close)
                or high < low
            ):
                rejected += 1
                continue
            normalized.append(
                (
                    exchange.upper(),
                    (symbol or row['symbol']).upper(),
                    trading_date,
                    open_price,
                    high,
                    low,
                    close,
                    adjusted_close,
                    int(volume),
                    source,
                    utc_now(),
                )
            )

        if normalized:
            with self.connect() as connection:
                connection.executemany(
                    """
                    INSERT INTO prices (
                        exchange, symbol, trading_date, open, high, low, close,
                        adjusted_close, volume, source, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(exchange, symbol, trading_date) DO UPDATE SET
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        adjusted_close = COALESCE(excluded.adjusted_close, prices.adjusted_close),
                        volume = excluded.volume,
                        source = excluded.source,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized), rejected

    def upsert_benchmark_prices(
        self, exchange: str, ticker: str, rows: list[dict[str, Any]],
        source: str = DATA_SOURCE,
    ) -> tuple[int, int]:
        normalized = []
        rejected = 0
        for row in rows:
            trading_date = _valid_date(row.get("date"))
            opening = _required_number(row.get("open"))
            high = _required_number(row.get("high"))
            low = _required_number(row.get("low"))
            close = _required_number(row.get("close"))
            adjusted_close = _required_number(row.get("adjusted_close"))
            volume = _number(row.get("volume"))
            if (
                trading_date is None
                or None in (opening, high, low, close, volume)
                or volume < 0
                or not volume.is_integer()
                or low > min(opening, close)
                or high < max(opening, close)
                or high < low
            ):
                rejected += 1
                continue
            normalized.append(
                (
                    exchange.upper(),
                    ticker.upper(),
                    trading_date,
                    opening,
                    high,
                    low,
                    close,
                    adjusted_close,
                    int(volume),
                    source,
                    utc_now(),
                )
            )
        if normalized:
            with self.connect() as connection:
                connection.executemany(
                    """
                    INSERT INTO benchmark_prices (
                        exchange, ticker, trading_date, open, high, low, close,
                        adjusted_close, volume, source, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(exchange, ticker, trading_date) DO UPDATE SET
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        adjusted_close = excluded.adjusted_close,
                        volume = excluded.volume,
                        source = excluded.source,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized), rejected

    def get_market_benchmark(self, exchange: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            benchmark = connection.execute(
                """
                SELECT ticker, MAX(fetched_at) AS fetched_at
                FROM benchmark_prices
                WHERE exchange = ?
                GROUP BY ticker
                ORDER BY fetched_at DESC
                LIMIT 1
                """,
                (exchange.upper(),),
            ).fetchone()
            if benchmark is None:
                return None
            rows = connection.execute(
                """
                SELECT trading_date, open, high, low, close, adjusted_close,
                       volume, source, fetched_at
                FROM benchmark_prices
                WHERE exchange = ? AND ticker = ?
                ORDER BY trading_date DESC
                LIMIT 5000
                """,
                (exchange.upper(), benchmark["ticker"]),
            ).fetchall()
        return {
            "ticker": benchmark["ticker"],
            "fetched_at": benchmark["fetched_at"],
            "prices": [dict(row) for row in reversed(rows)],
        }

    def latest_benchmark_date(self, exchange: str, ticker: str) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT MAX(trading_date) AS latest_date
                FROM benchmark_prices
                WHERE exchange = ? AND ticker = ?
                """,
                (exchange.upper(), ticker.upper()),
            ).fetchone()
        return row["latest_date"]

    def upsert_fundamentals(
        self, exchange: str, symbol: str, row: dict[str, Any],
        source: str = DATA_SOURCE,
    ) -> None:
        as_of = _valid_date(row.get("as_of_date")) or date.today().isoformat()
        data = row.get("data", {})
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO fundamentals (
                    exchange, symbol, as_of_date, sector, industry, market_cap,
                    pe_ratio, pb_ratio, eps, revenue, net_income, source,
                    data_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(exchange, symbol, as_of_date) DO UPDATE SET
                    sector = excluded.sector,
                    industry = excluded.industry,
                    market_cap = excluded.market_cap,
                    pe_ratio = excluded.pe_ratio,
                    pb_ratio = excluded.pb_ratio,
                    eps = excluded.eps,
                    revenue = excluded.revenue,
                    net_income = excluded.net_income,
                    source = excluded.source,
                    data_json = excluded.data_json,
                    fetched_at = excluded.fetched_at
                """,
                (
                    exchange.upper(),
                    symbol.upper(),
                    as_of,
                    row.get("sector"),
                    row.get("industry"),
                    _number(row.get("market_cap")),
                    _number(row.get("pe_ratio")),
                    _number(row.get("pb_ratio")),
                    _number(row.get("eps")),
                    _number(row.get("revenue")),
                    _number(row.get("net_income")),
                    source,
                    json.dumps(data, ensure_ascii=True, separators=(",", ":")),
                    utc_now(),
                ),
            )
            connection.execute(
                """
                UPDATE companies SET
                    sector = COALESCE(?, sector),
                    industry = COALESCE(?, industry)
                WHERE exchange = ? AND symbol = ?
                """,
                (row.get("sector"), row.get("industry"), exchange.upper(), symbol.upper()),
            )

    def upsert_statements(
        self, exchange: str, symbol: str, rows: list[dict[str, Any]],
        source: str = DATA_SOURCE,
    ) -> int:
        normalized = []
        for row in rows:
            period_end = _valid_date(row.get("period_end"))
            statement_type = row.get("statement_type")
            period_type = row.get("period_type")
            data = row.get("data")
            if (
                period_end is None
                or statement_type not in {"income", "balance_sheet", "cash_flow"}
                or period_type not in {"annual", "quarterly"}
                or not isinstance(data, dict)
            ):
                continue
            normalized.append(
                (
                    exchange.upper(),
                    symbol.upper(),
                    statement_type,
                    period_type,
                    period_end,
                    row.get("currency"),
                    source,
                    json.dumps(data, ensure_ascii=True, separators=(",", ":")),
                    utc_now(),
                )
            )
        if normalized:
            with self.connect() as connection:
                connection.executemany(
                    """
                    INSERT INTO financial_statements (
                        exchange, symbol, statement_type, period_type, period_end,
                        currency, source, data_json, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(exchange, symbol, statement_type, period_type, period_end)
                    DO UPDATE SET
                        currency = excluded.currency,
                        source = excluded.source,
                        data_json = excluded.data_json,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized)

    def upsert_announcements(
        self, exchange: str, symbol: str, rows: list[dict[str, Any]],
        source: str = DATA_SOURCE,
    ) -> int:
        normalized = []
        for row in rows:
            announcement_id = str(row.get("id", "")).strip()
            title = str(row.get("title", "")).strip()
            if not announcement_id or not title:
                continue
            normalized.append(
                (
                    announcement_id,
                    exchange.upper(),
                    symbol.upper(),
                    row.get("published_at"),
                    title,
                    row.get("summary"),
                    row.get("url"),
                    row.get("publisher"),
                    source,
                    utc_now(),
                )
            )
        if normalized:
            with self.connect() as connection:
                connection.executemany(
                    """
                    INSERT INTO announcements (
                        announcement_id, exchange, symbol, published_at, title,
                        summary, url, publisher, source, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(announcement_id) DO UPDATE SET
                        published_at = excluded.published_at,
                        title = excluded.title,
                        summary = excluded.summary,
                        url = excluded.url,
                        publisher = excluded.publisher,
                        source = excluded.source,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized)

    def upsert_earnings_events(
        self, exchange: str, symbol: str, rows: list[dict[str, Any]],
        source: str = DATA_SOURCE,
    ) -> int:
        normalized = []
        for row in rows:
            report_date = _valid_date(row.get("report_date"))
            if report_date is None:
                continue
            normalized.append(
                (
                    exchange.upper(),
                    symbol.upper(),
                    report_date,
                    _valid_date(row.get("date")) or "",
                    row.get("before_after_market"),
                    row.get("currency"),
                    _number(row.get("actual")),
                    _number(row.get("estimate")),
                    _number(row.get("difference")),
                    _number(row.get("percent")),
                    source,
                    json.dumps(row, ensure_ascii=True, separators=(",", ":")),
                    utc_now(),
                )
            )
        if normalized:
            with self.connect() as connection:
                connection.executemany(
                    """
                    INSERT INTO earnings_events (
                        exchange, symbol, report_date, fiscal_period_end,
                        before_after_market, currency, actual, estimate,
                        difference, surprise_pct, source, data_json, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(exchange, symbol, report_date, fiscal_period_end)
                    DO UPDATE SET
                        before_after_market = excluded.before_after_market,
                        currency = excluded.currency,
                        actual = excluded.actual,
                        estimate = excluded.estimate,
                        difference = excluded.difference,
                        surprise_pct = excluded.surprise_pct,
                        source = excluded.source,
                        data_json = excluded.data_json,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized)

    def upsert_ipo_events(
        self, source: str, rows: list[dict[str, Any]]
    ) -> int:
        now = utc_now()
        normalized = []

        def numeric(value: Any) -> float | None:
            if isinstance(value, str):
                value = value.replace(",", "").strip().rstrip("%")
            return _number(value)

        for row in rows:
            provider_id = str(row.get("slug") or row.get("code") or "").strip()
            name = str(row.get("display_name") or row.get("name") or "").strip()
            if not provider_id or not name:
                continue
            gmp = row.get("gmp") if isinstance(row.get("gmp"), dict) else {}
            normalized.append(
                (
                    source,
                    provider_id,
                    name,
                    row.get("type") or row.get("deal_type"),
                    row.get("sector"),
                    row.get("industry"),
                    row.get("status") or row.get("deal_type"),
                    row.get("stage"),
                    int(row["is_listed"]) if isinstance(row.get("is_listed"), bool) else None,
                    row.get("symbol") or row.get("nse_symbol"),
                    row.get("exchange"),
                    row.get("currency"),
                    _valid_date(row.get("open_date")),
                    _valid_date(row.get("close_date")),
                    _valid_date(row.get("allotment_date")),
                    _valid_date(row.get("listing_date") or row.get("start_date")),
                    numeric(row.get("price_min") or row.get("price_from")),
                    numeric(row.get("price_max") or row.get("price_to")),
                    numeric(row.get("issue_price") or row.get("offer_price")),
                    numeric(row.get("issue_size")),
                    int(row["lot_size"]) if str(row.get("lot_size", "")).isdigit() else None,
                    numeric(row.get("subscription_total")),
                    numeric(gmp.get("price_value") or gmp.get("price")),
                    numeric(gmp.get("percentage")),
                    gmp.get("updated_at"),
                    numeric(row.get("listing_price")),
                    numeric(row.get("listing_gain_percent")),
                    numeric(row.get("cmp")),
                    numeric(row.get("current_gain_percent")),
                    row.get("web_url"),
                    json.dumps(row, ensure_ascii=True, separators=(",", ":")),
                    now,
                )
            )
        if not normalized:
            return 0
        with self.connect() as connection:
            connection.executemany(
                """
                INSERT INTO ipo_events (
                    source, provider_id, name, board, sector, industry, status,
                    stage, is_listed, symbol, exchange, currency, open_date,
                    close_date, allotment_date, listing_date, price_min, price_max,
                    issue_price, issue_size, lot_size, subscription_total,
                    gmp_price, gmp_percentage, gmp_updated_at, listing_price,
                    listing_gain_pct, current_price, current_gain_pct, web_url,
                    data_json, fetched_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(source, provider_id) DO UPDATE SET
                    name = excluded.name,
                    board = excluded.board,
                    sector = excluded.sector,
                    industry = excluded.industry,
                    status = excluded.status,
                    stage = excluded.stage,
                    is_listed = excluded.is_listed,
                    symbol = excluded.symbol,
                    exchange = excluded.exchange,
                    currency = excluded.currency,
                    open_date = excluded.open_date,
                    close_date = excluded.close_date,
                    allotment_date = excluded.allotment_date,
                    listing_date = excluded.listing_date,
                    price_min = excluded.price_min,
                    price_max = excluded.price_max,
                    issue_price = excluded.issue_price,
                    issue_size = excluded.issue_size,
                    lot_size = excluded.lot_size,
                    subscription_total = excluded.subscription_total,
                    gmp_price = excluded.gmp_price,
                    gmp_percentage = excluded.gmp_percentage,
                    gmp_updated_at = excluded.gmp_updated_at,
                    listing_price = excluded.listing_price,
                    listing_gain_pct = excluded.listing_gain_pct,
                    current_price = excluded.current_price,
                    current_gain_pct = excluded.current_gain_pct,
                    web_url = excluded.web_url,
                    data_json = excluded.data_json,
                    fetched_at = excluded.fetched_at
                """,
                normalized,
            )
            metric_rows = []
            for row in rows:
                provider_id = str(row.get("slug") or row.get("code") or "").strip()
                if not provider_id:
                    continue
                gmp = row.get("gmp") if isinstance(row.get("gmp"), dict) else {}
                if gmp.get("price_value") is not None or gmp.get("price") is not None:
                    metric_rows.append(
                        (
                            source,
                            provider_id,
                            "gmp",
                            str(gmp.get("updated_at") or now),
                            "",
                            numeric(gmp.get("price_value") or gmp.get("price")),
                            json.dumps(gmp, ensure_ascii=True, separators=(",", ":")),
                            now,
                        )
                    )
                if row.get("subscription_total") is not None:
                    metric_rows.append(
                        (
                            source,
                            provider_id,
                            "subscription",
                            now,
                            "TOTAL",
                            numeric(row.get("subscription_total")),
                            json.dumps(
                                {
                                    "value": row.get("subscription_total"),
                                    "timestamp_basis": "provider_fetch_time",
                                },
                                ensure_ascii=True,
                                separators=(",", ":"),
                            ),
                            now,
                        )
                    )
            if metric_rows:
                connection.executemany(
                    """
                    INSERT INTO ipo_metric_history (
                        source, provider_id, metric_type, observed_at, category,
                        metric_value, data_json, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(
                        source, provider_id, metric_type, observed_at, category
                    ) DO UPDATE SET
                        metric_value = excluded.metric_value,
                        data_json = excluded.data_json,
                        fetched_at = excluded.fetched_at
                    """,
                    metric_rows,
                )
        return len(normalized)

    def upsert_ipo_metric_history(
        self, source: str, provider_id: str, metric_type: str,
        rows: list[dict[str, Any]],
    ) -> int:
        if metric_type not in {"gmp", "subscription"}:
            raise ValueError("metric_type must be 'gmp' or 'subscription'.")
        fetched_at = utc_now()
        normalized = []
        for row in rows:
            observed_at = str(row.get("observed_at") or "").strip()
            category = str(row.get("category") or "")
            data = row.get("data", {})
            if not observed_at or not isinstance(data, dict):
                continue
            normalized.append(
                (
                    source,
                    provider_id,
                    metric_type,
                    observed_at,
                    category,
                    _number(row.get("value")),
                    json.dumps(data, ensure_ascii=True, separators=(",", ":")),
                    fetched_at,
                )
            )
        if normalized:
            with self.connect() as connection:
                connection.executemany(
                    """
                    INSERT INTO ipo_metric_history (
                        source, provider_id, metric_type, observed_at, category,
                        metric_value, data_json, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(
                        source, provider_id, metric_type, observed_at, category
                    ) DO UPDATE SET
                        metric_value = excluded.metric_value,
                        data_json = excluded.data_json,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized)

    def get_ipos(
        self, source: str | None = None, status: str | None = None,
        search: str = "", limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if source:
            clauses.append("source = ?")
            params.append(source)
        if status:
            clauses.append("LOWER(status) = LOWER(?)")
            params.append(status)
        if search.strip():
            clauses.append("(name LIKE ? OR provider_id LIKE ?)")
            match = f"%{search.strip()}%"
            params.extend((match, match))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(min(max(limit, 1), 2000))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM ipo_events {where}
                ORDER BY COALESCE(open_date, listing_date, fetched_at) DESC,
                         name COLLATE NOCASE
                LIMIT ?
                """,
                params,
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            results.append(item)
        return results

    def get_ipo(self, source: str, provider_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM ipo_events
                WHERE source = ? AND provider_id = ?
                """,
                (source, provider_id),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["data"] = json.loads(item.pop("data_json"))
        return item

    def get_ipo_metric_history(
        self, source: str, provider_id: str, metric_type: str, limit: int = 500
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM ipo_metric_history
                WHERE source = ? AND provider_id = ? AND metric_type = ?
                ORDER BY observed_at DESC, category
                LIMIT ?
                """,
                (source, provider_id, metric_type, min(max(limit, 1), 5000)),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            results.append(item)
        return results

    def get_earnings_events(
        self, exchange: str, symbol: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM earnings_events
                WHERE exchange = ? AND symbol = ?
                ORDER BY report_date DESC
                LIMIT ?
                """,
                (exchange.upper(), symbol.upper(), min(max(limit, 1), 1000)),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            results.append(item)
        return results

    def start_sync(self, exchange: str, scope: str) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO sync_runs (exchange, scope, status, started_at)
                VALUES (?, ?, 'running', ?)
                """,
                (exchange.upper(), scope, utc_now()),
            )
            return int(cursor.lastrowid)

    def finish_sync(
        self, run_id: int, status: str, companies_seen: int = 0,
        rows_saved: int = 0, rows_rejected: int = 0, error: str | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE sync_runs SET status = ?, completed_at = ?,
                    companies_seen = ?, rows_saved = ?, rows_rejected = ?, error = ?
                WHERE run_id = ?
                """,
                (
                    status,
                    utc_now(),
                    companies_seen,
                    rows_saved,
                    rows_rejected,
                    error,
                    run_id,
                ),
            )

    def get_companies(
        self, exchange: str | None = None, search: str = "",
        sector: str = "", limit: int = 250, offset: int = 0,
    ) -> list[dict[str, Any]]:
        conditions = ["c.active = 1"]
        params: list[Any] = []
        if exchange:
            conditions.append("c.exchange = ?")
            params.append(exchange.upper())
        if search:
            conditions.append("(c.symbol LIKE ? OR c.name LIKE ?)")
            params.extend((f"%{search}%", f"%{search}%"))
        if sector:
            conditions.append("c.sector = ?")
            params.append(sector)
        params.extend((min(max(limit, 1), 1000), max(offset, 0)))
        query = f"""
            SELECT c.exchange, c.symbol, c.name, c.currency, c.country,
                   c.security_type, c.sector, c.industry, c.source,
                   c.last_seen_at,
                   p.trading_date AS latest_date, p.close AS latest_close,
                   p.volume AS latest_volume, prev.close AS previous_close,
                   CASE WHEN prev.close > 0
                        THEN ((p.close - prev.close) / prev.close) * 100
                        ELSE NULL END AS change_pct
            FROM companies c
            LEFT JOIN prices p ON p.exchange = c.exchange
                AND p.symbol = c.symbol
                AND p.trading_date = (
                    SELECT MAX(p2.trading_date) FROM prices p2
                    WHERE p2.exchange = c.exchange AND p2.symbol = c.symbol
                )
            LEFT JOIN prices prev ON prev.exchange = p.exchange
                AND prev.symbol = p.symbol
                AND prev.trading_date = (
                    SELECT MAX(p3.trading_date) FROM prices p3
                    WHERE p3.exchange = p.exchange AND p3.symbol = p.symbol
                      AND p3.trading_date < p.trading_date
                )
            WHERE {" AND ".join(conditions)}
            ORDER BY c.name COLLATE NOCASE
            LIMIT ? OFFSET ?
        """
        with self.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def get_company(self, exchange: str, symbol: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT c.exchange, c.symbol, c.name, c.currency, c.country,
                       c.security_type, c.sector, c.industry, c.source,
                       c.last_seen_at,
                       p.trading_date AS latest_date, p.close AS latest_close,
                       p.volume AS latest_volume, prev.close AS previous_close,
                       CASE WHEN prev.close > 0
                            THEN ((p.close - prev.close) / prev.close) * 100
                            ELSE NULL END AS change_pct
                FROM companies c
                LEFT JOIN prices p ON p.exchange = c.exchange
                    AND p.symbol = c.symbol
                    AND p.trading_date = (
                        SELECT MAX(p2.trading_date) FROM prices p2
                        WHERE p2.exchange = c.exchange AND p2.symbol = c.symbol
                    )
                LEFT JOIN prices prev ON prev.exchange = p.exchange
                    AND prev.symbol = p.symbol
                    AND prev.trading_date = (
                        SELECT MAX(p3.trading_date) FROM prices p3
                        WHERE p3.exchange = p.exchange AND p3.symbol = p.symbol
                          AND p3.trading_date < p.trading_date
                    )
                WHERE c.exchange = ? AND c.symbol = ? AND c.active = 1
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchone()
        return dict(row) if row else None

    def count_companies(
        self, exchange: str, search: str = "", sector: str = ""
    ) -> int:
        conditions = ["active = 1", "exchange = ?"]
        params: list[Any] = [exchange.upper()]
        if search:
            conditions.append("(symbol LIKE ? OR name LIKE ?)")
            params.extend((f"%{search}%", f"%{search}%"))
        if sector:
            conditions.append("sector = ?")
            params.append(sector)
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM companies WHERE {' AND '.join(conditions)}",
                params,
            ).fetchone()
        return int(row["count"])

    def get_market_snapshot(self, exchange: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                WITH ranked_prices AS (
                    SELECT exchange, symbol, trading_date, close, volume, source,
                        ROW_NUMBER() OVER (
                            PARTITION BY exchange, symbol
                            ORDER BY trading_date DESC
                        ) AS row_number
                    FROM prices WHERE exchange = ?
                )
                SELECT c.exchange, c.symbol, c.name, c.currency, c.sector,
                       c.industry, latest.trading_date AS latest_date,
                       latest.close AS latest_close, latest.volume AS latest_volume, latest.source AS price_source,
                       previous.close AS previous_close,
                       CASE WHEN previous.close > 0
                            THEN ((latest.close - previous.close)
                                / previous.close) * 100
                            ELSE NULL END AS change_pct
                FROM companies c
                LEFT JOIN ranked_prices latest
                    ON latest.exchange = c.exchange AND latest.symbol = c.symbol
                    AND latest.row_number = 1
                LEFT JOIN ranked_prices previous
                    ON previous.exchange = c.exchange AND previous.symbol = c.symbol
                    AND previous.row_number = 2
                WHERE c.exchange = ? AND c.active = 1
                ORDER BY c.symbol
                """,
                (exchange.upper(), exchange.upper()),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_analysis_universe_inputs(
        self, exchange: str, price_limit: int = 260
    ) -> list[dict[str, Any]]:
        exchange = exchange.upper()
        limit = min(max(price_limit, 1), 5000)
        companies = self.get_market_snapshot(exchange)
        if not companies:
            return []
        with self.connect() as connection:
            price_rows = connection.execute(
                """
                WITH ranked AS (
                    SELECT p.exchange, p.symbol, p.trading_date, p.open, p.high,
                           p.low, p.close, p.adjusted_close, p.volume, p.source,
                           p.fetched_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY p.exchange, p.symbol
                               ORDER BY p.trading_date DESC
                           ) AS row_number
                    FROM prices p
                    JOIN companies c
                      ON c.exchange = p.exchange AND c.symbol = p.symbol
                    WHERE p.exchange = ? AND c.active = 1
                )
                SELECT * FROM ranked
                WHERE row_number <= ?
                ORDER BY symbol, trading_date
                """,
                (exchange, limit),
            ).fetchall()
            fundamentals_rows = connection.execute(
                """
                WITH ranked AS (
                    SELECT f.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY f.exchange, f.symbol
                               ORDER BY f.as_of_date DESC
                           ) AS row_number
                    FROM fundamentals f
                    JOIN companies c
                      ON c.exchange = f.exchange AND c.symbol = f.symbol
                    WHERE f.exchange = ? AND c.active = 1
                )
                SELECT * FROM ranked WHERE row_number = 1
                """,
                (exchange,),
            ).fetchall()
            statement_rows = connection.execute(
                """
                SELECT s.*
                FROM financial_statements s
                JOIN companies c
                  ON c.exchange = s.exchange AND c.symbol = s.symbol
                WHERE s.exchange = ? AND c.active = 1
                ORDER BY s.symbol, s.period_end DESC, s.statement_type
                """,
                (exchange,),
            ).fetchall()

        inputs: dict[str, dict[str, Any]] = {
            company["symbol"]: {
                "company": company,
                "prices": [],
                "fundamentals": [],
                "statements": [],
            }
            for company in companies
        }
        for row in price_rows:
            item = dict(row)
            item.pop("row_number", None)
            inputs[row["symbol"]]["prices"].append(item)
        for row in fundamentals_rows:
            item = dict(row)
            item.pop("row_number", None)
            item["data"] = json.loads(item.pop("data_json"))
            inputs[row["symbol"]]["fundamentals"].append(item)
        for row in statement_rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            inputs[row["symbol"]]["statements"].append(item)
        return list(inputs.values())

    def get_sector_fundamental_inputs(
        self, exchange: str, sector: str
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            company_rows = connection.execute(
                """
                SELECT exchange, symbol, name, sector, industry
                FROM companies
                WHERE exchange = ? AND sector = ? AND active = 1
                ORDER BY name COLLATE NOCASE
                """,
                (exchange.upper(), sector),
            ).fetchall()
            fundamental_rows = connection.execute(
                """
                WITH ranked AS (
                    SELECT f.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY f.exchange, f.symbol
                               ORDER BY f.as_of_date DESC
                           ) AS row_number
                    FROM fundamentals f
                    JOIN companies c
                      ON c.exchange = f.exchange AND c.symbol = f.symbol
                    WHERE f.exchange = ? AND c.sector = ? AND c.active = 1
                )
                SELECT * FROM ranked WHERE row_number = 1
                """,
                (exchange.upper(), sector),
            ).fetchall()
            statement_rows = connection.execute(
                """
                SELECT s.*
                FROM financial_statements s
                JOIN companies c
                  ON c.exchange = s.exchange AND c.symbol = s.symbol
                WHERE s.exchange = ? AND c.sector = ? AND c.active = 1
                ORDER BY s.symbol, s.period_end DESC
                """,
                (exchange.upper(), sector),
            ).fetchall()

        inputs: dict[str, dict[str, Any]] = {
            row["symbol"]: {
                "company": dict(row),
                "fundamentals": [],
                "statements": [],
            }
            for row in company_rows
        }
        for row in fundamental_rows:
            item = dict(row)
            item.pop("row_number", None)
            item["data"] = json.loads(item.pop("data_json"))
            inputs[row["symbol"]]["fundamentals"].append(item)
        for row in statement_rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            inputs[row["symbol"]]["statements"].append(item)
        return list(inputs.values())

    def get_prices(
        self, exchange: str, symbol: str, limit: int = 500
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT trading_date, open, high, low, close, adjusted_close, volume,
                       source, fetched_at
                FROM prices WHERE exchange = ? AND symbol = ?
                ORDER BY trading_date DESC LIMIT ?
                """,
                (exchange.upper(), symbol.upper(), min(max(limit, 1), 5000)),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def get_fundamentals(self, exchange: str, symbol: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM fundamentals WHERE exchange = ? AND symbol = ?
                ORDER BY as_of_date DESC
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            results.append(item)
        return results

    def get_statements(
        self, exchange: str, symbol: str, limit: int = 200, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM financial_statements
                WHERE exchange = ? AND symbol = ?
                ORDER BY period_end DESC, statement_type, period_type
                LIMIT ? OFFSET ?
                """,
                (exchange.upper(), symbol.upper(), min(max(limit, 1), 1000), max(offset, 0)),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json"))
            results.append(item)
        return results

    def count_statements(self, exchange: str, symbol: str) -> int:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS count FROM financial_statements
                WHERE exchange = ? AND symbol = ?
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchone()
        return int(row["count"])

    def get_announcements(
        self, exchange: str | None = None, symbol: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if exchange:
            conditions.append("exchange = ?")
            params.append(exchange.upper())
        if symbol:
            conditions.append("symbol = ?")
            params.append(symbol.upper())
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(min(max(limit, 1), 500))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM announcements {where}
                ORDER BY published_at DESC LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_sync_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT ?
                """,
                (min(max(limit, 1), 100),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_overview_counts(self, exchange: str) -> dict[str, Any]:
        with self.connect() as connection:
            counts = connection.execute(
                """
                SELECT
                    COUNT(*) AS company_count,
                    SUM(CASE WHEN EXISTS (
                        SELECT 1 FROM prices p WHERE p.exchange = c.exchange
                          AND p.symbol = c.symbol
                    ) THEN 1 ELSE 0 END) AS companies_with_prices,
                    SUM(CASE WHEN sector IS NOT NULL AND sector != ''
                        THEN 1 ELSE 0 END) AS companies_with_sector
                FROM companies c WHERE exchange = ? AND active = 1
                """,
                (exchange.upper(),),
            ).fetchone()
            latest = connection.execute(
                """
                SELECT MAX(trading_date) AS latest_price_date
                FROM prices WHERE exchange = ?
                """,
                (exchange.upper(),),
            ).fetchone()
            last_sync = connection.execute(
                """
                SELECT * FROM sync_runs WHERE exchange = ?
                ORDER BY run_id DESC LIMIT 1
                """,
                (exchange.upper(),),
            ).fetchone()
        return {
            "exchange": exchange.upper(),
            "company_count": counts["company_count"] or 0,
            "companies_with_prices": counts["companies_with_prices"] or 0,
            "companies_with_sector": counts["companies_with_sector"] or 0,
            "latest_price_date": latest["latest_price_date"],
            "last_sync": dict(last_sync) if last_sync else None,
        }

    def get_sectors(self, exchange: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT sector, COUNT(*) AS company_count
                FROM companies
                WHERE exchange = ? AND active = 1 AND sector IS NOT NULL
                    AND sector != ''
                GROUP BY sector ORDER BY company_count DESC, sector
                """,
                (exchange.upper(),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_sync_candidates(
        self, exchange: str, limit: int, max_age_days: int = 7
    ) -> list[str]:
        cutoff = date.today().toordinal() - max_age_days
        cutoff_date = date.fromordinal(cutoff).isoformat()
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.symbol, MAX(COALESCE(p.trading_date, '0001-01-01')) AS
                    latest_price
                FROM companies c
                LEFT JOIN prices p ON p.exchange = c.exchange AND p.symbol = c.symbol
                WHERE c.exchange = ? AND c.active = 1
                GROUP BY c.exchange, c.symbol
                HAVING latest_price < ?
                ORDER BY latest_price, c.symbol
                LIMIT ?
                """,
                (exchange.upper(), cutoff_date, min(max(limit, 1), 1000)),
            ).fetchall()
        return [row["symbol"] for row in rows]

    def get_due_symbols(
        self, exchange: str, limit: int, intervals_days: dict[str, int]
    ) -> list[str]:
        now = datetime.now(timezone.utc)
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.symbol, r.dataset, r.checked_at
                FROM companies c
                LEFT JOIN refresh_state r
                    ON r.exchange = c.exchange AND r.symbol = c.symbol
                WHERE c.exchange = ? AND c.active = 1
                ORDER BY c.name COLLATE NOCASE
                """,
                (exchange.upper(),),
            ).fetchall()
        due: dict[str, list[datetime]] = {}
        for row in rows:
            symbol = row["symbol"]
            checked_at = row["checked_at"]
            dataset = row["dataset"]
            if dataset not in intervals_days:
                continue
            try:
                checked = datetime.fromisoformat(checked_at)
            except (TypeError, ValueError):
                checked = None
            if checked is None or now - checked >= timedelta(
                days=intervals_days[dataset]
            ):
                due.setdefault(symbol, []).append(checked or datetime.min.replace(
                    tzinfo=timezone.utc
                ))
        for symbol in (row["symbol"] for row in rows if row["dataset"] is None):
            due.setdefault(symbol, [datetime.min.replace(tzinfo=timezone.utc)])
        ordered = sorted(
            due,
            key=lambda symbol: (min(due[symbol]), symbol),
        )
        return ordered[: min(max(limit, 1), 1000)]

    def get_due_datasets(
        self, exchange: str, symbol: str, intervals_days: dict[str, int]
    ) -> list[str]:
        now = datetime.now(timezone.utc)
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT dataset, checked_at FROM refresh_state
                WHERE exchange = ? AND symbol = ?
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchall()
        checked = {row["dataset"]: row["checked_at"] for row in rows}
        due = []
        for dataset, days in intervals_days.items():
            try:
                last_checked = datetime.fromisoformat(checked[dataset])
            except (KeyError, TypeError, ValueError):
                due.append(dataset)
                continue
            if now - last_checked >= timedelta(days=days):
                due.append(dataset)
        return due

    def mark_dataset_checked(
        self, exchange: str, symbol: str, dataset: str,
        status: str = "completed", error: str | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO refresh_state (
                    exchange, symbol, dataset, checked_at, status, error
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(exchange, symbol, dataset) DO UPDATE SET
                    checked_at = excluded.checked_at,
                    status = excluded.status,
                    error = excluded.error
                """,
                (exchange.upper(), symbol.upper(), dataset, utc_now(), status, error),
            )

    def global_dataset_due(
        self, source: str, dataset: str, interval_days: int
    ) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT checked_at FROM global_refresh_state
                WHERE source = ? AND dataset = ?
                """,
                (source, dataset),
            ).fetchone()
        if row is None:
            return True
        try:
            checked_date = date.fromisoformat(str(row["checked_at"])[:10])
        except ValueError:
            return True
        return (date.today() - checked_date).days >= interval_days

    def mark_global_dataset_checked(
        self, source: str, dataset: str, status: str = "completed",
        error: str | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO global_refresh_state (
                    source, dataset, checked_at, status, error
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source, dataset) DO UPDATE SET
                    checked_at = excluded.checked_at,
                    status = excluded.status,
                    error = excluded.error
                """,
                (source, dataset, utc_now(), status, error),
            )

    def get_global_dataset_status(
        self, source: str, dataset: str
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT source, dataset, checked_at, status, error
                FROM global_refresh_state
                WHERE source = ? AND dataset = ?
                """,
                (source, dataset),
            ).fetchone()
        return dict(row) if row is not None else None

    def latest_price_date(self, exchange: str, symbol: str) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT MAX(trading_date) AS trading_date FROM prices
                WHERE exchange = ? AND symbol = ?
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchone()
        return row["trading_date"]

    def latest_fundamentals_date(self, exchange: str, symbol: str) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT MAX(as_of_date) AS as_of_date FROM fundamentals
                WHERE exchange = ? AND symbol = ?
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchone()
        return row["as_of_date"]

    def latest_announcement_date(self, exchange: str, symbol: str) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT MAX(published_at) AS published_at FROM announcements
                WHERE exchange = ? AND symbol = ?
                """,
                (exchange.upper(), symbol.upper()),
            ).fetchone()
        return row["published_at"]

    def reserve_provider_call(
        self, source: str, api_call_cost: int, daily_budget: int
    ) -> bool:
        if api_call_cost < 1 or api_call_cost > daily_budget:
            return False
        today = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO provider_usage (
                    usage_date, source, api_call_credits, daily_budget
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(usage_date, source) DO UPDATE SET
                    api_call_credits =
                        provider_usage.api_call_credits + excluded.api_call_credits,
                    daily_budget = excluded.daily_budget
                WHERE provider_usage.api_call_credits + excluded.api_call_credits
                    <= excluded.daily_budget
                """,
                (today, source, api_call_cost, daily_budget),
            )
        return cursor.rowcount == 1

    def get_provider_usage(self, source: str) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT usage_date, source, api_call_credits, daily_budget
                FROM provider_usage WHERE usage_date = ? AND source = ?
                """,
                (today, source),
            ).fetchone()
        if row:
            return dict(row)
        return {
            "usage_date": today,
            "source": source,
            "api_call_credits": 0,
            "daily_budget": None,
        }
