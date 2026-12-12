from __future__ import annotations

import unittest
from datetime import date, timedelta

from marketmind.analytics.technical import analyze_technicals


def rising_bars(count: int) -> list[dict[str, object]]:
    start = date(2024, 1, 1)
    rows = []
    for index in range(count):
        close = 100.0 + index
        rows.append(
            {
                "trading_date": (start + timedelta(days=index)).isoformat(),
                "open": close - 0.5,
                "high": close + 1,
                "low": close - 1,
                "close": close,
                "adjusted_close": close,
                "volume": 1000,
            }
        )
    return rows


class TechnicalAnalysisTests(unittest.TestCase):
    def test_indicator_values_match_hand_calculated_rising_series(self) -> None:
        analysis = analyze_technicals(rising_bars(250))
        indicators = analysis["indicators"]

        self.assertAlmostEqual(indicators["sma20"], 339.5)
        self.assertAlmostEqual(indicators["sma50"], 324.5)
        self.assertAlmostEqual(indicators["sma200"], 249.5)
        self.assertAlmostEqual(indicators["rsi14"], 100)
        self.assertAlmostEqual(indicators["atr14"], 2)
        self.assertAlmostEqual(indicators["adx14"], 100)
        self.assertEqual(analysis["trend"], "aligned_uptrend")

    def test_relative_volume_uses_prior_bars_and_explains_missing_intraday_data(self) -> None:
        rows = rising_bars(25)
        rows[-1]["volume"] = 4000

        analysis = analyze_technicals(rows)

        self.assertEqual(analysis["indicators"]["relative_volume20"], 4)
        self.assertIsNone(analysis["indicators"]["vwap"])
        self.assertIn("Intraday", analysis["indicators"]["vwap_availability"])
        self.assertTrue(any("not guaranteed trading signals" in item
                            for item in analysis["observations_text"]))

    def test_weekly_and_monthly_timeframes_aggregate_daily_bars(self) -> None:
        rows = rising_bars(70)

        weekly = analyze_technicals(rows, "weekly")
        monthly = analyze_technicals(rows, "monthly")

        self.assertLess(weekly["observations"], len(rows))
        self.assertLess(monthly["observations"], weekly["observations"])
        self.assertEqual(weekly["series"][-1]["close"], rows[-1]["close"])
        self.assertEqual(weekly["series"][-1]["volume"], 7000)
        self.assertEqual(monthly["series"][-1]["volume"], 10000)

    def test_adjusted_close_is_used_for_indicator_prices(self) -> None:
        rows = rising_bars(20)
        for row in rows:
            row["adjusted_close"] = float(row["close"]) * 0.5

        analysis = analyze_technicals(rows)

        self.assertAlmostEqual(analysis["indicators"]["close"], 59.5)
        self.assertTrue(analysis["price_basis"].startswith("Provider adjusted_close"))

    def test_invalid_timeframe_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            analyze_technicals(rising_bars(5), "intraday")


if __name__ == "__main__":
    unittest.main()
