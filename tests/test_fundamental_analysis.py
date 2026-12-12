from __future__ import annotations

import unittest

from marketmind.analytics.fundamentals import analyze_fundamentals


def annual_statements(
    year: int,
    revenue: float,
    net_income: float,
    operating_income: float,
    equity: float,
    assets: float,
    liabilities: float,
    debt: float,
    operating_cash_flow: float,
    capex: float,
) -> list[dict[str, object]]:
    period_end = f"{year}-12-31"
    return [
        {
            "statement_type": "income",
            "period_type": "annual",
            "period_end": period_end,
            "currency": "INR",
            "data": {
                "totalRevenue": revenue,
                "netIncome": net_income,
                "operatingIncome": operating_income,
                "ebitda": operating_income + 6,
                "dilutedEPS": net_income / 10,
                "grossProfit": revenue * 0.4,
            },
        },
        {
            "statement_type": "balance_sheet",
            "period_type": "annual",
            "period_end": period_end,
            "currency": "INR",
            "data": {
                "totalAssets": assets,
                "totalLiabilities": liabilities,
                "totalStockholderEquity": equity,
                "shortLongTermDebtTotal": debt,
                "cashAndCashEquivalents": 10,
                "totalCurrentAssets": (year - 2018) * 20,
                "totalCurrentLiabilities": (year - 2018) * 10,
            },
        },
        {
            "statement_type": "cash_flow",
            "period_type": "annual",
            "period_end": period_end,
            "currency": "INR",
            "data": {
                "totalCashFromOperatingActivities": operating_cash_flow,
                "capitalExpenditures": capex,
            },
        },
    ]


class FundamentalAnalysisTests(unittest.TestCase):
    def test_growth_margins_returns_and_free_cash_flow_use_statements(self) -> None:
        statements = (
            annual_statements(2022, 100, 10, 12, 100, 200, 100, 30, 15, -5)
            + annual_statements(2023, 120, 12, 18, 110, 250, 140, 40, 18, -6)
            + annual_statements(2024, 150, 15, 24, 120, 300, 180, 60, 25, -8)
        )
        snapshots = [
            {
                "as_of_date": "2024-12-31",
                "sector": "Technology",
                "industry": "Software",
                "market_cap": 1_000_000,
                "pe_ratio": 20,
                "pb_ratio": 2,
                "eps": 1.5,
                "data": {
                    "Highlights": {"DividendYield": "1.5%"},
                    "Valuation": {"EnterpriseValueEbitda": 8},
                    "SharesStats": {"SharesOutstanding": 1000},
                },
            }
        ]

        result = analyze_fundamentals(snapshots, statements)
        metrics = result["metrics"]
        latest = next(
            row for row in result["periods"] if row["period_end"] == "2024-12-31"
        )

        self.assertAlmostEqual(metrics["revenue_yoy_pct"], 25)
        self.assertAlmostEqual(metrics["net_income_yoy_pct"], 25)
        self.assertAlmostEqual(metrics["eps_yoy_pct"], 25)
        self.assertAlmostEqual(metrics["net_margin_pct"], 10)
        self.assertAlmostEqual(metrics["operating_margin_pct"], 16)
        self.assertAlmostEqual(metrics["roe_pct"], 15 / 115 * 100)
        self.assertAlmostEqual(metrics["roce_pct"], 24 / 220 * 100)
        self.assertAlmostEqual(metrics["debt_to_equity"], 0.5)
        self.assertEqual(metrics["free_cash_flow"], 17)
        self.assertEqual(metrics["dividend_yield_pct"], 1.5)
        self.assertEqual(metrics["enterprise_value_to_ebitda"], 8)
        self.assertEqual(latest["period_type"], "annual")
        self.assertEqual(result["financial_condition"], "improving")
        self.assertEqual(result["shareholding_data"]["sharesoutstanding"], 1000)

    def test_financial_sector_metrics_are_only_reported_when_supplied(self) -> None:
        result = analyze_fundamentals(
            [
                {
                    "as_of_date": "2024-12-31",
                    "sector": "Financial Services",
                    "data": {
                        "Highlights": {
                            "GrossNpaRatio": "2.1%",
                            "NIM": "3.4%",
                            "CapitalAdequacyRatio": "17.2%",
                        }
                    },
                }
            ],
            [],
        )

        self.assertEqual(result["sector_specific_metrics"]["gross_npa_ratio"], 2.1)
        self.assertEqual(result["sector_specific_metrics"]["net_interest_margin"], 3.4)
        self.assertIsNone(
            result["sector_specific_metrics"]["net_npa_ratio"]
        )
        self.assertTrue(any("not supplied" in item for item in result["risk_flags"]))

    def test_missing_and_zero_denominator_data_remain_unavailable(self) -> None:
        result = analyze_fundamentals(
            [],
            annual_statements(2024, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        )

        metrics = result["metrics"]
        self.assertEqual(result["status"], "available")
        self.assertIsNone(metrics["debt_to_equity"])
        self.assertIsNone(metrics["net_margin_pct"])
        self.assertIsNone(metrics["roe_pct"])

    def test_empty_financial_history_reports_insufficient_data(self) -> None:
        result = analyze_fundamentals([], [])

        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["periods"], [])
        self.assertIsNone(result["metrics"]["revenue"])


if __name__ == "__main__":
    unittest.main()
