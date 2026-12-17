"""Expanding-window ridge forecasts on chronological end-of-day observations."""
from datetime import date, timedelta
from collections import Counter

import numpy as np


def predict(rows, horizon=1, news=()):
    if horizon not in (1, 5):
        raise ValueError("Horizon must be 1 or 5 sessions.")
    if len(rows) < 160:
        return {"available": False, "reason": "At least 160 daily prices are required.",
                "observations": len(rows)}
    days = [date.fromisoformat(r["trading_date"]) for r in rows]
    if any(not 0 < (b-a).days <= 10 for a, b in zip(days, days[1:])):
        return {"available": False, "reason": "Check duplicate dates, ordering or gaps over 10 days."}
    basis = "adjusted_close" if all(r.get("adjusted_close") is not None for r in rows) else "close"
    prices = np.asarray([r.get(basis) for r in rows], dtype=float)
    if not np.all(np.isfinite(prices) & (prices > 0)) or np.ptp(prices) == 0:
        return {"available": False, "reason": "Prices must be positive, finite and variable."}

    counts = Counter(str(item.get("published_at", ""))[:10] for item in news)
    names = ["1-session return", "5-session return", "20-session return",
             "5-session volatility", "20-session volatility", "Previous calendar day news count"]
    daily = np.diff(prices) / prices[:-1] * 100
    features = []
    for i in range(20, len(rows)):
        features.append([*((prices[i] / prices[i-k] - 1) * 100 for k in (1, 5, 20)),
                         daily[i-5:i].std(), daily[i-20:i].std(),
                         counts[(days[i]-timedelta(days=1)).isoformat()]])
    x = np.asarray(features)
    y = (prices[20+horizon:] / prices[20:-horizon] - 1) * 100

    def fit(origin):
        # A training target must end on or before the forecast origin.
        end = origin - horizon + 1
        train, target = x[:end], y[:end]
        scale = train.std(axis=0)
        scale[scale < 1e-8] = 1
        z = (train - train.mean(axis=0)) / scale
        weights = np.linalg.solve(z.T @ z + 10 * np.eye(x.shape[1]),
                                  z.T @ (target - target.mean()))
        effects = (x[origin] - train.mean(axis=0)) / scale * weights
        return float(target.mean()), effects

    history = []
    for i in range(len(y)-40*horizon, len(y), horizon):
        if i < 80 + horizon - 1:
            continue
        mean, effects = fit(i)
        history.append({"as_of": days[i+20].isoformat(),
                        "end": days[i+20+horizon].isoformat(),
                        "forecast": float(mean + effects.sum()), "actual": float(y[i])})
    actual = np.array([h["actual"] for h in history])
    estimates = np.array([h["forecast"] for h in history])
    errors = actual - estimates
    mean, effects = fit(len(x)-1)
    estimate = float(mean + effects.sum())
    warnings = []
    if basis == "close":
        warnings.append("Using raw closes throughout. Corporate actions can distort returns.")
    if (date.today() - days[-1]).days > 5:
        warnings.append("Stored prices are over five calendar days old. This is a historical estimate.")
    if not x[:, -1].any():
        warnings.append("No matching prior-day news. News contributes zero.")
    if np.abs(errors).mean() >= np.abs(actual).mean():
        warnings.append("The model did not beat zero return on mean absolute error.")
    return {
        "available": True, "as_of": days[-1].isoformat(), "basis": basis,
        "horizon": horizon, "training_samples": len(y), "return_pct": estimate,
        "training_mean_pct": mean, "contributions_pp": dict(zip(names, effects.tolist())),
        "mae_pp": float(np.abs(errors).mean()), "baseline_mae_pp": float(np.abs(actual).mean()),
        "rmse_pp": float(np.sqrt(np.mean(errors**2))),
        "direction_match_pct": float(100 * np.mean(np.sign(actual) == np.sign(estimates))),
        "history": history, "warnings": warnings,
    }
