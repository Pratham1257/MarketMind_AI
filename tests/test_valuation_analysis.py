from __future__ import annotations

import unittest

from marketmind.analytics.valuation import analyze_valuation


class ValuationAnalysisTests(unittest.TestCase):
    def test_peer_medians_exclude_subject_and_dcf_uses_explicit_assumptions(self) -> None:
        metrics = {
            "symbol": "SUBJECT",
            "pe_ratio": 12,
            "pb_ratio": 2,
            "enterprise_value_to_ebitda": 8,
            "free_cash_flow": 100,
            "debt": 20,
            "cash": 10,
            "shareholding_data": {"sharesoutstanding": 10},
        }
        peers = [
            {"symbol": "SUBJECT", "pe_ratio": 12, "pb_ratio": 2},
            {"symbol": "PEER1", "pe_ratio": 10, "pb_ratio": 1.5},
            {"symbol": "PEER2", "pe_ratio": 20, "pb_ratio": 2.5},
            {"symbol": "LOSSMAKER", "pe_ratio": -5, "pb_ratio": None},
        ]
        assumptions = {
            "annual_fcf_growth": 0.05,
            "discount_rate": 0.1,
            "terminal_growth_rate": 0.03,
            "projection_years": 2,
        }

        result = analyze_valuation(
            metrics, peers, assumptions, current_price=100, symbol="SUBJECT"
        )

        self.assertEqual(
            result["sector_peer_comparison"]["pe_ratio"]["peer_count"], 2
        )
        self.assertEqual(
            result["sector_peer_comparison"]["pe_ratio"]["sector_peer_median"], 15
        )
        self.assertEqual(result["dcf_scenario"]["status"], "available")
        self.assertAlmostEqual(
            result["dcf_scenario"]["projected_free_cash_flows"][0], 105
        )
        self.assertAlmostEqual(
            result["dcf_scenario"]["enterprise_value"],
            105 / 1.1 + 110.25 / 1.1**2
            + (110.25 * 1.03 / 0.07) / 1.1**2,
        )
        self.assertEqual(result["dcf_scenario"]["net_debt"], 10)
        self.assertEqual(result["dcf_scenario"]["implied_value_per_share"], (result["dcf_scenario"]["enterprise_value"] - 10) / 10)

    def test_dcf_is_unavailable_without_data_or_explicit_inputs(self) -> None:
        missing_cash_flow = analyze_valuation(
            {"free_cash_flow": None},
            assumptions={
                "annual_fcf_growth": 0.05,
                "discount_rate": 0.1,
                "terminal_growth_rate": 0.03,
                "projection_years": 5,
            },
        )
        no_assumptions = analyze_valuation({"free_cash_flow": 100})

        self.assertEqual(missing_cash_flow["dcf_scenario"]["status"], "unavailable")
        self.assertEqual(no_assumptions["dcf_scenario"]["status"], "not_requested")

    def test_dcf_rejects_terminal_growth_at_or_above_discount_rate(self) -> None:
        with self.assertRaises(ValueError):
            analyze_valuation(
                {"free_cash_flow": 100},
                assumptions={
                    "annual_fcf_growth": 0.05,
                    "discount_rate": 0.05,
                    "terminal_growth_rate": 0.05,
                    "projection_years": 5,
                },
            )


if __name__ == "__main__":
    unittest.main()
