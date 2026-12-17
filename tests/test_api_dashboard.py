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

    def test_partial_import_preserves_listings(self):
        self.app.database.upsert_companies("NSE", [{"symbol":"MORE", "name":"More"}],
                                           full_listing=False)
        result = self.get("/api/overview?exchange=NSE")
        self.assertEqual(result["company_count"], 2)
        self.assertEqual(result["advances"], 1)
        self.assertFalse(result["decliners"])

    def test_company_api_paginates_and_rejects_bad_limits(self) -> None:
        page = self.get("/api/companies?exchange=NSE&limit=1&offset=0")
        self.assertEqual(page["total_count"], 1)
        self.assertEqual(page["companies"][0]["symbol"], "TEST")
        with self.assertRaises(HTTPError) as response:
            urlopen(f"{self.base_url}/api/companies?exchange=NSE&limit=bad")
        self.assertEqual(response.exception.code, 400)
        response.exception.close()

    def test_analysis_endpoints_return_transparent_company_and_universe_data(self) -> None:
        company = self.get("/api/companies/TEST/analysis?exchange=NSE&timeframe=weekly")
        universe = self.get("/api/analysis/universe?exchange=NSE&price_limit=260")
        sector = self.get("/api/sectors/Technology/analysis?exchange=NSE")

        self.assertEqual(company["company"]["symbol"], "TEST")
        self.assertIn("historical_performance", company["analysis"])
        self.assertEqual(universe["coverage"]["supported_companies"], 1)
        self.assertEqual(universe["companies"][0]["symbol"], "TEST")
        self.assertEqual(sector["company_count"], 1)

    def test_analysis_rejects_invalid_dcf_projection_years(self) -> None:
        with self.assertRaises(HTTPError) as response:
            urlopen(
                f"{self.base_url}/api/companies/TEST/analysis?exchange=NSE"
                "&annual_fcf_growth=0.1&discount_rate=0.1"
                "&terminal_growth_rate=0.02&projection_years=2.5"
            )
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

    def test_ipo_api_reports_optional_provider_and_restricts_refresh(self) -> None:
        payload = self.get("/api/ipos")
        self.assertEqual(payload["source"], "IPO Guru")
        self.assertFalse(payload["source_configured"])
        self.assertEqual(payload["attribution_url"], "https://www.ipoguru.in/")
        request = Request(
            f"{self.base_url}/api/ipos/sync",
            data=b"{}",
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

    def test_forecast_api_and_dashboard(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        endpoint = "/api/companies/TEST/forecast?exchange=NSE"
        self.assertFalse(self.get(endpoint)["available"])
        with self.assertRaises(HTTPError) as error:
            self.get(endpoint + "&horizon=3")
        self.assertEqual(error.exception.code, 400)
        error.exception.close()
        rows = []
        for i in range(200):
            price = 10 + i / 100 + (i % 3) / 10
            rows.append(dict(date=(date(2025, 1, 3) + timedelta(days=i)).isoformat(),
                             open=price, high=price+1, low=price-1, close=price, volume=100))
        self.app.database.upsert_prices("NSE", "TEST", rows)
        forecast = self.get(endpoint + "&horizon=5")
        self.assertTrue(forecast["available"])
        with patch.dict(os.environ, MARKETMIND_API_URL=self.base_url):
            app = AppTest.from_file(str(PROJECT_ROOT / "streamlit_app.py"), default_timeout=45).run()
            app.segmented_control(key="dashboard_section").set_value("ML forecasts").run()
            app.text_input[0].set_value("TEST")
            next(x for x in app.selectbox if x.label.startswith("Forecast horizon")).set_value(5)
            next(b for b in app.button if b.label == "Run forecast").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value, f"{forecast['return_pct']:+.2f}%")
            self.assertTrue(app.get("vega_lite_chart"))

    def test_risk_api_and_dashboard(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        path = "/api/companies/TEST/risk?exchange=NSE"
        self.assertEqual(self.get(path)["status"], "Incomplete evidence")
        for bad in ("drawdown=0", "drawdown=101", "volatility=NaN", "volatility=abc"):
            with self.assertRaises(HTTPError) as error:
                self.get(path + "&" + bad)
            with error.exception as response:
                self.assertEqual(response.code, 400)
        rows = []
        for i in range(180):
            price = 10 if i < 179 else 7
            rows.append(dict(date=(date(2025, 1, 3) + timedelta(days=i)).isoformat(),
                             open=price, high=price+1, low=price-1, close=price, volume=100))
        self.app.database.upsert_prices("NSE", "TEST", rows)
        result = self.get(path)
        self.assertFalse(result["model"]["eligible"])
        self.assertIn("stale", result["model"]["reason"])
        self.assertTrue(result["flags"])
        self.assertFalse(self.get(path+"&volatility=1000&drawdown=99")["flags"])
        with patch.dict(os.environ, MARKETMIND_API_URL=self.base_url):
            app = AppTest.from_file(str(PROJECT_ROOT / "streamlit_app.py"), default_timeout=45).run()
            app.segmented_control(key="dashboard_section").set_value("Risk review").run()
            app.text_input(key="risk_symbol").set_value("test")
            next(b for b in app.button if b.label == "Review risk").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[1].value, f"{result['market']['max_drawdown_pct']:.2f}%")
            self.assertTrue(app.get("vega_lite_chart"))
            self.assertTrue(any("Estimate withheld" in m.value for m in app.markdown))

    def test_recent_risk_dashboard_shows_eligible_model(self):
        from datetime import date, timedelta
        from math import sin
        from unittest.mock import patch

        self.app.database.upsert_companies("NSE", [{"symbol": "FRESH", "name": "Fresh"}])
        rows = []
        for i in range(320):
            price = 100 + sin(i / 4) + i / 10
            rows.append(dict(date=(date.today() - timedelta(days=319-i)).isoformat(),
                             open=price, high=price+1, low=price-1, close=price,
                             adjusted_close=price, volume=100))
        self.app.database.upsert_prices("NSE", "FRESH", rows)
        report = self.get("/api/companies/FRESH/risk?exchange=NSE")
        self.assertTrue(report["model"]["eligible"])
        self.assertEqual(report["status"], "Incomplete evidence")
        with patch.dict(os.environ, MARKETMIND_API_URL=self.base_url):
            app = AppTest.from_file(str(PROJECT_ROOT / "streamlit_app.py"), default_timeout=45).run()
            app.segmented_control(key="dashboard_section").set_value("Risk review").run()
            app.text_input(key="risk_symbol").set_value("FRESH")
            next(b for b in app.button if b.label == "Review risk").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Experimental return estimate" in m.value for m in app.markdown))

    def test_offer_analysis(self):
        result = self.app.route_post("/api/ipos/analyze", dict(price=120, eps=6,
            peer_pe=16, revenue=80, prior=100, profit=8, debt=60, equity=30), "127.0.0.1")
        for actual, expected in zip(result["metrics"].values(), [20, 25, -20, 10, 2], strict=True):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(len(result["flags"]), 3)

    def test_offer_missing_and_loss(self):
        result = self.app.route_post("/api/ipos/analyze", dict(price=120, eps=-1,
            equity=0, debt=40), "127.0.0.1")
        self.assertTrue(all(v is None for v in result["metrics"].values()))
        self.assertTrue(result["missing"])
        self.assertEqual(len(result["flags"]), 2)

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
        self.assertTrue(app_test.get("vega_lite_chart"))
        self.assertEqual(app_test.selectbox[0].value, "TEST - Test Company")

    def test_streamlit_part_two_sections_render_without_provider_data(self) -> None:
        original_url = os.environ.get("MARKETMIND_API_URL")
        os.environ["MARKETMIND_API_URL"] = self.base_url
        try:
            app_test = AppTest.from_file(
                str(PROJECT_ROOT / "streamlit_app.py"), default_timeout=45
            ).run()
            app_test.segmented_control(key="dashboard_section").set_value(
                "Stock & IPO analysis"
            ).run()
            app_test.selectbox[0].set_value("Company analysis").run()
            app_test.text_input[0].set_value("TEST")
            next(b for b in app_test.button if b.label == "Analyze company").click().run()
            self.assertFalse(app_test.exception)
            self.assertTrue(app_test.get("vega_lite_chart"))
            app_test.segmented_control(key="dashboard_section").set_value(
                "IPO intelligence"
            ).run()
            app_test.number_input(key="offer_manual_price").set_value(120.0)
            app_test.number_input(key="offer_manual_eps").set_value(6.0)
            next(b for b in app_test.button if b.label == "Calculate IPO metrics").click().run()
            self.assertTrue(any("IPO risk review" in m.value for m in app_test.markdown))
            self.assertIn("20.00", app_test.table[0].value["Value"].tolist())
        finally:
            if original_url is None:
                os.environ.pop("MARKETMIND_API_URL", None)
            else:
                os.environ["MARKETMIND_API_URL"] = original_url

        self.assertFalse(app_test.exception)
        self.assertTrue(any("IPO Guru" in item.value for item in app_test.markdown))


if __name__ == "__main__":
    unittest.main()

