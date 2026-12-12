from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from marketmind.config import Settings
from marketmind.db import DATA_SOURCE, Database
from marketmind.providers.base import ProviderError
from marketmind.services.ingestion import (
    AutomaticUpdater,
    SyncService,
    build_provider,
)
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
        self.database = Database(settings.database_path)
        self.database.initialize()
        self.provider = build_provider(self.database, settings)
        self.sync_service = SyncService(self.database, self.provider, settings)
        self.monitor = MarketMonitor(self.database)
        self.updater = AutomaticUpdater(self.sync_service, settings)
        self.sync_tasks = SyncTaskManager(self.sync_service)

    def status(self) -> dict[str, Any]:
        usage = self.database.get_provider_usage(DATA_SOURCE)
        return {
            "service": "MarketMind AI",
            "provider": DATA_SOURCE,
            "provider_configured": self.provider is not None,
            "provider_token_present": self.settings.eodhd_api_token is not None,
            "daily_api_credit_usage": usage,
            "auto_update_enabled": self.settings.auto_update,
            "update_interval_hours": self.settings.update_interval_hours,
            "max_symbols_per_cycle": self.settings.max_symbols_per_cycle,
            "configured_exchanges": list(self.settings.exchanges),
            "source_limitations": [
                "Market and fundamentals coverage depends on the selected EODHD plan.",
                "Provider values are not guaranteed real-time or error-free.",
                "Review EODHD terms and secure display/redistribution rights before sharing this app or its data.",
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
        if path == "/api/announcements":
            return {
                "announcements": self.database.get_announcements(
                    exchange=exchange,
                    symbol=one("symbol"),
                    limit=integer("limit", 100, 500),
                )
            }

        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[:2] == ["api", "companies"]:
            symbol = parts[2].upper()
            if self.database.get_company(exchange, symbol) is None:
                raise APIError(404, f"Company {symbol} was not found on {exchange}.")
            if len(parts) == 3:
                return {
                    "company": self.database.get_company(exchange, symbol),
                    "fundamentals": self.database.get_fundamentals(exchange, symbol),
                    "announcements": self.database.get_announcements(
                        exchange, symbol, 100
                    ),
                }
            if len(parts) == 4 and parts[3] == "prices":
                return {
                    "prices": self.database.get_prices(
                        exchange, symbol, integer("limit", 500, 5000)
                    )
                }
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
            raise APIError(403, "Manual sync is restricted to localhost.")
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
            self._send_json(202, payload)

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
