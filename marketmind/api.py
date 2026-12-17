from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from marketmind.config import Settings
from marketmind.db import DATA_SOURCE, Database
from marketmind.providers.base import ProviderError, ProviderHTTPError
from marketmind.analytics.risk import ipo_review, stock_review
from marketmind.analytics.forecast import predict
from marketmind.analytics.ipo import analyze_ipo
from marketmind.providers.ipoguru import IPOGuruProvider
from marketmind.services.ingestion import (
    AutomaticUpdater,
    SyncService,
    build_provider,
)
from marketmind.services.analysis import AnalysisService
from marketmind.services.ipos import IPO_SOURCE, IPOSyncService
from marketmind.services.exchange_reports import start_public_updates
from marketmind.services.monitoring import MarketMonitor


LOGGER = logging.getLogger(__name__)


class APIError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class SyncTaskManager:
    def __init__(self, service: SyncService):
        self.service = service
        self._lock = threading.Lock()
        self._state: dict[str, Any] | None = None

    def start(self, exchange: str, scope: str) -> dict[str, Any]:
        with self._lock:
            if self._state and self._state["status"] in {"queued", "running"}:
                raise APIError(409, "A sync task is already running.")
            if self.service.provider is None:
                raise APIError(
                    503,
                    "EODHD is not configured. Set EODHD_API_TOKEN in the project .env file.",
                )
            job_id = str(uuid.uuid4())
            self._state = {
                "job_id": job_id,
                "status": "queued",
                "exchange": exchange,
                "scope": scope,
            }
            threading.Thread(
                target=self._run,
                args=(job_id, exchange, scope),
                name=f"marketmind-sync-{job_id[:8]}",
                daemon=True,
            ).start()
            return dict(self._state)

    def _run(self, job_id: str, exchange: str, scope: str) -> None:
        with self._lock:
            if self._state and self._state["job_id"] == job_id:
                self._state["status"] = "running"
        try:
            result = self.service.run_exchange(exchange, scope)
        except (ProviderError, sqlite3.Error, OSError) as exc:
            LOGGER.exception("Manual sync task %s failed: %s", job_id, exc)
            result = {"status": "failed", "errors": [str(exc)]}
        with self._lock:
            if self._state and self._state["job_id"] == job_id:
                self._state = {"job_id": job_id, **result}

    def get_state(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._state) if self._state else None


class MarketMindApplication:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.public_status = {}
        self.database = Database(settings.database_path)
        self.database.initialize()
        self.provider = build_provider(self.database, settings)
        self.ipo_provider = (
            IPOGuruProvider(
                settings.ipoguru_api_key,
                before_request=lambda cost: self.database.reserve_provider_call(
                    IPO_SOURCE, cost, settings.ipoguru_daily_request_budget
                ),
            )
            if settings.ipoguru_api_key
            else None
        )
        self.sync_service = SyncService(self.database, self.provider, settings)
        self.monitor = MarketMonitor(self.database)
        self.analysis = AnalysisService(self.database)
        self.ipo_sync_service = IPOSyncService(
            self.database, self.ipo_provider
        )
        self.updater = AutomaticUpdater(
            self.sync_service, settings, self.ipo_sync_service
        )
        self.sync_tasks = SyncTaskManager(self.sync_service)

    def status(self) -> dict[str, Any]:
        usage = self.database.get_provider_usage(DATA_SOURCE)
        ipo_usage = self.database.get_provider_usage(IPO_SOURCE)
        return {
            "service": "MarketMind AI",
            "provider": DATA_SOURCE,
            "provider_configured": self.provider is not None,
            "provider_token_present": self.settings.eodhd_api_token is not None,
            "daily_api_credit_usage": usage,
            "ipo_provider": IPO_SOURCE,
            "ipo_provider_configured": self.ipo_provider is not None,
            "ipo_daily_request_usage": ipo_usage,
            "ipo_sync_status": self.database.get_global_dataset_status(
                IPO_SOURCE, "calendar"
            ),
            "auto_update_enabled": self.settings.auto_update or self.settings.public_updates,
            "public_updates": self.settings.public_updates,
            "exchange_reports": self.public_status.copy(),
            "update_interval_hours": self.settings.update_interval_hours,
            "max_symbols_per_cycle": self.settings.max_symbols_per_cycle,
            "configured_exchanges": list(self.settings.exchanges),
            "configured_benchmarks": dict(self.settings.benchmark_symbols),
            "source_limitations": [
                "Market and fundamentals coverage depends on the selected EODHD plan.",
                "Provider values are not guaranteed real-time or error-free.",
                "Review EODHD terms and secure display/redistribution rights before sharing this app or its data.",
                "IPO Guru data requires a visible attribution link; current GMP is unofficial and category subscription/history requires a plan with those API scopes.",
            ],
        }

    def route_get(self, path: str, query: dict[str, list[str]]) -> Any:
        def one(name: str, default: str | None = None) -> str | None:
            values = query.get(name)
            return values[-1] if values else default

        def integer(name: str, default: int, maximum: int) -> int:
            raw_value = one(name)
            try:
                value = default if raw_value is None else int(raw_value)
            except ValueError as exc:
                raise APIError(400, f"{name} must be an integer.") from exc
            return min(max(value, 1), maximum)

        def number(name: str) -> float:
            raw_value = one(name)
            if raw_value is None:
                raise APIError(400, f"{name} is required.")
            try:
                value = float(raw_value)
            except ValueError as exc:
                raise APIError(400, f"{name} must be a number.") from exc
            if not math.isfinite(value):
                raise APIError(400, f"{name} must be finite.")
            return value

        if path == "/api/health":
            return {"ok": True, "service": "MarketMind AI"}
        if path == "/api/status":
            return self.status()
        if path == "/api/exchanges":
            return {"exchanges": list(self.settings.exchanges)}
        if path == "/api/sync/current":
            return {"task": self.sync_tasks.get_state()}
        if path == "/api/sync-runs":
            return {"runs": self.database.get_sync_runs(integer("limit", 20, 100))}
        if path == "/api/ipos":
            return {
                "source": IPO_SOURCE,
                "ipos": self.database.get_ipos(
                    source=IPO_SOURCE,
                    status=one("status"),
                    search=one("search", "") or "",
                    limit=integer("limit", 250, 2000),
                ),
                "source_configured": self.ipo_provider is not None,
                "sync_status": self.database.get_global_dataset_status(
                    IPO_SOURCE, "calendar"
                ),
                "attribution_url": "https://www.ipoguru.in/",
                "limitations": [
                    "IPO Guru's current GMP is an unofficial grey-market indication, not exchange pricing or a forecast.",
                    "Category subscription and historical data require an API plan with the corresponding scopes; unavailable plan scopes are not inferred.",
                ],
            }

        exchange = (one("exchange", self.settings.exchanges[0]) or "").upper()
        if exchange not in self.settings.exchanges:
            raise APIError(400, "Exchange is not in MARKETMIND_EXCHANGES.")
        if path == "/api/overview":
            return self.monitor.overview(exchange)
        if path == "/api/companies":
            search = one("search", "") or ""
            sector = one("sector", "") or ""
            limit = integer("limit", 250, 1000)
            offset_raw = one("offset", "0") or "0"
            try:
                offset = max(0, int(offset_raw))
            except ValueError as exc:
                raise APIError(400, "offset must be a non-negative integer.") from exc
            return {
                "companies": self.database.get_companies(
                    exchange=exchange,
                    search=search,
                    sector=sector,
                    limit=limit,
                    offset=offset,
                ),
                "total_count": self.database.count_companies(
                    exchange, search, sector
                ),
                "limit": limit,
                "offset": offset,
            }
        if path == "/api/sectors":
            return {"sectors": self.database.get_sectors(exchange)}
        if path == "/api/analysis/universe":
            return self.analysis.analyze_universe(
                exchange, integer("price_limit", 260, 5000)
            )
        if path == "/api/announcements":
            return {
                "announcements": self.database.get_announcements(
                    exchange=exchange,
                    symbol=one("symbol"),
                    limit=integer("limit", 100, 500),
                )
            }

        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "ipos"]:
            ipo = self.database.get_ipo(IPO_SOURCE, unquote(parts[2]))
            if ipo is None:
                raise APIError(404, "IPO was not found in the stored calendar.")
            return ipo
        if (
            len(parts) == 4
            and parts[:2] == ["api", "ipos"]
            and parts[3] in {"gmp-history", "subscription"}
        ):
            slug = unquote(parts[2])
            if self.database.get_ipo(IPO_SOURCE, slug) is None:
                raise APIError(404, "IPO was not found in the stored calendar.")
            metric_type = "gmp" if parts[3] == "gmp-history" else "subscription"
            return {
                "source": IPO_SOURCE,
                "slug": slug,
                "history": self.database.get_ipo_metric_history(
                    IPO_SOURCE, slug, metric_type
                ),
            }
        if (
            len(parts) == 4
            and parts[:2] == ["api", "ipos"]
            and parts[3] == "subscription-history"
        ):
            slug = unquote(parts[2])
            if self.database.get_ipo(IPO_SOURCE, slug) is None:
                raise APIError(404, "IPO was not found in the stored calendar.")
            return {
                "source": IPO_SOURCE,
                "slug": slug,
                "history": self.database.get_ipo_metric_history(
                    IPO_SOURCE, slug, "subscription"
                ),
            }
        if len(parts) == 4 and parts[:2] == ["api", "sectors"] and parts[3] == "analysis":
            sector = unquote(parts[2])
            if not sector.strip():
                raise APIError(400, "A sector name is required.")
            return self.analysis.analyze_sector(exchange, sector)
        if path == "/api/compare":
            raw_symbols = one("symbols", "") or ""
            symbols = list(
                dict.fromkeys(
                    symbol.strip().upper()
                    for symbol in raw_symbols.split(",")
                    if symbol.strip()
                )
            )
            if not symbols or len(symbols) > 5:
                raise APIError(400, "Provide between 1 and 5 comma-separated symbols.")
            comparisons = self.analysis.analyze_companies(exchange, symbols)
            for symbol, result in zip(symbols, comparisons):
                if result is None:
                    raise APIError(
                        404, f"Company {symbol} was not found on {exchange}."
                    )
            return {"exchange": exchange, "comparisons": comparisons}
        if len(parts) >= 3 and parts[:2] == ["api", "companies"]:
            symbol = unquote(parts[2]).upper()
            company = self.database.get_company(exchange, symbol)
            if company is None:
                raise APIError(404, f"Company {symbol} was not found on {exchange}.")
            if len(parts) == 4 and parts[3] == "risk":
                volatility = number("volatility") if "volatility" in query else 30.0
                drawdown = number("drawdown") if "drawdown" in query else 20.0
                if not (0 < volatility <= 1000 and 0 < drawdown <= 100):
                    raise APIError(400, "Use volatility in (0, 1000] and drawdown in (0, 100].")
                return stock_review(self.database, company, exchange, symbol, volatility, drawdown)
            if len(parts) == 3:
                return {
                    "company": self.database.get_company(exchange, symbol),
                    "fundamentals": self.database.get_fundamentals(exchange, symbol),
                    "announcements": self.database.get_announcements(
                        exchange, symbol, 100
                    ),
                }
            if len(parts) == 4 and parts[3] == "forecast":
                horizon = one("horizon", "1")
                if horizon not in ("1", "5"):
                    raise APIError(400, "Horizon must be 1 or 5 sessions.")
                return {
                    "symbol": symbol, "exchange": exchange,
                    **predict(self.database.get_prices(exchange, symbol, 1250), int(horizon),
                              self.database.get_announcements(exchange, symbol, 500)),
                }
            if len(parts) == 4 and parts[3] == "prices":
                return {
                    "prices": self.database.get_prices(
                        exchange, symbol, integer("limit", 500, 5000)
                    )
                }
            if len(parts) == 4 and parts[3] == "analysis":
                timeframe = one("timeframe", "daily") or "daily"
                if timeframe not in {"daily", "weekly", "monthly"}:
                    raise APIError(
                        400, "timeframe must be 'daily', 'weekly', or 'monthly'."
                    )
                assumption_keys = {
                    "annual_fcf_growth": "annual_fcf_growth",
                    "discount_rate": "discount_rate",
                    "terminal_growth_rate": "terminal_growth_rate",
                    "projection_years": "projection_years",
                }
                supplied = [one(key) is not None for key in assumption_keys]
                dcf_assumptions = None
                if any(supplied):
                    if not all(supplied):
                        raise APIError(
                            400,
                            "DCF requires annual_fcf_growth, discount_rate, "
                            "terminal_growth_rate, and projection_years.",
                        )
                    dcf_assumptions = {
                        key: number(key) for key in assumption_keys
                    }
                try:
                    result = self.analysis.analyze_company(
                        exchange, symbol, timeframe, dcf_assumptions
                    )
                except ValueError as exc:
                    raise APIError(400, str(exc)) from exc
                if result is None:
                    raise APIError(
                        404, f"Company {symbol} was not found on {exchange}."
                    )
                return result
            if len(parts) == 4 and parts[3] == "fundamentals":
                return {
                    "fundamentals": self.database.get_fundamentals(exchange, symbol),
                }
            if len(parts) == 4 and parts[3] == "statements":
                offset_raw = one("offset", "0") or "0"
                try:
                    offset = max(0, int(offset_raw))
                except ValueError as exc:
                    raise APIError(
                        400, "offset must be a non-negative integer."
                    ) from exc
                return {
                    "statements": self.database.get_statements(
                        exchange, symbol, integer("limit", 200, 1000), offset
                    ),
                    "total_count": self.database.count_statements(exchange, symbol),
                    "limit": integer("limit", 200, 1000),
                    "offset": offset,
                }
            if len(parts) == 4 and parts[3] == "announcements":
                return {
                    "announcements": self.database.get_announcements(
                        exchange, symbol, integer("limit", 100, 500)
                    )
                }
        raise APIError(404, "API route not found.")

    def route_post(self, path: str, body: dict[str, Any], client_ip: str) -> Any:
        if client_ip not in {"127.0.0.1", "::1"}:
            raise APIError(403, "Manual data refresh is restricted to localhost.")
        if path == "/api/ipos/analyze":
            try:
                result = analyze_ipo(body)
                return {**result, "review": ipo_review(result)}
            except ValueError as exc:
                raise APIError(400, str(exc)) from exc
        if path == "/api/ipos/sync":
            if self.ipo_provider is None:
                raise APIError(
                    503,
                    "IPO Guru is not configured. Set IPOGURU_API_KEY in the project .env file.",
                )
            try:
                return self.ipo_sync_service.sync(force=True)
            except ProviderHTTPError as exc:
                raise APIError(exc.status_code, str(exc)) from exc
            except ProviderError as exc:
                raise APIError(502, str(exc)) from exc
        parts = path.strip("/").split("/")
        if (
            len(parts) == 5
            and parts[:2] == ["api", "ipos"]
            and parts[4] == "refresh"
            and parts[3] in {
                "details",
                "gmp-history",
                "subscription",
                "subscription-history",
            }
        ):
            if self.ipo_provider is None:
                raise APIError(
                    503,
                    "IPO Guru is not configured. Set IPOGURU_API_KEY in the project .env file.",
                )
            slug = unquote(parts[2])
            try:
                if parts[3] == "details":
                    return self.ipo_sync_service.refresh_details(slug)
                if parts[3] == "gmp-history":
                    return self.ipo_sync_service.refresh_gmp_history(slug)
                if parts[3] == "subscription":
                    return self.ipo_sync_service.refresh_subscription(slug)
                return self.ipo_sync_service.refresh_subscription_history(slug)
            except ValueError as exc:
                raise APIError(404, str(exc)) from exc
            except ProviderHTTPError as exc:
                raise APIError(exc.status_code, str(exc)) from exc
            except ProviderError as exc:
                raise APIError(502, str(exc)) from exc
        if path != "/api/sync":
            raise APIError(404, "API route not found.")
        exchange = str(body.get("exchange") or self.settings.exchanges[0]).upper()
        scope = str(body.get("scope") or "all")
        if exchange not in self.settings.exchanges:
            raise APIError(400, "Exchange is not in MARKETMIND_EXCHANGES.")
        if scope not in {"universe", "all"}:
            raise APIError(400, "scope must be 'universe' or 'all'.")
        return self.sync_tasks.start(exchange, scope)


def create_server(
    app: MarketMindApplication, host: str, port: int
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "MarketMindAPI/0.1"

        def _send_json(self, status: int, payload: Any) -> None:
            encoded = json.dumps(payload, ensure_ascii=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
                payload = app.route_get(parsed.path, parse_qs(parsed.query))
            except APIError as exc:
                self._send_json(exc.status, {"error": str(exc)})
                return
            except (ValueError, sqlite3.Error) as exc:
                LOGGER.exception("API request failed: %s", exc)
                self._send_json(500, {"error": "Internal database or query error."})
                return
            self._send_json(200, payload)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                if content_length > 10_000:
                    raise APIError(413, "Request body is too large.")
                raw_body = self.rfile.read(content_length)
                body = json.loads(raw_body or b"{}")
                if not isinstance(body, dict):
                    raise APIError(400, "Request body must be a JSON object.")
                payload = app.route_post(parsed.path, body, self.client_address[0])
            except APIError as exc:
                self._send_json(exc.status, {"error": str(exc)})
                return
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": f"Invalid request: {exc}"})
                return
            self._send_json(202 if parsed.path == "/api/sync" else 200, payload)

        def log_message(self, format: str, *args: Any) -> None:
            LOGGER.info("%s - %s", self.address_string(), format % args)

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = Settings.from_env()
    app = MarketMindApplication(settings)
    server = create_server(app, settings.api_host, settings.api_port)
    app.updater.start()
    if settings.public_updates:
        start_public_updates(app)
    LOGGER.info(
        "MarketMind API listening on http://%s:%s (provider configured: %s)",
        settings.api_host,
        settings.api_port,
        app.provider is not None,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Shutting down MarketMind API.")
    finally:
        app.updater.stop()
        server.server_close()


if __name__ == "__main__":
    main()
