from __future__ import annotations

import math
from statistics import median
from typing import Any, Mapping, Sequence


_VALUATION_FIELDS = ("pe_ratio", "pb_ratio", "enterprise_value_to_ebitda")


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _peer_benchmarks(
    peers: Sequence[Mapping[str, Any]],
    subject: Mapping[str, Any],
    subject_symbol: str | None,
) -> dict[str, Any]:
    benchmarks: dict[str, Any] = {}
    for field in _VALUATION_FIELDS:
        values = [
            value
            for peer in peers
            if (
                peer.get("symbol") != subject_symbol
                if subject_symbol is not None
                else peer.get("symbol") != subject.get("symbol")
            )
            and (value := _finite(peer.get(field))) is not None
            and value > 0
        ]
        peer_median = median(values) if values else None
        subject_value = _finite(subject.get(field))
        benchmarks[field] = {
            "subject_value": subject_value,
            "sector_peer_median": peer_median,
            "peer_count": len(values),
            "difference_from_peer_median_pct": (
                (subject_value / peer_median - 1) * 100
                if subject_value is not None and peer_median
                else None
            ),
        }
    return benchmarks


def _discounted_cash_flow(
    metrics: Mapping[str, Any],
    assumptions: Mapping[str, Any],
    current_price: float | None,
) -> dict[str, Any]:
    growth = _finite(assumptions.get("annual_fcf_growth"))
    discount_rate = _finite(assumptions.get("discount_rate"))
    terminal_growth = _finite(assumptions.get("terminal_growth_rate"))
    years_value = _finite(assumptions.get("projection_years"))
    if (
        growth is None
        or discount_rate is None
        or terminal_growth is None
        or years_value is None
        or not years_value.is_integer()
        or not 1 <= years_value <= 10
    ):
        raise ValueError(
            "Provide annual_fcf_growth, discount_rate, terminal_growth_rate, "
            "and projection_years from 1 to 10."
        )
    years = int(years_value)
    if not -0.5 <= growth <= 1 or not 0 < discount_rate <= 1:
        raise ValueError("Growth and discount-rate assumptions are outside supported bounds.")
    if not -0.05 <= terminal_growth <= 0.1 or terminal_growth >= discount_rate:
        raise ValueError(
            "terminal_growth_rate must be between -5% and 10% and below discount_rate."
        )

    free_cash_flow = _finite(metrics.get("free_cash_flow"))
    if free_cash_flow is None or free_cash_flow <= 0:
        return {
            "status": "unavailable",
            "reason": "A positive reported free cash flow is required for this model.",
        }

    projected_cash_flows = [
        free_cash_flow * (1 + growth) ** year for year in range(1, years + 1)
    ]
    present_value_explicit = sum(
        cash_flow / (1 + discount_rate) ** year
        for year, cash_flow in enumerate(projected_cash_flows, start=1)
    )
    terminal_value = (
        projected_cash_flows[-1] * (1 + terminal_growth)
        / (discount_rate - terminal_growth)
    )
    present_value_terminal = terminal_value / (1 + discount_rate) ** years
    enterprise_value = present_value_explicit + present_value_terminal
    debt = _finite(metrics.get("debt"))
    cash = _finite(metrics.get("cash"))
    net_debt = debt - cash if debt is not None and cash is not None else None
    equity_value = enterprise_value - net_debt if net_debt is not None else None
    shareholding = metrics.get("shareholding_data")
    shares = None
    if isinstance(shareholding, Mapping):
        shares = _finite(
            shareholding.get("sharesoutstanding")
            or shareholding.get("sharesoutstandingraw")
            or shareholding.get("sharesoutstandingbasic")
        )
    per_share_value = (
        equity_value / shares
        if equity_value is not None and shares is not None and shares > 0
        else None
    )
    price = _finite(current_price)
    return {
        "status": "available",
        "assumptions": {
            "annual_fcf_growth": growth,
            "discount_rate": discount_rate,
            "terminal_growth_rate": terminal_growth,
            "projection_years": years,
        },
        "projected_free_cash_flows": projected_cash_flows,
        "present_value_explicit_period": present_value_explicit,
        "terminal_value": terminal_value,
        "present_value_terminal_value": present_value_terminal,
        "enterprise_value": enterprise_value,
        "net_debt": net_debt,
        "equity_value": equity_value,
        "shares_outstanding": shares,
        "implied_value_per_share": per_share_value,
        "current_price": price,
        "implied_upside_pct": (
            (per_share_value / price - 1) * 100
            if per_share_value is not None and price is not None and price > 0
            else None
        ),
        "formula": "PV of explicit projected free cash flows plus discounted Gordon-growth terminal value; equity value subtracts net debt.",
        "limitations": [
            "The output is a mechanical scenario from user-supplied assumptions, not a forecast or investment recommendation.",
            "A per-share result requires provider-supplied shares outstanding, debt, and cash; otherwise the relevant value is unavailable.",
        ],
    }


def analyze_valuation(
    metrics: Mapping[str, Any],
    peers: Sequence[Mapping[str, Any]] = (),
    assumptions: Mapping[str, Any] | None = None,
    current_price: float | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    peer_comparison = _peer_benchmarks(peers, metrics, symbol)
    dcf = (
        _discounted_cash_flow(metrics, assumptions, current_price)
        if assumptions is not None
        else {
            "status": "not_requested",
            "reason": "Provide explicit assumptions to calculate a discounted cash-flow scenario.",
        }
    )
    considerations = [
        "A low P/E or P/B multiple is not, by itself, evidence of undervaluation.",
        "Peer medians are descriptive and depend on the sector peers and reported periods supplied.",
        "A company may be financially strong but expensive, or financially weak but optically cheap.",
    ]
    return {
        "multiples": {
            field: _finite(metrics.get(field)) for field in _VALUATION_FIELDS
        },
        "sector_peer_comparison": peer_comparison,
        "dcf_scenario": dcf,
        "considerations": considerations,
        "limitations": [
            "Historical multiple time series require multiple provider snapshots; no missing snapshot is interpolated.",
            "Peer comparisons are meaningful only for companies with comparable business models, accounting and fiscal periods.",
        ],
    }
