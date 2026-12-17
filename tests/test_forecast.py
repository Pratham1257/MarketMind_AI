from datetime import date, timedelta
import math
import unittest

from marketmind.analytics.forecast import predict


def sample(n=400):
    return [{"trading_date": (date(2020, 1, 1) + timedelta(days=i)).isoformat(),
             "close": 100 + math.sin(i/4) + i/10} for i in range(n)]


class ForecastTests(unittest.TestCase):
    def test_walk_forward(self):
        rows = sample()
        for horizon in (1, 5):
            result = predict(rows, horizon)
            self.assertEqual(len(result["history"]), 40)
            self.assertAlmostEqual(result["return_pct"], result["training_mean_pct"]
                                   + sum(result["contributions_pp"].values()))
            first = result["history"][0]
            cutoff = next(i for i, r in enumerate(rows) if r["trading_date"] == first["as_of"])
            self.assertAlmostEqual(first["forecast"], predict(rows[:cutoff+1], horizon)["return_pct"])
            self.assertAlmostEqual(first["actual"], 100*(rows[cutoff+horizon]["close"]/rows[cutoff]["close"]-1))
            self.assertAlmostEqual(result["baseline_mae_pp"],
                                   sum(abs(h["actual"]) for h in result["history"])/40)

    def test_quality(self):
        for rows in (sample(159), sample()[:90]+sample()[110:],
                     [dict(r, close=10) for r in sample()], [dict(r, close=float("nan")) for r in sample()]):
            self.assertFalse(predict(rows)["available"])
        with self.assertRaises(ValueError):
            predict(sample(), 3)
        self.assertTrue(predict(sample(160), 5)["available"])

    def test_news_and_adjustments(self):
        rows = [dict(r, adjusted_close=r["close"], close=1) for r in sample()]
        news = [{"published_at": r["trading_date"]} for r in rows[::3]]
        result = predict(rows, news=news)
        self.assertEqual(result["basis"], "adjusted_close")
        self.assertEqual(result, predict(rows, news=news + [{"published_at": rows[-1]["trading_date"]}]))
        self.assertNotEqual(result["contributions_pp"]["Previous calendar day news count"], 0)

