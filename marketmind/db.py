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
        self, exchange: str, rows: list[dict[str, Any]], source: str = DATA_SOURCE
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
        self, exchange: str, symbol: str, rows: list[dict[str, Any]],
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
                    symbol.upper(),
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
                        adjusted_close = excluded.adjusted_close,
                        volume = excluded.volume,
                        source = excluded.source,
                        fetched_at = excluded.fetched_at
                    """,
                    normalized,
                )
        return len(normalized), rejected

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
                    SELECT exchange, symbol, trading_date, close, volume,
                        ROW_NUMBER() OVER (
                            PARTITION BY exchange, symbol
                            ORDER BY trading_date DESC
                        ) AS row_number
                    FROM prices WHERE exchange = ?
                )
                SELECT c.exchange, c.symbol, c.name, c.currency, c.sector,
                       c.industry, latest.trading_date AS latest_date,
                       latest.close AS latest_close, latest.volume AS latest_volume,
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
