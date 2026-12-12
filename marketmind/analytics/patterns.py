from __future__ import annotations

from itertools import combinations
from statistics import mean
from typing import Any, Mapping, Sequence

from marketmind.analytics.technical import _normalize_bars


def _candle(bar: Mapping[str, Any]) -> dict[str, float]:
    opening = float(bar["open"])
    close = float(bar["close"])
    high = float(bar["high"])
    low = float(bar["low"])
    span = max(high - low, 1e-12)
    body = abs(close - opening)
    return {
        "body": body,
        "range": span,
        "upper": high - max(opening, close),
        "lower": min(opening, close) - low,
        "body_top": max(opening, close),
        "body_bottom": min(opening, close),
        "midpoint": (opening + close) / 2,
    }


def _confirmation_index(
    bars: Sequence[Mapping[str, Any]],
    formation_start: int,
    formation_end: int,
    direction: str,
) -> int | None:
    if direction == "neutral":
        return None
    formation = bars[formation_start : formation_end + 1]
    formation_high = max(bar["high"] for bar in formation)
    formation_low = min(bar["low"] for bar in formation)
    for index in range(formation_end + 1, len(bars)):
        if direction == "bullish" and bars[index]["close"] > formation_high:
            return index
        if direction == "bearish" and bars[index]["close"] < formation_low:
            return index
    return None


def detect_candlestick_patterns(
    rows: Sequence[Mapping[str, Any]], limit: int = 100
) -> list[dict[str, Any]]:
    bars = _normalize_bars(rows)
    patterns: list[dict[str, Any]] = []

    def add(
        name: str,
        direction: str,
        start: int,
        end: int,
        evidence: str,
    ) -> None:
        confirmation = _confirmation_index(bars, start, end, direction)
        patterns.append(
            {
                "name": name,
                "direction": direction,
                "pattern_date": bars[end]["date"],
                "status": "confirmed" if confirmation is not None else "potential",
                "confirmed_date": (
                    bars[confirmation]["date"] if confirmation is not None else None
                ),
                "evidence": evidence,
                "formation_start": bars[start]["date"],
                "method": "Rule-based candle proportions; confirmation requires a later close beyond the formation range.",
            }
        )

    candles = [_candle(bar) for bar in bars]
    for index, (bar, candle) in enumerate(zip(bars, candles)):
        if candle["body"] <= candle["range"] * 0.1:
            add("doji", "neutral", index, index, "Real body is at most 10% of the candle range.")
        if index < 3:
            continue

        prior_close = bars[index - 3]["close"]
        current_close = bar["close"]
        prior_down = current_close < prior_close
        prior_up = current_close > prior_close
        if (
            prior_down
            and candle["lower"] >= max(candle["body"] * 2, candle["range"] * 0.4)
            and candle["upper"] <= candle["range"] * 0.15
            and candle["body_bottom"] >= bar["low"] + candle["range"] * 0.6
        ):
            add("hammer", "bullish", index, index, "After a three-bar decline, lower shadow is at least twice the body and upper shadow is small.")
        if (
            prior_down
            and candle["upper"] >= max(candle["body"] * 2, candle["range"] * 0.4)
            and candle["lower"] <= candle["range"] * 0.15
            and candle["body_bottom"] <= bar["low"] + candle["range"] * 0.4
        ):
            add("inverted_hammer", "bullish", index, index, "After a three-bar decline, upper shadow is at least twice the body and lower shadow is small.")
        if (
            prior_up
            and candle["upper"] >= max(candle["body"] * 2, candle["range"] * 0.4)
            and candle["lower"] <= candle["range"] * 0.15
            and candle["body_top"] <= bar["low"] + candle["range"] * 0.4
        ):
            add("shooting_star", "bearish", index, index, "After a three-bar rise, upper shadow is at least twice the body and lower shadow is small.")

        previous_bar = bars[index - 1]
        if (
            previous_bar["close"] < previous_bar["open"]
            and bar["close"] > bar["open"]
            and bar["open"] <= previous_bar["close"]
            and bar["close"] >= previous_bar["open"]
            and prior_down
        ):
            add("bullish_engulfing", "bullish", index - 1, index, "The bullish body engulfs the preceding bearish body in a short-term decline.")
        if (
            previous_bar["close"] > previous_bar["open"]
            and bar["close"] < bar["open"]
            and bar["open"] >= previous_bar["close"]
            and bar["close"] <= previous_bar["open"]
            and prior_up
        ):
            add("bearish_engulfing", "bearish", index - 1, index, "The bearish body engulfs the preceding bullish body in a short-term rise.")

        if index >= 2:
            first = bars[index - 2]
            middle = candles[index - 1]
            first_candle = candles[index - 2]
            if (
                first["close"] < first["open"]
                and first_candle["body"] >= first_candle["range"] * 0.5
                and middle["body"] <= middle["range"] * 0.3
                and bar["close"] > bar["open"]
                and bar["close"] >= first_candle["midpoint"]
            ):
                add("morning_star", "bullish", index - 2, index, "A long bearish candle, small indecision candle, and bullish close into the first candle's body.")
            if (
                first["close"] > first["open"]
                and first_candle["body"] >= first_candle["range"] * 0.5
                and middle["body"] <= middle["range"] * 0.3
                and bar["close"] < bar["open"]
                and bar["close"] <= first_candle["midpoint"]
            ):
                add("evening_star", "bearish", index - 2, index, "A long bullish candle, small indecision candle, and bearish close into the first candle's body.")

        if index >= 2:
            trio = bars[index - 2 : index + 1]
            trio_candles = candles[index - 2 : index + 1]
            bullish_soldiers = (
                all(item["close"] > item["open"] for item in trio)
                and trio[0]["close"] < trio[1]["close"] < trio[2]["close"]
                and all(
                    item["body"] >= item["range"] * 0.55
                    for item in trio_candles
                )
                and trio[1]["open"] <= trio_candles[0]["body_top"]
                and trio[1]["open"] >= trio_candles[0]["body_bottom"]
                and trio[2]["open"] <= trio_candles[1]["body_top"]
                and trio[2]["open"] >= trio_candles[1]["body_bottom"]
            )
            bearish_crows = (
                all(item["close"] < item["open"] for item in trio)
                and trio[0]["close"] > trio[1]["close"] > trio[2]["close"]
                and all(
                    item["body"] >= item["range"] * 0.55
                    for item in trio_candles
                )
                and trio[1]["open"] <= trio_candles[0]["body_top"]
                and trio[1]["open"] >= trio_candles[0]["body_bottom"]
                and trio[2]["open"] <= trio_candles[1]["body_top"]
                and trio[2]["open"] >= trio_candles[1]["body_bottom"]
            )
            if bullish_soldiers:
                add("three_white_soldiers", "bullish", index - 2, index, "Three consecutive large bullish bodies with rising closes and opens within the prior bodies.")
            if bearish_crows:
                add("three_black_crows", "bearish", index - 2, index, "Three consecutive large bearish bodies with falling closes and opens within the prior bodies.")
    patterns.sort(key=lambda item: (item["pattern_date"], item["name"]))
    return patterns[-max(1, min(limit, 500)) :]


def _pivots(
    bars: Sequence[Mapping[str, Any]], radius: int = 2
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    highs: list[dict[str, Any]] = []
    lows: list[dict[str, Any]] = []
    for index in range(radius, len(bars) - radius):
        window = bars[index - radius : index + radius + 1]
        if bars[index]["high"] == max(item["high"] for item in window):
            highs.append(
                {"index": index, "date": bars[index]["date"], "price": bars[index]["high"]}
            )
        if bars[index]["low"] == min(item["low"] for item in window):
            lows.append(
                {"index": index, "date": bars[index]["date"], "price": bars[index]["low"]}
            )
    return highs, lows


def _break_after(
    bars: Sequence[Mapping[str, Any]],
    start_index: int,
    level: float,
    direction: str,
) -> int | None:
    for index in range(start_index + 1, len(bars)):
        if direction == "bullish" and bars[index]["close"] > level:
            return index
        if direction == "bearish" and bars[index]["close"] < level:
            return index
    return None


def _candidate(
    name: str,
    direction: str,
    formation_index: int,
    bars: Sequence[Mapping[str, Any]],
    evidence: str,
    confirmation_index: int | None = None,
    observable_index: int | None = None,
) -> dict[str, Any]:
    known_index = formation_index if observable_index is None else observable_index
    return {
        "name": name,
        "direction": direction,
        "pattern_date": bars[formation_index]["date"],
        "observable_date": bars[known_index]["date"],
        "status": "confirmed" if confirmation_index is not None else "potential",
        "confirmed_date": (
            bars[confirmation_index]["date"] if confirmation_index is not None else None
        ),
        "evidence": evidence,
        "method": "Heuristic based on confirmed local pivots; future prices are not used to date the formation.",
    }


def detect_chart_patterns(
    rows: Sequence[Mapping[str, Any]], limit: int = 50
) -> list[dict[str, Any]]:
    bars = _normalize_bars(rows)
    if len(bars) < 15:
        return []
    highs, lows = _pivots(bars)
    patterns: list[dict[str, Any]] = []
    recent_start = max(0, len(bars) - 180)
    recent_highs = [item for item in highs if item["index"] >= recent_start]
    recent_lows = [item for item in lows if item["index"] >= recent_start]

    double_top: tuple[dict[str, Any], dict[str, Any]] | None = None
    for left, right in reversed(list(combinations(recent_highs, 2))):
        distance = right["index"] - left["index"]
        if not 8 <= distance <= 100:
            continue
        if abs(left["price"] - right["price"]) / mean((left["price"], right["price"])) <= 0.03:
            double_top = (left, right)
            break
    if double_top:
        first, second = double_top
        intervening = [
            item["price"]
            for item in lows
            if first["index"] < item["index"] < second["index"]
        ]
        if intervening:
            neckline = min(intervening)
            confirmation = _break_after(
                bars, second["index"] + 1, neckline, "bearish"
            )
            patterns.append(
                _candidate(
                    "double_top",
                    "bearish",
                    second["index"],
                    bars,
                    f"Two confirmed swing highs are within 3%; neckline at {neckline:.4f}.",
                    confirmation,
                    min(second["index"] + 2, len(bars) - 1),
                )
            )

    double_bottom: tuple[dict[str, Any], dict[str, Any]] | None = None
    for left, right in reversed(list(combinations(recent_lows, 2))):
        distance = right["index"] - left["index"]
        if not 8 <= distance <= 100:
            continue
        if abs(left["price"] - right["price"]) / mean((left["price"], right["price"])) <= 0.03:
            double_bottom = (left, right)
            break
    if double_bottom:
        first, second = double_bottom
        intervening = [
            item["price"]
            for item in highs
            if first["index"] < item["index"] < second["index"]
        ]
        if intervening:
            neckline = max(intervening)
            confirmation = _break_after(
                bars, second["index"] + 1, neckline, "bullish"
            )
            patterns.append(
                _candidate(
                    "double_bottom",
                    "bullish",
                    second["index"],
                    bars,
                    f"Two confirmed swing lows are within 3%; neckline at {neckline:.4f}.",
                    confirmation,
                    min(second["index"] + 2, len(bars) - 1),
                )
            )

    for group, direction, name in (
        (recent_highs, "bearish", "head_and_shoulders"),
        (recent_lows, "bullish", "inverse_head_and_shoulders"),
    ):
        for first, head, right in reversed(list(combinations(group, 3))):
            if not 8 <= right["index"] - first["index"] <= 120:
                continue
            left_value, head_value, right_value = (
                first["price"],
                head["price"],
                right["price"],
            )
            if direction == "bearish":
                head_prominent = head_value >= max(left_value, right_value) * 1.03
            else:
                head_prominent = head_value <= min(left_value, right_value) * 0.97
            shoulders_aligned = (
                abs(left_value - right_value) / mean((left_value, right_value)) <= 0.04
            )
            if not head_prominent or not shoulders_aligned:
                continue
            neckline_points = [
                item["price"]
                for item in (lows if direction == "bearish" else highs)
                if first["index"] < item["index"] < right["index"]
            ]
            if len(neckline_points) < 2:
                continue
            neckline = mean(neckline_points[-2:])
            confirmation = _break_after(
                bars, right["index"] + 1, neckline, direction
            )
            patterns.append(
                _candidate(
                    name,
                    direction,
                    right["index"],
                    bars,
                    f"Three confirmed pivots meet 3% head prominence and 4% shoulder tolerance; neckline near {neckline:.4f}.",
                    confirmation,
                    min(right["index"] + 2, len(bars) - 1),
                )
            )
            break

    if len(recent_highs) >= 3 and len(recent_lows) >= 3:
        top_points = recent_highs[-3:]
        bottom_points = recent_lows[-3:]
        top_change = (top_points[-1]["price"] - top_points[0]["price"]) / top_points[0]["price"]
        bottom_change = (
            bottom_points[-1]["price"] - bottom_points[0]["price"]
        ) / bottom_points[0]["price"]
        if abs(top_change) <= 0.02 and bottom_change >= 0.02:
            triangle = ("ascending_triangle", "bullish", top_points[-1]["price"])
        elif abs(bottom_change) <= 0.02 and top_change <= -0.02:
            triangle = ("descending_triangle", "bearish", bottom_points[-1]["price"])
        elif top_change <= -0.02 and bottom_change >= 0.02:
            triangle = (
                "symmetrical_triangle",
                "neutral",
                mean((top_points[-1]["price"], bottom_points[-1]["price"])),
            )
        else:
            triangle = None
        if triangle:
            name, direction, boundary = triangle
            confirmation = None
            if direction != "neutral":
                confirmation = _break_after(
                    bars,
                    max(top_points[-1]["index"], bottom_points[-1]["index"]) + 1,
                    boundary, direction,
                )
            patterns.append(
                _candidate(
                    name,
                    direction,
                    min(top_points[0]["index"], bottom_points[0]["index"]),
                    bars,
                    "Three confirmed highs and lows show converging or one-sided boundaries using a 2% slope tolerance.",
                    confirmation,
                    min(
                        max(top_points[-1]["index"], bottom_points[-1]["index"]) + 2,
                        len(bars) - 1,
                    ),
                )
            )

    if len(bars) >= 25:
        prior = bars[-21:-1]
        prior_range = max(item["high"] for item in prior) - min(
            item["low"] for item in prior
        )
        prior_mid = mean(item["close"] for item in prior)
        if prior_mid > 0 and prior_range / prior_mid <= 0.08:
            current = bars[-1]
            volume_average = mean(item["volume"] for item in prior)
            elevated_volume = volume_average > 0 and current["volume"] / volume_average >= 1.3
            if current["close"] > max(item["high"] for item in prior) and elevated_volume:
                patterns.append(
                    _candidate(
                        "consolidation_breakout",
                        "bullish",
                        len(bars) - 2,
                        bars,
                        "The prior 20-bar range was at most 8% of its mean close; the latest close cleared it with relative volume of at least 1.3.",
                        len(bars) - 1,
                        len(bars) - 1,
                    )
                )
            elif current["close"] < min(item["low"] for item in prior) and elevated_volume:
                patterns.append(
                    _candidate(
                        "consolidation_breakdown",
                        "bearish",
                        len(bars) - 2,
                        bars,
                        "The prior 20-bar range was at most 8% of its mean close; the latest close fell below it with relative volume of at least 1.3.",
                        len(bars) - 1,
                        len(bars) - 1,
                    )
                )
            else:
                patterns.append(
                    _candidate(
                        "consolidation_zone",
                        "neutral",
                        len(bars) - 21,
                        bars,
                        "The prior 20-bar range was at most 8% of its mean close; a directional break has not met the confirmation rule.",
                        None,
                        len(bars) - 1,
                    )
                )

    if len(bars) >= 26:
        impulse = bars[-26:-11]
        consolidation = bars[-11:-1]
        impulse_change = impulse[-1]["close"] / impulse[0]["close"] - 1
        consolidation_mid = mean(item["close"] for item in consolidation)
        consolidation_width = (
            max(item["high"] for item in consolidation)
            - min(item["low"] for item in consolidation)
        ) / consolidation_mid
        first_half = consolidation[: len(consolidation) // 2]
        second_half = consolidation[len(consolidation) // 2 :]
        top_change = (
            max(item["high"] for item in second_half)
            / max(item["high"] for item in first_half)
            - 1
        )
        bottom_change = (
            min(item["low"] for item in second_half)
            / min(item["low"] for item in first_half)
            - 1
        )
        direction = "bullish" if impulse_change >= 0.08 else (
            "bearish" if impulse_change <= -0.08 else None
        )
        if direction and consolidation_width <= 0.12:
            pennant = top_change <= -0.01 and bottom_change >= 0.01
            parallel = abs(top_change - bottom_change) <= 0.04
            name = (
                "bullish_pennant"
                if direction == "bullish" and pennant
                else "bearish_pennant"
                if direction == "bearish" and pennant
                else "bullish_flag"
                if direction == "bullish" and parallel
                else "bearish_flag"
                if direction == "bearish" and parallel
                else None
            )
            if name:
                previous_range_high = max(item["high"] for item in consolidation)
                previous_range_low = min(item["low"] for item in consolidation)
                volume_average = mean(item["volume"] for item in bars[-21:-1])
                latest = bars[-1]
                volume_ok = (
                    volume_average > 0
                    and latest["volume"] / volume_average >= 1.3
                )
                breakout = (
                    latest["close"] > previous_range_high
                    if direction == "bullish"
                    else latest["close"] < previous_range_low
                )
                confirmation = (
                    len(bars) - 1 if breakout and volume_ok else None
                )
                patterns.append(
                    _candidate(
                        name,
                        direction,
                        len(bars) - 2,
                        bars,
                        f"A {abs(impulse_change) * 100:.1f}% preceding impulse is followed by a contracting 10-bar range; confirmation requires a close beyond the range with relative volume of at least 1.3.",
                        confirmation,
                        len(bars) - 1,
                    )
                )

    patterns.sort(key=lambda item: (item["pattern_date"], item["name"]))
    return patterns[-max(1, min(limit, 200)) :]


def analyze_patterns(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "candlesticks": detect_candlestick_patterns(rows),
        "chart_structures": detect_chart_patterns(rows),
        "limitations": [
            "Pattern names are rule-based candidates, not reliable forecasts or trade instructions.",
            "A pattern's formation date is separate from its later confirmation date; retrospective confirmation must not be treated as information available on the formation date.",
            "Flags and pennants are heuristic structures and may be absent when price history is short or incomplete.",
        ],
    }
