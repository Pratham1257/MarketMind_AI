from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from streamlit.testing.v1 import AppTest

from marketmind.api import MarketMindApplication, create_server
from marketmind.config import Settings, PROJECT_ROOT


class APIAndDashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        settings = Settings(
            project_root=Path(self.temp_dir.name),
            database_path=Path(self.temp_dir.name) / "marketmind.sqlite3",
            eodhd_api_token=None,
            exchanges=("NSE",),
            api_host="127.0.0.1",
            api_port=0,
            auto_update=False,
            update_interval_hours=24,
            max_symbols_per_cycle=5,
            daily_api_credit_budget=18,
        )
        self.app = MarketMindApplication(settings)
        self.app.database.upsert_companies(
            "NSE",
            [{"symbol": "TEST", "name": "Test Company", "sector": "Technology"}],
        )
        self.app.database.upsert_prices(
            "NSE",
            "TEST",
            [
                {
                    "date": "2025-01-01",
                    "open": 10,
                    "high": 11,
                    "low": 9,
                    "close": 10,
                    "volume": 100,
                },
                {
                    "date": "2025-01-02",
                    "open": 10,
                    "high": 12,
                    "low": 10,
                    "close": 11,
                    "volume": 120,
                },
            ],
        )
        self.server = create_server(self.app, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def get(self, path: str) -> dict:
        with urlopen(f"{self.base_url}{path}", timeout=5) as response:
            return json.loads(response.read())

    def test_api_serves_market_overview_and_reports_missing_provider(self) -> None:
        health = self.get("/api/health")
        status = self.get("/api/status")
        overview = self.get("/api/overview?exchange=NSE")

        self.assertTrue(health["ok"])
        self.assertFalse(status["provider_configured"])
        self.assertEqual(overview["company_count"], 1)
        self.assertEqual(overview["gainers"][0]["symbol"], "TEST")

    def test_company_api_paginates_and_rejects_bad_limits(self) -> None:
        page = self.get("/api/companies?exchange=NSE&limit=1&offset=0")
        self.assertEqual(page["total_count"], 1)
        self.assertEqual(page["companies"][0]["symbol"], "TEST")
        with self.assertRaises(HTTPError) as response:
            urlopen(f"{self.base_url}/api/companies?exchange=NSE&limit=bad")
        self.assertEqual(response.exception.code, 400)
        response.exception.close()

    def test_manual_sync_requires_provider_configuration(self) -> None:
        request = Request(
            f"{self.base_url}/api/sync",
            data=b'{"exchange":"NSE","scope":"all"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as response:
            urlopen(request, timeout=5)
        self.assertEqual(response.exception.code, 503)
        response.exception.close()

    def test_streamlit_dashboard_renders_live_api_data(self) -> None:
        original_url = os.environ.get("MARKETMIND_API_URL")
        os.environ["MARKETMIND_API_URL"] = self.base_url
        try:
            app_test = AppTest.from_file(
                str(PROJECT_ROOT / "streamlit_app.py"), default_timeout=45
            ).run()
        finally:
            if original_url is None:
                os.environ.pop("MARKETMIND_API_URL", None)
            else:
                os.environ["MARKETMIND_API_URL"] = original_url

        self.assertFalse(app_test.exception)
        self.assertEqual(app_test.metric[0].value, "1")
        self.assertEqual(app_test.metric[1].value, "1")

    def test_streamlit_company_details_use_api_price_history(self) -> None:
        original_url = os.environ.get("MARKETMIND_API_URL")
        os.environ["MARKETMIND_API_URL"] = self.base_url
        try:
            app_test = AppTest.from_file(
                str(PROJECT_ROOT / "streamlit_app.py"), default_timeout=45
            ).run()
            app_test.segmented_control(key="dashboard_section").set_value(
                "Company details"
            ).run()
        finally:
            if original_url is None:
                os.environ.pop("MARKETMIND_API_URL", None)
            else:
                os.environ["MARKETMIND_API_URL"] = original_url

        self.assertFalse(app_test.exception)
        self.assertTrue(app_test.echarts_chart)
        self.assertEqual(app_test.selectbox[0].value, "TEST - Test Company")


if __name__ == "__main__":
    unittest.main()
