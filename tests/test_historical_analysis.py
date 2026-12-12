from __future__ import annotations

import unittest
from datetime import date, timedelta

from marketmind.analytics.historical import (
    analyze_event_reactions,
    analyze_historical_performance,
)


def prices(closes: list[float], adjusted: bool = True) -> list[dict[str, object]]:
    start = date(2024, 1, 1)
    return [
        {
            "trading_date": (start + timedelta(days=index)).isoformat(),
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "adjusted_close": close * 0.9 if adjusted else None,
            "volume": 1000,
        }
        for index, close in enumerate(closes)
    ]


class HistoricalAnalysisTests(unittest.TestCase):
    def test_adjusted_returns_and_volatility_use_provider_total_return_prices(self) -> None:
        rows = prices([100 + index for index in range(22)])

        result = analyze_historical_performance(rows)

        self.assertAlmostEqual(result["returns_pct"]["1_month"], 21)
        self.assertEqual(result["price_basis"], "total_return_adjusted_close")
        self.assertIsNotNone(result["annualized_volatility_pct"])

    def test_short_history_does_not_invent_long_window_returns(self) -> None:
        result = analyze_historical_performance(prices([100, 105, 110]))

        self.assertIsNone(result["returns_pct"]["1_month"])
        self.assertIsNone(result["returns_pct"]["5_years"])

    def test_drawdown_reports_peak_trough_and_recovery(self) -> None:
        rows = prices([100, 120, 90, 120])

        drawdown = analyze_historical_performance(rows)["maximum_drawdown"]

        self.assertAlmostEqual(drawdown["maximum_drawdown_pct"], -25)
        self.assertEqual(drawdown["peak_date"], "2024-01-02")
        self.assertEqual(drawdown["trough_date"], "2024-01-03")
        self.assertEqual(drawdown["recovery_date"], "2024-01-04")
        self.assertTrue(drawdown["recovered"])

    def test_price_only_fallback_is_explicit_when_adjusted_prices_are_incomplete(self) -> None:
        rows = prices([100, 110, 121])
        rows[1]["adjusted_close"] = None

        result = analyze_historical_performance(rows)

        self.assertEqual(result["price_basis"], "price_only_close")
        self.assertAlmostEqual(result["returns_pct"]["1_month"] or 0, 0)
        self.assertIn("close-only", result["limitations"][0])

    def test_event_reactions_respect_report_timing_and_disclaim_causality(self) -> None:
        rows = prices([100, 110, 120])
        events = [
            {
                "report_date": "2024-01-02",
                "before_after_market": "BeforeMarket",
                "actual": 2.4,
                "estimate": 2.0,
                "event_type": "earnings",
                "source": "fixture",
            },
            {
                "report_date": "2024-01-02",
                "before_after_market": "AfterMarket",
                "actual": 2.4,
                "estimate": 2.0,
                "event_type": "earnings",
                "source": "fixture",
            },
        ]

        result = analyze_event_reactions(rows, events)
        before_market, after_market = sorted(
            result["events"], key=lambda item: item["timing_basis"], reverse=True
        )

        self.assertEqual(before_market["timing_basis"], "before_market_open")
        self.assertAlmostEqual(before_market["returns"]["first_session"], 10)
        self.assertAlmostEqual(before_market["eps_surprise_pct"], 20)
        self.assertEqual(after_market["timing_basis"], "after_market_close")
        self.assertAlmostEqual(
            after_market["returns"]["first_session"], (120 / 110 - 1) * 100
        )
        self.assertIn("do not establish", before_market["interpretation"])


if __name__ == "__main__":
    unittest.main()
