from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from marketmind.providers.base import ProviderBudgetExceeded
from marketmind.providers.eodhd import EODHDProvider


class ProviderFixtureHandler(BaseHTTPRequestHandler):
    calls: list[tuple[str, dict[str, list[str]]]] = []

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        type(self).calls.append((parsed.path, query))
        responses: dict[str, Any] = {
            "/api/exchange-symbol-list/NSE": [
                {
                    "Code": "ABC",
                    "Name": "Example Industries",
                    "Currency": "INR",
                    "Country": "India",
                    "Type": "Common Stock",
                }
            ],
            "/api/eod/ABC.NSE": [
                {
                    "date": "2025-01-01",
                    "open": 10,
                    "high": 12,
                    "low": 9,
                    "close": 11,
                    "adjusted_close": 10.5,
                    "volume": 100,
                }
            ],
            "/api/fundamentals/ABC.NSE": {
                "General": {
                    "Sector": "Industrials",
                    "Industry": "Manufacturing",
                    "CurrencyCode": "INR",
                },
                "Highlights": {
                    "MarketCapitalization": 1_000_000,
                    "PERatio": 12,
                    "EarningsShare": 3,
                    "RevenueTTM": 100_000,
                    "NetIncomeTTM": 8_000,
                },
                "Valuation": {"TrailingPE": 12, "PriceBookMRQ": 2},
                "Financials": {
                    "Income_Statement": {
                        "yearly": {
                            "2024-12-31": {
                                "date": "2024-12-31",
                                "totalRevenue": "100000",
                            }
                        },
                        "quarterly": {},
                    }
                },
            },
            "/api/news": [
                {
                    "id": "provider-item",
                    "date": "2025-01-02T10:00:00Z",
                    "title": "Company publishes results",
                    "content": "Provider text",
                    "link": "https://example.test/announcement",
                    "source": "Example publisher",
                }
            ],
            "/api/calendar/earnings": {
                "type": "Earnings",
                "earnings": [
                    {
                        "code": "ABC.NSE",
                        "report_date": "2025-01-02",
                        "date": "2024-12-31",
                        "before_after_market": "AfterMarket",
                        "currency": "INR",
                        "actual": 2.1,
                        "estimate": 2.0,
                        "difference": 0.1,
                        "percent": 5,
                    }
                ],
            },
        }
        body = json.dumps(responses.get(parsed.path, {"error": "not found"})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


class EODHDProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        ProviderFixtureHandler.calls = []
        self.api_costs: list[int] = []
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), ProviderFixtureHandler
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.provider = EODHDProvider(
            "unit-test-token",
            before_request=lambda cost: self.api_costs.append(cost) or True,
        )
        self.provider.base_url = f"http://127.0.0.1:{self.server.server_port}/api"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_all_provider_adapters_normalize_source_data(self) -> None:
        companies = self.provider.list_companies("NSE")
        prices = self.provider.get_history("ABC", "NSE", "2020-01-01")
        fundamentals, statements = self.provider.get_fundamentals("ABC", "NSE")
        news = self.provider.get_news("ABC", "NSE", "2025-01-01")
        earnings = self.provider.get_earnings(
            "ABC", "NSE", "2020-01-01", "2025-07-01"
        )

        self.assertEqual(companies[0]["symbol"], "ABC")
        self.assertEqual(companies[0]["country"], "India")
        self.assertEqual(prices[0]["adjusted_close"], 10.5)
        self.assertEqual(fundamentals["sector"], "Industrials")
        self.assertEqual(fundamentals["pe_ratio"], 12)
        self.assertEqual(len(statements), 1)
        self.assertEqual(statements[0]["period_type"], "annual")
        self.assertEqual(news[0]["title"], "Company publishes results")
        self.assertEqual(len(news[0]["id"]), 64)
        self.assertEqual(earnings[0]["actual"], 2.1)
        self.assertEqual(len(ProviderFixtureHandler.calls), 5)
        self.assertEqual(self.api_costs, [1, 1, 10, 5, 1])
        for _, query in ProviderFixtureHandler.calls:
            self.assertEqual(query["api_token"], ["unit-test-token"])
            self.assertEqual(query["fmt"], ["json"])

    def test_daily_budget_blocks_request_before_network_call(self) -> None:
        provider = EODHDProvider(
            "unit-test-token",
            before_request=lambda cost: False,
        )
        provider.base_url = self.provider.base_url

        with self.assertRaises(ProviderBudgetExceeded):
            provider.list_companies("NSE")
        self.assertEqual(ProviderFixtureHandler.calls, [])


if __name__ == "__main__":
    unittest.main()
