from __future__ import annotations

import tempfile
import unittest
import sqlite3
from dataclasses import replace
from pathlib import Path

from marketmind.config import Settings
from marketmind.db import Database
from marketmind.services.ingestion import REFRESH_INTERVALS_DAYS, SyncService
from marketmind.services.monitoring import MarketMonitor


class FixtureProvider:
    name = "fixture"

    def list_companies(self, exchange: str) -> list[dict]:
        return [
            {
                "symbol": "TEST",
                "name": "Test Company",
                "currency": "INR",
                "country": "India",
                "security_type": "Common Stock",
            }
        ]

    def get_history(self, symbol: str, exchange: str, start_date: str) -> list[dict]:
        return [
            {
                "date": "2025-01-02",
                "open": 95,
                "high": 105,
                "low": 94,
                "close": 100,
                "adjusted_close": 99,
                "volume": 1000,
            },
            {
                "date": "2025-01-03",
                "open": 101,
                "high": 111,
                "low": 100,
                "close": 110,
                "adjusted_close": 109,
                "volume": 1500,
            },
            {
                "date": "2025-01-04",
                "open": 110,
                "high": 108,
                "low": 100,
                "close": 105,
                "adjusted_close": 104,
                "volume": 1200,
            },
        ]

    def get_fundamentals(
        self, symbol: str, exchange: str
    ) -> tuple[dict, list[dict]]:
        return (
            {
                "as_of_date": "2025-01-03",
                "sector": "Technology",
                "industry": "Software",
                "market_cap": 1_000_000,
                "pe_ratio": 15,
                "pb_ratio": 2,
                "eps": 5,
                "revenue": 500_000,
                "net_income": 50_000,
                "data": {"source_metric": "reported"},
            },
            [
                {
                    "statement_type": "income",
                    "period_type": "annual",
                    "period_end": "2024-12-31",
                    "currency": "INR",
                    "data": {"Revenue": 500_000, "NetIncome": 50_000},
                }
            ],
        )

    def get_news(self, symbol: str, exchange: str, start_date: str) -> list[dict]:
        return [
            {
                "id": "test-news-1",
                "published_at": "2025-01-03T10:00:00Z",
                "title": "Test Company reports results",
                "summary": "Provider-sourced announcement.",
                "url": "https://example.test/article",
                "publisher": "Fixture publisher",
            }
        ]

    def get_earnings(
        self, symbol: str, exchange: str, start_date: str, end_date: str
    ) -> list[dict]:
        return [
            {
                "report_date": "2025-01-03",
                "date": "2024-12-31",
                "before_after_market": "AfterMarket",
                "actual": 2.1,
                "estimate": 2.0,
            }
        ]


class DataPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp_dir.name) / "marketmind.sqlite3")
        self.database.initialize()
        self.settings = Settings(
            project_root=Path(self.temp_dir.name),
            database_path=self.database.path,
            eodhd_api_token="test-token",
            exchanges=("NSE",),
            api_host="127.0.0.1",
            api_port=8000,
            auto_update=False,
            update_interval_hours=24,
            max_symbols_per_cycle=5,
            daily_api_credit_budget=18,
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_pipeline_persists_validated_data_and_market_summary(self) -> None:
        service = SyncService(self.database, FixtureProvider(), self.settings)

        result = service.run_exchange("NSE", "all")

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["companies_seen"], 1)
        self.assertEqual(result["rows_rejected"], 1)
        company = self.database.get_company("NSE", "TEST")
        self.assertEqual(company["sector"], "Technology")
        self.assertEqual(company["latest_date"], "2025-01-03")
        self.assertAlmostEqual(company["change_pct"], 10.0)
        self.assertEqual(len(self.database.get_statements("NSE", "TEST")), 1)
        self.assertEqual(len(self.database.get_announcements("NSE", "TEST")), 1)
        earnings = self.database.get_earnings_events("NSE", "TEST")
        self.assertEqual(len(earnings), 1)
        self.assertEqual(earnings[0]["actual"], 2.1)
        universe_inputs = self.database.get_analysis_universe_inputs("NSE")
        self.assertEqual(len(universe_inputs), 1)
        self.assertEqual(len(universe_inputs[0]["prices"]), 2)
        self.assertEqual(len(universe_inputs[0]["fundamentals"]), 1)
        sector_inputs = self.database.get_sector_fundamental_inputs(
            "NSE", "Technology"
        )
        self.assertEqual(len(sector_inputs), 1)
        self.assertEqual(len(sector_inputs[0]["statements"]), 1)
        self.assertEqual(
            self.database.get_due_symbols("NSE", 5, REFRESH_INTERVALS_DAYS), []
        )

        overview = MarketMonitor(self.database).overview("NSE")
        self.assertEqual(overview["company_count"], 1)
        self.assertEqual(overview["latest_price_date"], "2025-01-03")
        self.assertEqual(overview["gainers"][0]["symbol"], "TEST")

    def test_price_validation_rejects_bad_ohlc_without_losing_valid_rows(self) -> None:
        self.database.upsert_companies(
            "NSE", [{"symbol": "TEST", "name": "Test Company"}]
        )
        saved, rejected = self.database.upsert_prices(
            "NSE",
            "TEST",
            [
                {
                    "date": "2025-02-01",
                    "open": 10,
                    "high": 12,
                    "low": 9,
                    "close": 11,
                    "volume": 10,
                },
                {
                    "date": "2025-02-02",
                    "open": 10,
                    "high": 9,
                    "low": 8,
                    "close": 10,
                    "volume": 10,
                },
            ],
        )
        self.assertEqual((saved, rejected), (1, 1))
        self.assertEqual(len(self.database.get_prices("NSE", "TEST")), 1)

    def test_company_universe_refresh_deactivates_removed_symbols(self) -> None:
        self.database.upsert_companies(
            "NSE",
            [
                {"symbol": "A", "name": "Company A"},
                {"symbol": "B", "name": "Company B"},
            ],
        )
        self.database.upsert_companies(
            "NSE", [{"symbol": "A", "name": "Company A"}]
        )
        self.assertEqual(
            [row["symbol"] for row in self.database.get_companies("NSE")],
            ["A"],
        )

    def test_configured_market_index_history_is_persisted_separately(self) -> None:
        settings = replace(
            self.settings,
            benchmark_symbols=(("NSE", "NIFTY.INDX"),),
        )
        service = SyncService(self.database, FixtureProvider(), settings)

        result = service.run_exchange("NSE", "all")
        benchmark = self.database.get_market_benchmark("NSE")

        self.assertEqual(result["status"], "completed")
        self.assertEqual(benchmark["ticker"], "NIFTY.INDX")
        self.assertEqual(benchmark["prices"][-1]["trading_date"], "2025-01-03")
        self.assertIsNotNone(
            self.database.get_global_dataset_status(
                "EOD Historical Data (EODHD)", "benchmark:NSE"
            )
        )

    def test_api_call_credit_budget_charges_each_endpoint_cost(self) -> None:
        self.assertTrue(
            self.database.reserve_provider_call(
                "fixture", api_call_cost=1, daily_budget=15
            )
        )
        self.assertTrue(
            self.database.reserve_provider_call(
                "fixture", api_call_cost=10, daily_budget=15
            )
        )
        self.assertFalse(
            self.database.reserve_provider_call(
                "fixture", api_call_cost=5, daily_budget=15
            )
        )
        usage = self.database.get_provider_usage("fixture")
        self.assertEqual(usage["api_call_credits"], 11)

    def test_legacy_request_usage_migration_fails_closed_for_today(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        connection = sqlite3.connect(legacy_path)
        try:
            connection.execute(
                """
                CREATE TABLE provider_usage (
                    usage_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    daily_budget INTEGER NOT NULL,
                    PRIMARY KEY (usage_date, source)
                )
                """
            )
            connection.execute(
                """
                INSERT INTO provider_usage
                    (usage_date, source, request_count, daily_budget)
                VALUES ('2025-01-01', 'legacy', 3, 18)
                """
            )
            connection.commit()
        finally:
            connection.close()

        legacy_database = Database(legacy_path)
        legacy_database.initialize()
        usage = legacy_database.get_provider_usage("legacy")
        self.assertEqual(usage["api_call_credits"], 18)
        self.assertFalse(
            legacy_database.reserve_provider_call(
                "legacy", api_call_cost=1, daily_budget=18
            )
        )


if __name__ == "__main__":
    unittest.main()
