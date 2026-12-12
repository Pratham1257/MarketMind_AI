from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from marketmind.db import Database
from marketmind.providers.ipoguru import IPOGuruProvider
from marketmind.services.ipos import IPOSyncService


class IPOGuruFixtureHandler(BaseHTTPRequestHandler):
    headers_seen: list[dict[str, str]] = []
    requests_seen: list[str] = []

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        type(self).headers_seen.append(dict(self.headers.items()))
        type(self).requests_seen.append(self.path)
        responses: dict[str, Any] = {
            "/api/v2/ipos": {
                "success": True,
                "plan": "standard",
                "data": [
                    {
                        "slug": "example-ipo",
                        "name": "Example IPO",
                        "type": "Mainboard",
                        "status": "Open",
                        "open_date": "2026-12-10",
                        "close_date": "2026-12-12",
                        "price_min": 100,
                        "price_max": 110,
                        "gmp": {
                            "price": "7.5",
                            "percentage": "6.82%",
                            "updated_at": "2026-12-12T08:00:00Z",
                        },
                        "subscription_total": "2.5",
                        "web_url": "https://www.ipoguru.in/ipo/example-ipo",
                    }
                ],
            },
            "/api/v2/ipos/example-ipo/gmp/history": {
                "success": True,
                "data": {
                    "summary": {"days": 1},
                    "trend": [
                        {
                            "date": "2026-12-12",
                            "price": "7.5",
                            "price_value": 7.5,
                            "percentage": "6.82",
                        }
                    ],
                },
            },
            "/api/v2/ipos/example-ipo": {
                "success": True,
                "data": {
                    "slug": "example-ipo",
                    "name": "Example IPO",
                    "sector": "Technology",
                    "status": "Open",
                    "timeline": {
                        "open_date": "2026-12-10",
                        "close_date": "2026-12-12",
                    },
                    "issue": {
                        "price_min": 100,
                        "price_max": 110,
                        "nse_symbol": "EXAMPLE",
                        "listing_on": "NSE",
                    },
                    "company": {
                        "financials": {"headers": ["FY2026"], "rows": []},
                        "risks": ["Provider-reported risk."],
                    },
                },
            },
            "/api/v2/ipos/example-ipo/subscription": {
                "success": True,
                "data": {
                    "summary": {"updated_at": "2026-12-12T08:30:00Z"},
                    "categories": [
                        {"key": "QIB", "times": "1.5", "times_value": 1.5},
                        {"key": "RETAIL", "times": "2.5", "times_value": 2.5},
                    ],
                },
            },
            "/api/v2/ipos/example-ipo/subscription/history": {
                "success": True,
                "data": {
                    "day_wise": [
                        {
                            "date": "2026-12-12",
                            "time": "17:00:00",
                            "qib": "1.5",
                            "retail": "2.5",
                            "total": "2.0",
                        }
                    ]
                },
            },
        }
        body = json.dumps(responses.get(parsed.path, {"success": False})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


class FixtureIPOGuruProvider(IPOGuruProvider):
    name = "IPO Guru"

    def __init__(self) -> None:
        pass

    def list_ipos(self, months: int = 0) -> list[dict[str, Any]]:
        return [
            {
                "slug": "example-ipo",
                "name": "Example IPO",
                "type": "Mainboard",
                "status": "Open",
                "open_date": "2026-12-10",
                "close_date": "2026-12-12",
                "price_min": 100,
                "price_max": 110,
                "gmp": {
                    "price": "7.5",
                    "percentage": "6.82%",
                    "updated_at": "2026-12-12T08:00:00Z",
                },
                "subscription_total": "2.5",
                "web_url": "https://www.ipoguru.in/ipo/example-ipo",
            }
        ]

    def get_gmp_history(self, slug: str) -> dict[str, Any]:
        return {
            "trend": [
                {
                    "date": "2026-12-12",
                    "price": "7.5",
                    "price_value": 7.5,
                    "percentage": "6.82",
                }
            ]
        }

    def get_ipo(self, slug: str) -> dict[str, Any]:
        return {
            "slug": slug,
            "name": "Example IPO",
            "sector": "Technology",
            "status": "Open",
            "timeline": {
                "open_date": "2026-12-10",
                "close_date": "2026-12-12",
            },
            "issue": {
                "price_min": 100,
                "price_max": 110,
                "nse_symbol": "EXAMPLE",
                "listing_on": "NSE",
            },
            "company": {
                "financials": {"headers": ["FY2026"], "rows": []},
                "risks": ["Provider-reported risk."],
            },
        }

    def get_subscription(self, slug: str) -> dict[str, Any]:
        return {
            "summary": {"updated_at": "2026-12-12T08:30:00Z"},
            "categories": [
                {"key": "QIB", "times": "1.5", "times_value": 1.5},
                {"key": "RETAIL", "times": "2.5", "times_value": 2.5},
            ],
        }

    def get_subscription_history(self, slug: str) -> dict[str, Any]:
        return {
            "day_wise": [
                {
                    "date": "2026-12-12",
                    "time": "17:00:00",
                    "qib": "1.5",
                    "retail": "2.5",
                    "total": "2.0",
                }
            ]
        }


class IPOIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp_dir.name) / "marketmind.sqlite3")
        self.database.initialize()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), IPOGuruFixtureHandler
        )
        IPOGuruFixtureHandler.headers_seen = []
        IPOGuruFixtureHandler.requests_seen = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def test_ipoguru_provider_keeps_key_in_header_and_reads_calendar(self) -> None:
        provider = IPOGuruProvider("fixture-secret")
        provider.base_url = f"http://127.0.0.1:{self.server.server_port}/api/v2"

        rows = provider.list_ipos(months=0)

        self.assertEqual(rows[0]["slug"], "example-ipo")
        self.assertEqual(
            {
                key.lower(): value
                for key, value in IPOGuruFixtureHandler.headers_seen[0].items()
            }["x-api-key"],
            "fixture-secret",
        )
        self.assertNotIn("fixture-secret", IPOGuruFixtureHandler.requests_seen[0])

    def test_ipo_calendar_and_paid_metric_snapshots_are_persisted(self) -> None:
        service = IPOSyncService(
            self.database, FixtureIPOGuruProvider()
        )

        result = service.sync(force=True)
        details = service.refresh_details("example-ipo")
        gmp = service.refresh_gmp_history("example-ipo")
        subscription = service.refresh_subscription("example-ipo")
        history = service.refresh_subscription_history("example-ipo")
        stored_ipo = self.database.get_ipo("IPO Guru", "example-ipo")
        gmp_history = self.database.get_ipo_metric_history(
            "IPO Guru", "example-ipo", "gmp"
        )
        subscription_history = self.database.get_ipo_metric_history(
            "IPO Guru", "example-ipo", "subscription"
        )

        self.assertEqual(result["ipos_saved"], 1)
        self.assertEqual(stored_ipo["gmp_price"], 7.5)
        self.assertEqual(stored_ipo["gmp_percentage"], 6.82)
        self.assertEqual(
            details["data"]["ipo_details"]["company"]["risks"],
            ["Provider-reported risk."],
        )
        self.assertEqual(gmp["rows_saved"], 1)
        self.assertEqual(subscription["rows_saved"], 2)
        self.assertEqual(history["rows_saved"], 3)
        self.assertEqual(gmp_history[0]["metric_value"], 7.5)
        self.assertEqual(len(subscription_history), 6)


if __name__ == "__main__":
    unittest.main()
