from __future__ import annotations

import math
from datetime import date
from statistics import stdev
from typing import Any, Mapping, Sequence


_RETURN_WINDOWS = {
    "1_month": 21,
    "3_months": 63,
    "6_months": 126,
    "1_year": 252,
    "3_years": 756,
    "5_years": 1260,
}


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _price_series(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    valid: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            trading_date = date.fromisoformat(str(row["trading_date"])[:10])
        except (KeyError, TypeError, ValueError):
            continue
        close = _number(row.get("close"))
        adjusted_close = _number(row.get("adjusted_close"))
        if close is None or close <= 0:
            continue
        valid[trading_date.isoformat()] = {
            "date": trading_date.isoformat(),
            "close": close,
            "adjusted_close": (
                adjusted_close if adjusted_close is not None and adjusted_close > 0 else None
            ),
        }
    ordered = [valid[key] for key in sorted(valid)]
    use_adjusted = bool(ordered) and all(
        row["adjusted_close"] is not None for row in ordered
    )
    field = "adjusted_close" if use_adjusted else "close"
    return [
        {"date": row["date"], "close": row[field]} for row in ordered
    ], "total_return_adjusted_close" if use_adjusted else "price_only_close"


def _total_return(prices: Sequence[Mapping[str, Any]]) -> float | None:
    if len(prices) < 2:
        return None
    first = prices[0]["close"]
    last = prices[-1]["close"]
    return (last / first - 1) * 100 if first > 0 else None


def _drawdown(prices: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    peak_price: float | None = None
    peak_index = 0
    worst_drawdown = 0.0
    worst_peak_index = 0
    worst_trough_index = 0
    peak_price_at_worst = 0.0
    for index, row in enumerate(prices):
        close = row["close"]
        if peak_price is None or close > peak_price:
            peak_price = close
            peak_index = index
        if peak_price:
            drawdown = (close / peak_price - 1) * 100
            if drawdown < worst_drawdown:
                worst_drawdown = drawdown
                worst_peak_index = peak_index
                worst_trough_index = index
                peak_price_at_worst = peak_price
    recovery_index = next(
        (
            index
            for index in range(worst_trough_index + 1, len(prices))
            if peak_price_at_worst and prices[index]["close"] >= peak_price_at_worst
        ),
        None,
    )
    return {
        "maximum_drawdown_pct": worst_drawdown if prices else None,
        "peak_date": prices[worst_peak_index]["date"] if prices else None,
        "trough_date": prices[worst_trough_index]["date"] if prices else None,
        "recovery_date": (
            prices[recovery_index]["date"] if recovery_index is not None else None
        ),
        "recovery_observations": (
            recovery_index - worst_peak_index if recovery_index is not None else None
        ),
        "recovered": recovery_index is not None if prices else None,
    }


def _annualized_volatility(prices: Sequence[Mapping[str, Any]]) -> float | None:
    returns = [
        prices[index]["close"] / prices[index - 1]["close"] - 1
        for index in range(1, len(prices))
        if prices[index - 1]["close"] > 0
    ]
    if len(returns) < 2:
        return None
    return stdev(returns) * math.sqrt(252) * 100


def _event_date(event: Mapping[str, Any]) -> date | None:
    raw = event.get("report_date") or event.get("published_at") or event.get("date")
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def analyze_event_reactions(
    price_rows: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    limit: int = 100,
) -> dict[str, Any]:
    prices, basis = _price_series(price_rows)
    reactions = []
    for event in events:
        event_day = _event_date(event)
        if event_day is None:
            continue
        timing = str(event.get("before_after_market") or "").lower()
        price_dates = [date.fromisoformat(row["date"]) for row in prices]
        if timing == "aftermarket":
            baseline_index = next(
                (
                    index
                    for index, trading_date in enumerate(price_dates)
                    if trading_date <= event_day
                ),
                None,
            )
            if baseline_index is not None:
                while (
                    baseline_index + 1 < len(price_dates)
                    and price_dates[baseline_index + 1] <= event_day
                ):
                    baseline_index += 1
            start_index = baseline_index + 1 if baseline_index is not None else None
            timing_basis = "after_market_close"
        elif timing == "beforemarket":
            start_index = next(
                (
                    index
                    for index, trading_date in enumerate(price_dates)
                    if trading_date >= event_day
                ),
                None,
            )
            baseline_index = start_index - 1 if start_index is not None else None
            timing_basis = "before_market_open"
        else:
            start_index = next(
                (
                    index
                    for index, trading_date in enumerate(price_dates)
                    if trading_date >= event_day
                ),
                None,
            )
            baseline_index = start_index - 1 if start_index is not None else None
            timing_basis = "date_only_timing_unknown"
        if (
            baseline_index is None
            or start_index is None
            or baseline_index < 0
            or baseline_index >= len(prices)
        ):
            continue

        baseline = prices[baseline_index]["close"]
        if baseline <= 0:
            continue
        returns: dict[str, float | None] = {}
        for horizon, offset in (("first_session", 0), ("5_sessions", 4), ("20_sessions", 19)):
            end_index = start_index + offset
            returns[horizon] = (
                (prices[end_index]["close"] / baseline - 1) * 100
                if end_index < len(prices)
                else None
            )
        actual = _number(event.get("actual"))
        estimate = _number(event.get("estimate"))
        reactions.append(
            {
                "event_date": event_day.isoformat(),
                "source": event.get("source") or event.get("publisher"),
                "event_type": event.get("event_type")
                or ("earnings" if actual is not None or estimate is not None else "news"),
                "title": event.get("title"),
                "url": event.get("url"),
                "source_timestamp": (
                    event.get("published_at")
                    or event.get("updated_at")
                    or event.get("report_date")
                ),
                "data_fetched_at": event.get("fetched_at"),
                "timing_basis": timing_basis,
                "price_basis": basis,
                "actual_eps": actual,
                "estimated_eps": estimate,
                "eps_surprise_pct": (
                    (actual - estimate) / abs(estimate) * 100
                    if actual is not None and estimate not in (None, 0)
                    else None
                ),
                "returns": returns,
                "interpretation": "Observed price changes around the event date are descriptive and do not establish that the event caused them.",
            }
        )
    reactions.sort(key=lambda item: item["event_date"], reverse=True)
    return {
        "events": reactions[: max(1, min(limit, 500))],
        "price_basis": basis,
        "limitations": [
            "Event-study windows are trading-session returns using the previous close as a baseline when event timing is known.",
            "For news with date-only timestamps, after-hours versus before-open timing may be unknown; the first available session is used and marked.",
            "Co-occurrence is descriptive and is not evidence that an event caused a price change.",
        ],
    }


def analyze_historical_performance(
    rows: Sequence[Mapping[str, Any]],
    benchmark_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    prices, basis = _price_series(rows)
    if not prices:
        return {
            "status": "insufficient_data",
            "observations": 0,
            "returns": {},
            "volatility": {},
            "drawdown": {},
            "benchmark_comparison": None,
            "limitations": ["No valid stored closing prices are available."],
        }

    returns: dict[str, float | None] = {}
    for name, sessions in _RETURN_WINDOWS.items():
        returns[name] = (
            (prices[-1]["close"] / prices[-sessions - 1]["close"] - 1) * 100
            if len(prices) > sessions
            else None
        )
    annualized_volatility = _annualized_volatility(prices[-253:])
    drawdown = _drawdown(prices)
    benchmark_comparison = None
    if benchmark_rows:
        benchmark_prices, benchmark_basis = _price_series(benchmark_rows)
        stock_by_date = {row["date"]: row["close"] for row in prices}
        benchmark_by_date = {row["date"]: row["close"] for row in benchmark_prices}
        common_dates = sorted(stock_by_date.keys() & benchmark_by_date.keys())
        aligned_stock = [
            {"date": day, "close": stock_by_date[day]} for day in common_dates
        ]
        aligned_benchmark = [
            {"date": day, "close": benchmark_by_date[day]} for day in common_dates
        ]
        benchmark_comparison = {
            "benchmark_observations": len(common_dates),
            "price_basis": {
                "stock": basis,
                "benchmark": benchmark_basis,
            },
            "relative_returns_percentage_points": {
                name: (
                    _total_return(aligned_stock[-sessions - 1 :])
                    - _total_return(aligned_benchmark[-sessions - 1 :])
                    if len(common_dates) > sessions
                    else None
                )
                for name, sessions in _RETURN_WINDOWS.items()
            },
        }

    return {
        "status": "available",
        "observations": len(prices),
        "first_date": prices[0]["date"],
        "latest_date": prices[-1]["date"],
        "price_basis": basis,
        "returns_pct": returns,
        "annualized_volatility_pct": annualized_volatility,
        "maximum_drawdown": drawdown,
        "benchmark_comparison": benchmark_comparison,
        "limitations": [
            "Returns use provider adjusted_close when every observation has it; otherwise close-only returns exclude cash dividends and may not be corporate-action adjusted.",
            "Adjusted history reflects the provider's current corrections; point-in-time price-data vintages are unavailable.",
            "Return windows require the full requested number of trading-session intervals; shorter histories are reported as unavailable.",
        ],
    }
