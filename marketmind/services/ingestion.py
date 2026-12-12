from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import date, timedelta
from typing import Any

from marketmind.config import Settings
from marketmind.db import DATA_SOURCE, Database
from marketmind.providers.base import (
    ProviderBudgetExceeded,
    ProviderError,
    ProviderHTTPError,
)
from marketmind.providers.eodhd import EODHDProvider, default_news_start
from marketmind.services.ipos import IPOSyncService


LOGGER = logging.getLogger(__name__)
REFRESH_INTERVALS_DAYS = {
    "prices": 1,
    "fundamentals": 7,
    "announcements": 1,
    "earnings": 30,
}


class SyncService:
    def __init__(
        self,
        database: Database,
        provider: EODHDProvider | None,
        settings: Settings,
    ):
        self.database = database
        self.provider = provider
        self.settings = settings
        self._lock = threading.Lock()

    def _provider(self) -> EODHDProvider:
        if self.provider is None:
            raise ProviderError(
                "EODHD is not configured. Set EODHD_API_TOKEN in the project .env file."
            )
        return self.provider

    def run_exchange(
        self,
        exchange: str,
        scope: str = "all",
        max_symbols: int | None = None,
    ) -> dict[str, Any]:
        if scope not in {"universe", "all"}:
            raise ValueError("scope must be 'universe' or 'all'.")
        with self._lock:
            return self._run_exchange(exchange, scope, max_symbols)

    def _run_exchange(
        self, exchange: str, scope: str, max_symbols: int | None
    ) -> dict[str, Any]:
        provider = self._provider()
        exchange = exchange.upper()
        run_id = self.database.start_sync(exchange, scope)
        companies_seen = 0
        rows_saved = 0
        rows_rejected = 0
        errors: list[str] = []

        try:
            companies = provider.list_companies(exchange)
            companies_seen = len(companies)
            rows_saved += self.database.upsert_companies(exchange, companies)
        except ProviderError as exc:
            message = str(exc)
            self.database.finish_sync(run_id, "failed", error=message[:2000])
            LOGGER.error("Universe refresh failed for %s: %s", exchange, message)
            return {
                "run_id": run_id,
                "exchange": exchange,
                "scope": scope,
                "status": "failed",
                "companies_seen": 0,
                "rows_saved": 0,
                "rows_rejected": 0,
                "errors": [message],
            }

        if scope == "universe":
            self.database.finish_sync(
                run_id, "completed", companies_seen, rows_saved, rows_rejected
            )
            return {
                "run_id": run_id,
                "exchange": exchange,
                "scope": scope,
                "status": "completed",
                "companies_seen": companies_seen,
                "rows_saved": rows_saved,
                "rows_rejected": rows_rejected,
                "errors": [],
            }

        stop_cycle = False
        benchmark = dict(self.settings.benchmark_symbols).get(exchange)
        if benchmark and self.database.global_dataset_due(
            DATA_SOURCE, f"benchmark:{exchange}", interval_days=1
        ):
            symbol, benchmark_exchange = benchmark.rsplit(".", 1)
            latest = self.database.latest_benchmark_date(exchange, benchmark)
            start_date = (
                (date.fromisoformat(latest) - timedelta(days=7)).isoformat()
                if latest
                else (date.today() - timedelta(days=365 * 5)).isoformat()
            )
            try:
                benchmark_rows = provider.get_history(
                    symbol, benchmark_exchange, start_date
                )
                saved, rejected = self.database.upsert_benchmark_prices(
                    exchange, benchmark, benchmark_rows
                )
                rows_saved += saved
                rows_rejected += rejected
                self.database.mark_global_dataset_checked(
                    DATA_SOURCE, f"benchmark:{exchange}"
                )
            except ProviderBudgetExceeded as exc:
                stop_cycle = True
                errors.append(f"{benchmark} benchmark: {exc}")
                self.database.mark_global_dataset_checked(
                    DATA_SOURCE, f"benchmark:{exchange}", "failed", str(exc)[:500]
                )
            except ProviderHTTPError as exc:
                message = f"{benchmark} benchmark: {exc}"
                errors.append(message)
                self.database.mark_global_dataset_checked(
                    DATA_SOURCE, f"benchmark:{exchange}", "failed", str(exc)[:500]
                )
                stop_cycle = exc.status_code in {401, 403, 429}
            except (ProviderError, sqlite3.Error, OSError, ValueError) as exc:
                errors.append(f"{benchmark} benchmark: {exc}")
                self.database.mark_global_dataset_checked(
                    DATA_SOURCE, f"benchmark:{exchange}", "failed", str(exc)[:500]
                )

        limit = max_symbols or self.settings.max_symbols_per_cycle
        candidates = (
            []
            if stop_cycle
            else self.database.get_due_symbols(
                exchange, limit, REFRESH_INTERVALS_DAYS
            )
        )
        completed_symbols = 0
        for symbol in candidates:
            due_datasets = self.database.get_due_datasets(
                exchange, symbol, REFRESH_INTERVALS_DAYS
            )
            symbol_completed = True
            for dataset in due_datasets:
                try:
                    if dataset == "prices":
                        latest = self.database.latest_price_date(exchange, symbol)
                        if latest:
                            start_date = (
                                date.fromisoformat(latest) - timedelta(days=7)
                            ).isoformat()
                        else:
                            start_date = (date.today() - timedelta(days=365 * 5)).isoformat()
                        price_rows = provider.get_history(symbol, exchange, start_date)
                        saved, rejected = self.database.upsert_prices(
                            exchange, symbol, price_rows
                        )
                        rows_saved += saved
                        rows_rejected += rejected
                    elif dataset == "fundamentals":
                        snapshot, statements = provider.get_fundamentals(
                            symbol, exchange
                        )
                        self.database.upsert_fundamentals(exchange, symbol, snapshot)
                        rows_saved += 1
                        rows_saved += self.database.upsert_statements(
                            exchange, symbol, statements
                        )
                    elif dataset == "announcements":
                        news_rows = provider.get_news(
                            symbol, exchange, default_news_start()
                        )
                        rows_saved += self.database.upsert_announcements(
                            exchange, symbol, news_rows
                        )
                    elif dataset == "earnings":
                        today = date.today()
                        earnings_rows = provider.get_earnings(
                            symbol,
                            exchange,
                            (today - timedelta(days=365 * 5)).isoformat(),
                            (today + timedelta(days=180)).isoformat(),
                        )
                        rows_saved += self.database.upsert_earnings_events(
                            exchange, symbol, earnings_rows
                        )
                    self.database.mark_dataset_checked(exchange, symbol, dataset)
                except ProviderBudgetExceeded as exc:
                    errors.append(str(exc))
                    symbol_completed = False
                    stop_cycle = True
                    break
                except ProviderHTTPError as exc:
                    message = f"{symbol} {dataset}: {exc}"
                    errors.append(message)
                    self.database.mark_dataset_checked(
                        exchange, symbol, dataset, "failed", message[:500]
                    )
                    symbol_completed = False
                    if exc.status_code in {401, 403, 429}:
                        stop_cycle = True
                        break
                except ProviderError as exc:
                    message = f"{symbol} {dataset}: {exc}"
                    errors.append(message)
                    self.database.mark_dataset_checked(
                        exchange, symbol, dataset, "failed", message[:500]
                    )
                    symbol_completed = False
            if symbol_completed:
                completed_symbols += 1
            if stop_cycle:
                break

        status = "completed" if not errors else (
            "partial" if rows_saved or completed_symbols else "failed"
        )
        error_text = "\n".join(errors)[:2000] if errors else None
        self.database.finish_sync(
            run_id,
            status,
            companies_seen,
            rows_saved,
            rows_rejected,
            error_text,
        )
        if errors:
            LOGGER.warning(
                "Sync run %s for %s finished %s with %s issue(s)",
                run_id,
                exchange,
                status,
                len(errors),
            )
        return {
            "run_id": run_id,
            "exchange": exchange,
            "scope": scope,
            "status": status,
            "companies_seen": companies_seen,
            "companies_enriched": completed_symbols,
            "rows_saved": rows_saved,
            "rows_rejected": rows_rejected,
            "errors": errors,
        }

    def run_cycle(self) -> list[dict[str, Any]]:
        return [
            self.run_exchange(exchange, "all")
            for exchange in self.settings.exchanges
        ]


class AutomaticUpdater:
    def __init__(
        self,
        service: SyncService,
        settings: Settings,
        ipo_service: IPOSyncService | None = None,
    ):
        self.service = service
        self.settings = settings
        self.ipo_service = ipo_service
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.settings.auto_update or self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run,
            name="marketmind-auto-updater",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        if self._stop.wait(5):
            return
        while not self._stop.is_set():
            try:
                if self.service.provider is not None:
                    self.service.run_cycle()
                if (
                    self.ipo_service is not None
                    and self.ipo_service.provider is not None
                ):
                    self.ipo_service.sync()
            except (ProviderError, OSError, sqlite3.Error) as exc:
                LOGGER.exception("Automatic market data update failed: %s", exc)
            interval = self.settings.update_interval_hours * 60 * 60
            if self._stop.wait(interval):
                return


def build_provider(database: Database, settings: Settings) -> EODHDProvider | None:
    if not settings.eodhd_api_token:
        return None

    def reserve_call(api_call_cost: int) -> bool:
        return database.reserve_provider_call(
            DATA_SOURCE, api_call_cost, settings.daily_api_credit_budget
        )

    return EODHDProvider(settings.eodhd_api_token, before_request=reserve_call)
