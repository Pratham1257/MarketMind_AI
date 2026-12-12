from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from typing import Any, Mapping, Sequence


TIMEFRAMES = {"daily", "weekly", "monthly"}
_PRICE_FIELDS = ("open", "high", "low", "close")


def _mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def _population_stdev(values: Sequence[float]) -> float:
    average = _mean(values)
    return math.sqrt(math.fsum((value - average) ** 2 for value in values) / len(values))


def _sample_stdev(values: Sequence[float]) -> float:
    average = _mean(values)
    return math.sqrt(
        math.fsum((value - average) ** 2 for value in values) / (len(values) - 1)
    )


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _normalize_bars(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    for row in rows:
        try:
            trading_date = date.fromisoformat(str(row["trading_date"])[:10])
        except (KeyError, TypeError, ValueError):
            continue
        prices = {field: _number(row.get(field)) for field in _PRICE_FIELDS}
        volume = _number(row.get("volume"))
        if (
            any(value is None or value <= 0 for value in prices.values())
            or volume is None
            or volume < 0
        ):
            continue
        opening = prices["open"]
        high = prices["high"]
        low = prices["low"]
        close = prices["close"]
        if high is None or low is None or opening is None or close is None:
            continue
        if high < max(opening, close, low) or low > min(opening, close, high):
            continue

        adjusted_close = _number(row.get("adjusted_close"))
        factor = adjusted_close / close if adjusted_close and close else 1.0
        bars.append(
            {
                "date": trading_date.isoformat(),
                "open": opening * factor,
                "high": high * factor,
                "low": low * factor,
                "close": adjusted_close if adjusted_close and adjusted_close > 0 else close,
                "volume": volume,
            }
        )
    bars.sort(key=lambda item: item["date"])
    deduplicated: dict[str, dict[str, Any]] = {
        bar["date"]: bar for bar in bars
    }
    return [deduplicated[key] for key in sorted(deduplicated)]


def _aggregate_bars(
    bars: Sequence[Mapping[str, Any]], timeframe: str
) -> list[dict[str, Any]]:
    if timeframe == "daily":
        return [dict(bar) for bar in bars]
    grouped: dict[tuple[int, int], list[Mapping[str, Any]]] = defaultdict(list)
    for bar in bars:
        trading_date = date.fromisoformat(str(bar["date"]))
        key = (
            (trading_date.isocalendar().year, trading_date.isocalendar().week)
            if timeframe == "weekly"
            else (trading_date.year, trading_date.month)
        )
        grouped[key].append(bar)

    aggregated = []
    for key in sorted(grouped):
        group = grouped[key]
        aggregated.append(
            {
                "date": group[-1]["date"],
                "open": group[0]["open"],
                "high": max(row["high"] for row in group),
                "low": min(row["low"] for row in group),
                "close": group[-1]["close"],
                "volume": sum(row["volume"] for row in group),
            }
        )
    return aggregated


def _sma(values: Sequence[float | None], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    rolling_sum = 0.0
    valid_count = 0
    for index, value in enumerate(values):
        if value is not None:
            rolling_sum += value
            valid_count += 1
        if index >= period:
            old_value = values[index - period]
            if old_value is not None:
                rolling_sum -= old_value
                valid_count -= 1
        if index >= period - 1 and valid_count == period:
            result[index] = rolling_sum / period
    return result


def _ema(values: Sequence[float | None], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    seed_values: list[float] = []
    multiplier = 2 / (period + 1)
    previous: float | None = None
    for index, value in enumerate(values):
        if value is None:
            continue
        if previous is None:
            seed_values.append(value)
            if len(seed_values) == period:
                previous = _mean(seed_values)
                result[index] = previous
            continue
        previous = (value - previous) * multiplier + previous
        result[index] = previous
    return result


def _wilder_average(
    values: Sequence[float | None], period: int
) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    seed_values: list[float] = []
    previous: float | None = None
    for index, value in enumerate(values):
        if value is None:
            continue
        if previous is None:
            seed_values.append(value)
            if len(seed_values) == period:
                previous = _mean(seed_values)
                result[index] = previous
            continue
        previous = ((period - 1) * previous + value) / period
        result[index] = previous
    return result


def _rsi(values: Sequence[float], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return result
    changes = [values[index] - values[index - 1] for index in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    average_gain = _mean(gains[:period])
    average_loss = _mean(losses[:period])

    def rsi_value(gain: float, loss: float) -> float:
        if loss == 0:
            return 100.0 if gain > 0 else 50.0
        if gain == 0:
            return 0.0
        return 100 - 100 / (1 + gain / loss)

    result[period] = rsi_value(average_gain, average_loss)
    for index in range(period + 1, len(values)):
        change_index = index - 1
        average_gain = (
            (average_gain * (period - 1) + gains[change_index]) / period
        )
        average_loss = (
            (average_loss * (period - 1) + losses[change_index]) / period
        )
        result[index] = rsi_value(average_gain, average_loss)
    return result


def _true_ranges(
    bars: Sequence[Mapping[str, Any]],
) -> list[float | None]:
    ranges: list[float | None] = [None] * len(bars)
    for index in range(1, len(bars)):
        ranges[index] = max(
            bars[index]["high"] - bars[index]["low"],
            abs(bars[index]["high"] - bars[index - 1]["close"]),
            abs(bars[index]["low"] - bars[index - 1]["close"]),
        )
    return ranges


def _atr_and_adx(
    bars: Sequence[Mapping[str, Any]], period: int = 14
) -> tuple[list[float | None], list[float | None]]:
    true_ranges = _true_ranges(bars)
    atr = _wilder_average(true_ranges, period)
    positive_dm: list[float | None] = [None] * len(bars)
    negative_dm: list[float | None] = [None] * len(bars)
    for index in range(1, len(bars)):
        upward = bars[index]["high"] - bars[index - 1]["high"]
        downward = bars[index - 1]["low"] - bars[index]["low"]
        positive_dm[index] = upward if upward > downward and upward > 0 else 0.0
        negative_dm[index] = downward if downward > upward and downward > 0 else 0.0

    smooth_positive = _wilder_average(positive_dm, period)
    smooth_negative = _wilder_average(negative_dm, period)
    directional_index: list[float | None] = [None] * len(bars)
    for index, average_range in enumerate(atr):
        if not average_range or average_range <= 0:
            continue
        positive = (smooth_positive[index] or 0.0) / average_range * 100
        negative = (smooth_negative[index] or 0.0) / average_range * 100
        denominator = positive + negative
        if denominator:
            directional_index[index] = abs(positive - negative) / denominator * 100
    return atr, _wilder_average(directional_index, period)


def _stochastic(
    bars: Sequence[Mapping[str, Any]], period: int = 14
) -> tuple[list[float | None], list[float | None]]:
    percent_k: list[float | None] = [None] * len(bars)
    for index in range(period - 1, len(bars)):
        window = bars[index - period + 1 : index + 1]
        highest = max(item["high"] for item in window)
        lowest = min(item["low"] for item in window)
        span = highest - lowest
        percent_k[index] = (
            (bars[index]["close"] - lowest) / span * 100 if span else 50.0
        )
    percent_d = _sma(percent_k, 3)
    return percent_k, percent_d


def _support_resistance(
    bars: Sequence[Mapping[str, Any]], radius: int = 2
) -> dict[str, Any]:
    recent = bars[-180:]
    pivots: list[tuple[str, float, str]] = []
    for index in range(radius, len(recent) - radius):
        current = recent[index]
        window = recent[index - radius : index + radius + 1]
        if current["high"] == max(item["high"] for item in window):
            pivots.append((current["date"], current["high"], "resistance"))
        if current["low"] == min(item["low"] for item in window):
            pivots.append((current["date"], current["low"], "support"))

    def zones(kind: str) -> list[dict[str, Any]]:
        levels = sorted(
            (price, day)
            for day, price, level_kind in pivots
            if level_kind == kind
        )
        clusters: list[list[tuple[float, str]]] = []
        for item in levels:
            if not clusters or abs(
                item[0] - _mean([price for price, _ in clusters[-1]])
            ) / max(item[0], 1e-12) > 0.015:
                clusters.append([item])
            else:
                clusters[-1].append(item)
        return [
            {
                "price": _mean([price for price, _ in cluster]),
                "touches": len(cluster),
                "first_observed": min(day for _, day in cluster),
                "last_observed": max(day for _, day in cluster),
            }
            for cluster in clusters
        ]

    supports = zones("support")
    resistances = zones("resistance")
    latest = bars[-1]
    previous = bars[-2] if len(bars) >= 2 else None
    high_volume = latest.get("relative_volume")
    event = None
    if previous is not None and high_volume is not None and high_volume >= 1.3:
        crossed_resistance = [
            zone for zone in resistances
            if previous["close"] <= zone["price"] and latest["close"] > zone["price"]
        ]
        crossed_support = [
            zone for zone in supports
            if previous["close"] >= zone["price"] and latest["close"] < zone["price"]
        ]
        if crossed_resistance:
            event = {
                "type": "potential_breakout",
                "level": min(zone["price"] for zone in crossed_resistance),
                "volume_confirmed": True,
            }
        elif crossed_support:
            event = {
                "type": "potential_breakdown",
                "level": max(zone["price"] for zone in crossed_support),
                "volume_confirmed": True,
            }
    return {
        "support": sorted(
            (zone for zone in supports if zone["price"] < latest["close"]),
            key=lambda zone: zone["price"],
            reverse=True,
        )[:3],
        "resistance": sorted(
            (zone for zone in resistances if zone["price"] > latest["close"]),
            key=lambda zone: zone["price"],
        )[:3],
        "potential_event": event,
        "method": "Two-bar-confirmed local pivots clustered within 1.5%; a crossing is only flagged with relative volume of at least 1.3.",
    }


def analyze_technicals(
    rows: Sequence[Mapping[str, Any]], timeframe: str = "daily"
) -> dict[str, Any]:
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {sorted(TIMEFRAMES)}")
    daily_bars = _normalize_bars(rows)
    bars = _aggregate_bars(daily_bars, timeframe)
    if not bars:
        return {
            "timeframe": timeframe,
            "observations": 0,
            "latest_date": None,
            "indicators": {},
            "series": [],
            "observations_text": [],
            "limitations": ["No valid OHLCV observations are stored for this company."],
        }

    closes = [float(bar["close"]) for bar in bars]
    volumes = [float(bar["volume"]) for bar in bars]
    sma20 = _sma(closes, 20)
    sma50 = _sma(closes, 50)
    sma200 = _sma(closes, 200)
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    macd = [
        short - long if short is not None and long is not None else None
        for short, long in zip(ema12, ema26)
    ]
    macd_signal = _ema(macd, 9)
    macd_histogram = [
        value - signal if value is not None and signal is not None else None
        for value, signal in zip(macd, macd_signal)
    ]
    bollinger_middle = _sma(closes, 20)
    bollinger_upper: list[float | None] = [None] * len(bars)
    bollinger_lower: list[float | None] = [None] * len(bars)
    for index in range(19, len(bars)):
        window = closes[index - 19 : index + 1]
        middle = _mean(window)
        deviation = _population_stdev(window)
        bollinger_upper[index] = middle + 2 * deviation
        bollinger_lower[index] = middle - 2 * deviation
    rsi14 = _rsi(closes)
    atr14, adx14 = _atr_and_adx(bars)
    stochastic_k, stochastic_d = _stochastic(bars)
    relative_volume: list[float | None] = [None] * len(bars)
    momentum20: list[float | None] = [None] * len(bars)
    volatility20: list[float | None] = [None] * len(bars)
    for index in range(20, len(bars)):
        prior_average = _mean(volumes[index - 20 : index])
        if prior_average > 0:
            relative_volume[index] = volumes[index] / prior_average
        if closes[index - 20] > 0:
            momentum20[index] = (closes[index] / closes[index - 20] - 1) * 100
        returns = [
            closes[position] / closes[position - 1] - 1
            for position in range(index - 19, index + 1)
            if closes[position - 1] > 0
        ]
        if len(returns) >= 2:
            volatility20[index] = _sample_stdev(returns) * math.sqrt(252) * 100

    series = []
    for index, bar in enumerate(bars):
        series.append(
            {
                **bar,
                "sma20": sma20[index],
                "sma50": sma50[index],
                "sma200": sma200[index],
                "ema12": ema12[index],
                "ema26": ema26[index],
                "rsi14": rsi14[index],
                "macd": macd[index],
                "macd_signal": macd_signal[index],
                "macd_histogram": macd_histogram[index],
                "bollinger_upper": bollinger_upper[index],
                "bollinger_middle": bollinger_middle[index],
                "bollinger_lower": bollinger_lower[index],
                "atr14": atr14[index],
                "adx14": adx14[index],
                "stochastic_k": stochastic_k[index],
                "stochastic_d": stochastic_d[index],
                "relative_volume20": relative_volume[index],
                "momentum20_pct": momentum20[index],
                "volatility20_annualized_pct": volatility20[index],
            }
        )
    latest = series[-1]

    if latest["sma20"] and latest["sma50"] and latest["sma200"]:
        if latest["close"] > latest["sma20"] > latest["sma50"] > latest["sma200"]:
            trend = "aligned_uptrend"
        elif latest["close"] < latest["sma20"] < latest["sma50"] < latest["sma200"]:
            trend = "aligned_downtrend"
        else:
            trend = "mixed"
    elif latest["sma20"] and latest["sma50"]:
        trend = (
            "short_and_medium_term_uptrend"
            if latest["close"] > latest["sma20"] > latest["sma50"]
            else "short_and_medium_term_downtrend"
            if latest["close"] < latest["sma20"] < latest["sma50"]
            else "mixed"
        )
    else:
        trend = "insufficient_history"

    observations: list[str] = []
    if latest["adx14"] is not None:
        observations.append(
            "ADX indicates a strong trend (direction comes from price and moving averages)."
            if latest["adx14"] >= 25
            else "ADX indicates a weak or non-trending market."
            if latest["adx14"] < 20
            else "ADX indicates moderate trend strength."
        )
    if latest["rsi14"] is not None:
        observations.append(
            "RSI is in a high-momentum range; this is not a standalone sell signal."
            if latest["rsi14"] >= 70
            else "RSI is in a low-momentum range; this is not a standalone buy signal."
            if latest["rsi14"] <= 30
            else "RSI is between the conventional 30 and 70 reference levels."
        )
    if latest["atr14"] is not None and latest["close"]:
        observations.append(
            f"14-period ATR is {latest['atr14'] / latest['close'] * 100:.2f}% of the adjusted close."
        )
    if latest["macd_histogram"] is not None:
        observations.append(
            "MACD histogram is above zero, indicating the MACD line is above its signal line."
            if latest["macd_histogram"] > 0
            else "MACD histogram is below zero, indicating the MACD line is below its signal line."
            if latest["macd_histogram"] < 0
            else "MACD and its signal line are equal at the latest observation."
        )
    if latest["bollinger_upper"] is not None and latest["bollinger_lower"] is not None:
        if latest["close"] >= latest["bollinger_upper"]:
            observations.append(
                "Adjusted close is at or above the upper Bollinger Band; bands describe recent dispersion, not a reversal guarantee."
            )
        elif latest["close"] <= latest["bollinger_lower"]:
            observations.append(
                "Adjusted close is at or below the lower Bollinger Band; bands describe recent dispersion, not a reversal guarantee."
            )
    if latest["stochastic_k"] is not None:
        observations.append(
            "Stochastic %K is above the conventional 80 reference."
            if latest["stochastic_k"] >= 80
            else "Stochastic %K is below the conventional 20 reference."
            if latest["stochastic_k"] <= 20
            else "Stochastic %K is between the conventional 20 and 80 references."
        )
    if latest["relative_volume20"] is not None:
        observations.append(
            f"Latest volume is {latest['relative_volume20']:.2f} times the mean of the prior 20 bars."
        )
    observations.append(
        "Indicator readings describe historical prices and are not guaranteed trading signals."
    )
    levels = _support_resistance(series)
    if levels["potential_event"]:
        observations.append(
            "A price crossing of a recent pivot zone with elevated volume is a candidate breakout/breakdown, not confirmation of future direction."
        )

    limitations = []
    if len(bars) < 200:
        limitations.append(
            f"SMA-200 and other long lookbacks require more {timeframe} bars."
        )
    limitations.append(
        "Intraday bars are not available in the configured provider pipeline, so intraday VWAP is unavailable."
    )
    return {
        "timeframe": timeframe,
        "observations": len(bars),
        "latest_date": latest["date"],
        "price_basis": "Provider adjusted_close is used when available; OHLC is scaled by the same adjustment factor.",
        "trend": trend,
        "indicators": {
            key: latest[key]
            for key in (
                "close",
                "sma20",
                "sma50",
                "sma200",
                "ema12",
                "ema26",
                "rsi14",
                "macd",
                "macd_signal",
                "macd_histogram",
                "bollinger_upper",
                "bollinger_middle",
                "bollinger_lower",
                "atr14",
                "adx14",
                "stochastic_k",
                "stochastic_d",
                "relative_volume20",
                "momentum20_pct",
                "volatility20_annualized_pct",
            )
        } | {
            "vwap": None,
            "vwap_availability": "Intraday trade/volume bars are not available.",
        },
        "levels": levels,
        "series": series,
        "observations_text": observations,
        "limitations": limitations,
    }
