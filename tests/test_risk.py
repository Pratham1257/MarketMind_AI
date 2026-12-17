from datetime import date, timedelta
from math import sqrt
import unittest
from unittest.mock import Mock

from marketmind.analytics.ipo import analyze_ipo
from marketmind.analytics.risk import ipo_review, market_risk, model_review, stock_review


TODAY = date(2026, 3, 1)


def prices(values, age=0):
    return [dict(trading_date=(TODAY - timedelta(days=len(values)-1-i+age)).isoformat(),
                 adjusted_close=value, close=10) for i, value in enumerate(values)]


class RiskTests(unittest.TestCase):
    def test_known_decline_and_recovery(self):
        result = market_risk(prices([100]*59 + [80, 100]), TODAY)
        self.assertEqual(result["max_drawdown_pct"], 20)
        self.assertEqual(result["current_drawdown_pct"], 0)
        self.assertAlmostEqual(result["worst_5pct_mean_return"], -20/3)
        self.assertAlmostEqual(result["annual_volatility_pct"],
                               sqrt((400+625-25/60)*252/59))

    def test_invalid_histories(self):
        for values in ([1]*61, list(range(1,61)), [2]*60+[None],
                       [2]*60+[0], [2]*60+[float("inf")]):
            self.assertIn("reason", market_risk(prices(values), TODAY))
        rows = prices(range(1, 90))
        self.assertIn("reason", market_risk(rows[:40]+rows[55:], TODAY))
        self.assertIn("reason", market_risk(rows[::-1], TODAY))
        self.assertIn("reason", market_risk(prices(range(1, 80), -1), TODAY))

    def test_model_filters(self):
        model = dict(available=True, history=[{}]*20, basis="adjusted_close", mae_pp=1,
                     baseline_mae_pp=2, warnings=[], return_pct=3)
        market = dict(age_days=5, basis="adjusted_close")
        self.assertEqual(model_review(model, market)["return_pct"], 3)
        for changes, changes_market in [({"history": [{}]*19}, {}), ({"mae_pp": 2}, {}),
                                        ({"basis": "close"}, {}), ({}, {"age_days": 6})]:
            review = model_review(model | changes, market | changes_market)
            self.assertFalse(review["eligible"])
            self.assertIsNone(review["return_pct"])

    def test_financial_and_market_flags(self):
        db = Mock()
        db.get_prices.return_value = prices([100]*60+[80])
        db.get_fundamentals.return_value = []
        db.get_announcements.return_value = []
        db.get_statements.return_value = [
            dict(period_end="2025-12-31", period_type="annual", statement_type=kind, data=data)
            for kind, data in [
                ("income", dict(totalRevenue=100, netIncome=-1)),
                ("balance_sheet", dict(totalStockholderEquity=10, shortLongTermDebtTotal=30)),
                ("cash_flow", dict(totalCashFromOperatingActivities=-2))]]
        report = stock_review(db, {}, "NSE", "TEST", 1000, 20, TODAY)
        self.assertEqual(report["financials"]["debt_to_equity"], 3)
        self.assertEqual(len(report["flags"]), 4)
        self.assertFalse(report["gaps"])
        self.assertFalse(report["model"]["eligible"])
        db.get_statements.return_value = []
        report = stock_review(db, {}, "NSE", "TEST", 1000, 21, TODAY)
        self.assertEqual(report["status"], "Incomplete evidence")
        self.assertFalse(report["flags"])

    def test_ipo_missing_loss_and_complete(self):
        self.assertEqual(ipo_review(analyze_ipo({}))["status"], "Incomplete evidence")
        inputs = dict(price=10, eps=1, peer_pe=12, profit=2, prior=8, revenue=10, debt=1, equity=4)
        self.assertEqual(ipo_review(analyze_ipo(inputs))["status"], "No threshold triggered")
        self.assertEqual(ipo_review(analyze_ipo(inputs | {"profit": -1}))["status"],
                         "Review flagged risks")
        self.assertTrue(ipo_review(analyze_ipo(inputs | {"prior": 0}))["unavailable_metrics"])
