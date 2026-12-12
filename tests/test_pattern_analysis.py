from __future__ import annotations

import unittest
from datetime import date, timedelta

from marketmind.analytics.patterns import (
    detect_candlestick_patterns,
    detect_chart_patterns,
)


def bars_from_closes(closes: list[float]) -> list[dict[str, object]]:
    start = date(2024, 1, 1)
    return [
        {
            "trading_date": (start + timedelta(days=index)).isoformat(),
            "open": close - 0.25,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "adjusted_close": close,
            "volume": 1000,
        }
        for index, close in enumerate(closes)
    ]


class PatternAnalysisTests(unittest.TestCase):
    def test_hammer_is_reported_as_confirmed_only_after_a_later_break(self) -> None:
        rows = bars_from_closes([15, 14, 13, 12, 11])
        rows[4].update(
            {
                "open": 10.6,
                "high": 11.2,
                "low": 8.0,
                "close": 11.0,
                "adjusted_close": 11.0,
            }
        )
        rows.append(
            {
                "trading_date": "2024-01-06",
                "open": 11.0,
                "high": 11.8,
                "low": 10.8,
                "close": 11.5,
                "adjusted_close": 11.5,
                "volume": 1200,
            }
        )

        patterns = detect_candlestick_patterns(rows)
        hammer = next(item for item in patterns if item["name"] == "hammer")

        self.assertEqual(hammer["pattern_date"], "2024-01-05")
        self.assertEqual(hammer["status"], "confirmed")
        self.assertEqual(hammer["confirmed_date"], "2024-01-06")

    def test_double_top_confirmation_is_not_backdated_before_pivot_is_known(self) -> None:
        closes = [
            100, 105, 110, 115, 120, 115, 110, 105, 103, 102, 104, 108, 112,
            116, 119, 116, 112, 108, 104, 103, 104, 107, 110, 105, 100, 95,
        ]
        patterns = detect_chart_patterns(bars_from_closes(closes))
        double_top = next(item for item in patterns if item["name"] == "double_top")

        self.assertEqual(double_top["status"], "confirmed")
        self.assertGreater(double_top["confirmed_date"], double_top["observable_date"])
        self.assertEqual(double_top["pattern_date"], "2024-01-15")

    def test_flag_breakout_needs_volume_confirmation(self) -> None:
        impulse = [100 + index * 1.5 for index in range(15)]
        consolidation = [
            121.0, 120.9, 121.1, 120.8, 121.0,
            120.9, 121.1, 120.8, 121.0, 120.9,
        ]
        rows = bars_from_closes(impulse + consolidation + [125.0])
        rows[-1]["volume"] = 4000

        patterns = detect_chart_patterns(rows)
        flag = next(item for item in patterns if item["name"] == "bullish_flag")

        self.assertEqual(flag["status"], "confirmed")
        self.assertEqual(flag["confirmed_date"], rows[-1]["trading_date"])


if __name__ == "__main__":
    unittest.main()
