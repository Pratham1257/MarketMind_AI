"""Auditable risk reviews. Forecasts never cancel observed risk flags."""
from datetime import date
from math import ceil, isfinite, sqrt
from statistics import fmean, stdev

from marketmind.analytics.forecast import predict
from marketmind.analytics.fundamentals import analyze_fundamentals


def market_risk(rows, today):
    window = rows[-253:]
    if len(window) < 61:
        return {"reason": "Collect at least 61 daily prices to measure downside."}
    basis = "adjusted_close" if all(r.get("adjusted_close") is not None for r in window) else "close"
    try:
        days = [date.fromisoformat(r["trading_date"]) for r in window]
        prices = [float(r[basis]) for r in window]
    except (KeyError, ValueError, TypeError):
        return {"reason": "Check incomplete prices and dates."}
    if days[-1] > today or any(not 0 < (b-a).days <= 10 for a, b in zip(days, days[1:])):
        return {"reason": "Check future dates, duplicate dates or gaps longer than ten days."}
    if not all(isfinite(p) and p > 0 for p in prices) or min(prices) == max(prices):
        return {"reason": "Check invalid or unchanged prices."}
    returns = [100 * (b-a) / a for a, b in zip(prices, prices[1:])]
    peak = prices[0]
    curve = []
    for day, price in zip(days, prices):
        peak = max(peak, price)
        curve.append({"date": day.isoformat(), "drawdown_pct": 100 * (price-peak) / peak})
    tail = sorted(returns)[:ceil(len(returns)*0.05)]
    return {
        "basis": basis, "source": window[-1].get("source"), "sessions": len(returns),
        "as_of": days[-1].isoformat(), "age_days": (today-days[-1]).days,
        "annual_volatility_pct": stdev(returns) * sqrt(252),
        "max_drawdown_pct": -min(r["drawdown_pct"] for r in curve),
        "current_drawdown_pct": -curve[-1]["drawdown_pct"],
        "worst_5pct_mean_return": fmean(tail), "curve": curve,
    }


def model_review(model, market):
    if not model["available"]:
        return {"eligible": False, "reason": model["reason"]}
    reasons = []
    if market["age_days"] > 5:
        reasons.append("Prices are stale.")
    if model["basis"] != market["basis"]:
        reasons.append("Model and review price bases differ.")
    if len(model["history"]) < 20:
        reasons.append("Fewer than 20 evaluation periods.")
    if model["mae_pp"] >= model["baseline_mae_pp"]:
        reasons.append("Mean absolute error did not beat the zero-return baseline.")
    return {
        "eligible": not reasons, "reason": " ".join(reasons),
        "periods": len(model["history"]), "mae_pp": model["mae_pp"],
        "baseline_mae_pp": model["baseline_mae_pp"], "warnings": model["warnings"],
        "return_pct": None if reasons else model["return_pct"],
    }


def stock_review(db, company, exchange, symbol, volatility, drawdown, today=None):
    today = today or date.today()
    rows = db.get_prices(exchange, symbol, 1250)
    market = market_risk(rows, today)
    flags, gaps = [], []
    if "reason" in market:
        gaps.append(market["reason"])
        model = {"eligible": False, "reason": "Price checks failed."}
    else:
        if market["age_days"] > 5:
            gaps.append("Refresh prices before interpreting this historical review.")
        if market["basis"] == "close":
            gaps.append("Raw closes can reflect splits or dividends. Verify corporate actions.")
        if market["annual_volatility_pct"] >= volatility:
            flags.append(f"Annualized volatility reached the {volatility:g}% review threshold.")
        if market["max_drawdown_pct"] >= drawdown:
            flags.append(f"Peak-to-trough decline reached the {drawdown:g}% review threshold.")
        try:
            forecast = predict(rows, 5, db.get_announcements(exchange, symbol, 500))
        except (ValueError, TypeError):
            forecast = {"available": False, "reason": "Check older price records."}
        model = model_review(forecast, market)

    fundamentals = analyze_fundamentals(db.get_fundamentals(exchange, symbol),
                                        db.get_statements(exchange, symbol, 1000),
                                        company.get("sector"))
    period = next((p for kind in ("quarterly", "annual")
                   for p in reversed(fundamentals["periods"])
                   if p["period_type"] == kind and p["revenue"] is not None), None)
    flags.extend(fundamentals["risk_flags"])
    financials = {}
    if period is None:
        gaps.append("Collect a financial statement with reported revenue.")
    else:
        financials = {k: period.get(k) for k in ("period_end", "period_type", "currency", "net_income",
                      "operating_cash_flow", "debt_to_equity", "equity")}
        age = (today - date.fromisoformat(period["period_end"])).days
        if not 0 <= age <= (180 if period["period_type"] == "quarterly" else 550):
            gaps.append("Verify the financial reporting date and refresh statements.")
        if period.get("equity") is not None and period["equity"] <= 0:
            flags.append("Non-positive equity limits interpretation of leverage.")
        for field in ("net_income", "operating_cash_flow", "debt_to_equity", "equity"):
            if financials[field] is None:
                gaps.append("Missing " + field.replace("_", " ") + ".")
    if not model["eligible"]:
        interpretation = "Use historical observations only. The model check withheld the estimate."
    elif abs(model["return_pct"]) <= model["mae_pp"]:
        interpretation = "The estimate is no larger in magnitude than the model's historical mean absolute error."
    elif model["return_pct"] > 0 and flags:
        interpretation = "The positive estimate conflicts with flagged risks. Review those risks independently."
    elif model["return_pct"] < 0:
        interpretation = "The model estimates a decline. Compare it with past declines and verify the financial evidence."
    else:
        interpretation = "The estimate exceeds historical mean absolute error in magnitude. That comparison is not a confidence interval."
    return {
        "symbol": symbol, "exchange": exchange, "market": market, "financials": financials,
        "interpretation": interpretation,
        "thresholds_pct": {"volatility": volatility, "drawdown": drawdown},
        "flags": flags, "gaps": gaps, "model": model,
        "status": "Review flagged risks" if flags else "Incomplete evidence" if gaps
                  else "No threshold triggered",
    }


def ipo_review(result):
    missing = [k for k, v in result["metrics"].items() if v is None]
    steps = []
    if result["missing"] or missing:
        steps.append("Verify missing figures and ratio denominators in the offer document.")
    if result["flags"]:
        steps.append("Check flagged figures against audited statements and comparable issuers.")
    steps.append("Review use of proceeds, dilution and issuer-specific risks in the prospectus.")
    return {"status": "Review flagged risks" if result["flags"] else
            "Incomplete evidence" if missing or result["missing"] else "No threshold triggered",
            "unavailable_metrics": missing, "checks": steps}
