from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from marketmind.db import DATA_SOURCE, utc_now
from marketmind.providers.base import (
    ProviderBudgetExceeded,
    ProviderError,
    ProviderHTTPError,
)


class EODHDProvider:
    """EODHD REST adapter. Coverage and endpoints depend on account entitlements."""

    name = DATA_SOURCE
    base_url = "https://eodhd.com/api"

    def __init__(
        self,
        api_token: str,
        before_request: Callable[[int], bool] | None = None,
        timeout_seconds: float = 20,
    ):
        if not api_token.strip():
            raise ValueError("An EODHD API token is required.")
        self._api_token = api_token.strip()
        self._before_request = before_request
        self._timeout_seconds = timeout_seconds

    def _request_json(
        self, endpoint: str, params: dict[str, Any], api_call_cost: int = 1
    ) -> Any:
        query = urlencode(
            {"api_token": self._api_token, "fmt": "json", **params},
            doseq=True,
        )
        url = f"{self.base_url}/{endpoint.lstrip('/')}?{query}"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "MarketMindAI/0.1",
            },
        )
        for attempt in range(2):
            if (
                self._before_request is not None
                and not self._before_request(api_call_cost)
            ):
                raise ProviderBudgetExceeded(
                    "The configured EODHD daily API call-credit budget has been reached."
                )
            try:
                with urlopen(request, timeout=self._timeout_seconds) as response:
                    body = response.read()
            except HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
                if 500 <= exc.code <= 599 and attempt == 0:
                    time.sleep(0.25)
                    continue
                raise ProviderHTTPError(
                    exc.code, f"EODHD returned HTTP {exc.code}: {detail or exc.reason}"
                ) from exc
            except URLError as exc:
                raise ProviderError(
                    f"Could not reach EODHD: {exc.reason}"
                ) from exc
            try:
                payload = json.loads(body)
            except json.JSONDecodeError as exc:
                raise ProviderError("EODHD returned a non-JSON response.") from exc

            if isinstance(payload, dict) and any(
                key in payload for key in ("error", "Error", "message")
            ):
                message = payload.get("error") or payload.get("Error") or payload.get("message")
                if message:
                    raise ProviderError(f"EODHD response error: {str(message)[:400]}")
            return payload
        raise ProviderError("EODHD request failed after a transient server error.")

    @staticmethod
    def _list(payload: Any, description: str) -> list[dict[str, Any]]:
        if not isinstance(payload, list):
            raise ProviderError(f"EODHD {description} response was not a list.")
        return [row for row in payload if isinstance(row, dict)]

    @staticmethod
    def _number(*values: Any) -> float | None:
        for value in values:
            if value is None or value == "" or isinstance(value, bool):
                continue
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
        return None

    def list_companies(self, exchange: str) -> list[dict[str, Any]]:
        code = quote(exchange.upper(), safe="")
        payload = self._request_json(f"exchange-symbol-list/{code}", {})
        companies = []
        for row in self._list(payload, "exchange symbols"):
            symbol = row.get("Code") or row.get("code")
            name = row.get("Name") or row.get("name")
            if not symbol or not name:
                continue
            companies.append(
                {
                    "symbol": str(symbol).strip().upper(),
                    "name": str(name).strip(),
                    "currency": row.get("Currency") or row.get("currency"),
                    "country": row.get("Country") or row.get("country"),
                    "security_type": row.get("Type") or row.get("type"),
                    "sector": row.get("Sector") or row.get("sector"),
                    "industry": row.get("Industry") or row.get("industry"),
                }
            )
        if not companies:
            raise ProviderError(
                f"EODHD returned no usable company listings for {exchange.upper()}."
            )
        return companies

    def get_history(
        self, symbol: str, exchange: str, start_date: str
    ) -> list[dict[str, Any]]:
        ticker = quote(f"{symbol.upper()}.{exchange.upper()}", safe=".")
        payload = self._request_json(
            f"eod/{ticker}",
            {
                "period": "d",
                "from": start_date,
                "to": date.today().isoformat(),
            },
        )
        fetched_at = utc_now()
        rows = []
        for row in self._list(payload, "end-of-day"):
            rows.append(
                {
                    "date": row.get("date"),
                    "open": row.get("open"),
                    "high": row.get("high"),
                    "low": row.get("low"),
                    "close": row.get("close"),
                    "adjusted_close": row.get("adjusted_close"),
                    "volume": row.get("volume"),
                    "fetched_at": fetched_at,
                }
            )
        return rows

    def get_fundamentals(
        self, symbol: str, exchange: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        ticker = quote(f"{symbol.upper()}.{exchange.upper()}", safe=".")
        payload = self._request_json(
            f"fundamentals/{ticker}", {}, api_call_cost=10
        )
        if not isinstance(payload, dict):
            raise ProviderError("EODHD fundamentals response was not an object.")

        general = payload.get("General") or {}
        highlights = payload.get("Highlights") or {}
        valuation = payload.get("Valuation") or {}
        if not all(isinstance(item, dict) for item in (general, highlights, valuation)):
            raise ProviderError("EODHD fundamentals sections had an unexpected shape.")

        fetched_at = utc_now()
        snapshot = {
            "as_of_date": date.today().isoformat(),
            "sector": general.get("Sector"),
            "industry": general.get("Industry"),
            "market_cap": self._number(highlights.get("MarketCapitalization")),
            "pe_ratio": self._number(
                valuation.get("TrailingPE"), highlights.get("PERatio")
            ),
            "pb_ratio": self._number(valuation.get("PriceBookMRQ")),
            "eps": self._number(
                highlights.get("EarningsShare"), highlights.get("DilutedEpsTTM")
            ),
            "revenue": self._number(highlights.get("RevenueTTM")),
            "net_income": self._number(
                highlights.get("NetIncomeTTM"), highlights.get("NetIncome")
            ),
            "data": {
                key: payload.get(key)
                for key in (
                    "General",
                    "Highlights",
                    "Valuation",
                    "SharesStats",
                    "Technicals",
                    "SplitsDividends",
                )
                if payload.get(key) is not None
            },
            "fetched_at": fetched_at,
        }

        statements = []
        financials = payload.get("Financials")
        if isinstance(financials, dict):
            statement_names = {
                "Income_Statement": "income",
                "Balance_Sheet": "balance_sheet",
                "Cash_Flow": "cash_flow",
            }
            for provider_name, statement_type in statement_names.items():
                statement = financials.get(provider_name)
                if not isinstance(statement, dict):
                    continue
                for provider_period, period_type in (
                    ("yearly", "annual"),
                    ("quarterly", "quarterly"),
                ):
                    periods = statement.get(provider_period)
                    if not isinstance(periods, dict):
                        continue
                    for period_key, values in periods.items():
                        if not isinstance(values, dict):
                            continue
                        period_end = values.get("date") or period_key
                        statements.append(
                            {
                                "statement_type": statement_type,
                                "period_type": period_type,
                                "period_end": str(period_end)[:10],
                                "currency": general.get("CurrencyCode"),
                                "data": values,
                                "fetched_at": fetched_at,
                            }
                        )
        return snapshot, statements

    def get_news(
        self, symbol: str, exchange: str, start_date: str
    ) -> list[dict[str, Any]]:
        ticker = quote(f"{symbol.upper()}.{exchange.upper()}", safe=".")
        payload = self._request_json(
            "news",
            {
                "s": ticker,
                "from": start_date,
                "limit": 50,
            },
            api_call_cost=5,
        )
        fetched_at = utc_now()
        rows = []
        for row in self._list(payload, "news"):
            title = str(row.get("title") or "").strip()
            url = str(row.get("link") or row.get("url") or "").strip()
            published = row.get("date") or row.get("published_at")
            if not title or not published:
                continue
            provider_id = row.get("id")
            identity = str(provider_id or f"{ticker}|{published}|{title}|{url}")
            rows.append(
                {
                    "id": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
                    "published_at": str(published),
                    "title": title,
                    "summary": row.get("content") or row.get("summary"),
                    "url": url or None,
                    "publisher": row.get("source"),
                    "fetched_at": fetched_at,
                }
            )
        return rows

    def get_earnings(
        self, symbol: str, exchange: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        ticker = quote(f"{symbol.upper()}.{exchange.upper()}", safe=".")
        payload = self._request_json(
            "calendar/earnings",
            {
                "symbols": ticker,
                "from": start_date,
                "to": end_date,
            },
        )
        if isinstance(payload, dict):
            payload = payload.get("earnings")
        rows = self._list(payload, "earnings calendar")
        fetched_at = utc_now()
        return [
            {
                "report_date": row.get("report_date"),
                "date": row.get("date"),
                "before_after_market": row.get("before_after_market"),
                "currency": row.get("currency"),
                "actual": row.get("actual"),
                "estimate": row.get("estimate"),
                "difference": row.get("difference"),
                "percent": row.get("percent"),
                "source": self.name,
                "fetched_at": fetched_at,
            }
            for row in rows
        ]


def default_news_start(days: int = 30) -> str:
    return (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
