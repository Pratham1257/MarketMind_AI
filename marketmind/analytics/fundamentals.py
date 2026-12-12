from __future__ import annotations

import math
import re
from calendar import monthrange
from datetime import date
from typing import Any, Mapping, Sequence


_INCOME_FIELDS = {
    "revenue": ("totalRevenue", "revenue", "operatingRevenue"),
    "net_income": (
        "netIncome",
        "netIncomeCommonStockholders",
        "netIncomeFromContinuingOperations",
    ),
    "operating_income": ("operatingIncome", "ebit", "operatingIncomeLoss"),
    "ebitda": ("ebitda", "normalizedEBITDA"),
    "eps": ("dilutedEPS", "dilutedEps", "eps", "basicEPS", "basicEps"),
    "gross_profit": ("grossProfit",),
}
_BALANCE_FIELDS = {
    "assets": ("totalAssets",),
    "liabilities": ("totalLiab", "totalLiabilities"),
    "equity": (
        "totalStockholderEquity",
        "totalStockholdersEquity",
        "totalEquity",
        "shareholdersEquity",
    ),
    "debt": (
        "shortLongTermDebtTotal",
        "totalDebt",
        "longTermDebtAndCapitalLeaseObligation",
    ),
    "cash": ("cashAndCashEquivalents", "cashAndShortTermInvestments", "cash"),
    "current_assets": ("totalCurrentAssets",),
    "current_liabilities": ("totalCurrentLiabilities",),
}
_CASH_FLOW_FIELDS = {
    "operating_cash_flow": (
        "totalCashFromOperatingActivities",
        "operatingCashFlow",
        "cashFlowFromContinuingOperatingActivities",
    ),
    "capital_expenditure": (
        "capitalExpenditures",
        "capitalExpenditure",
        "purchaseOfPropertyPlantAndEquipment",
    ),
}
_BANKING_SECTORS = ("bank", "financial", "insurance")
_BANKING_FIELDS = {
    "gross_npa_ratio": ("grossNpaRatio", "grossNPA", "grossNonPerformingAssets"),
    "net_npa_ratio": ("netNpaRatio", "netNPA", "netNonPerformingAssets"),
    "net_interest_margin": ("netInterestMargin", "nim"),
    "capital_adequacy_ratio": ("capitalAdequacyRatio", "capitalAdequacy", "car"),
}


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        text = str(value).replace(",", "").strip()
        if text.endswith("%"):
            text = text[:-1]
        result = float(text)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _flatten(data: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if isinstance(data, Mapping):
        for key, value in data.items():
            result[_normalize_key(str(key))] = value
            if isinstance(value, Mapping):
                result.update(_flatten(value))
    return result


def _pick(data: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    values = _flatten(data)
    for key in keys:
        value = _number(values.get(_normalize_key(key)))
        if value is not None:
            return value
    return None


def _percentage(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / abs(denominator) * 100


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def _growth(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return (current - previous) / abs(previous) * 100


def _period_fields(
    statements: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in statements:
        period_end = str(row.get("period_end") or "")[:10]
        period_type = str(row.get("period_type") or "")
        statement_type = str(row.get("statement_type") or "")
        if period_type not in {"annual", "quarterly"}:
            continue
        try:
            date.fromisoformat(period_end)
        except ValueError:
            continue
        if statement_type not in {"income", "balance_sheet", "cash_flow"}:
            continue
        key = (period_type, period_end)
        period = grouped.setdefault(
            key,
            {
                "period_end": period_end,
                "period_type": period_type,
                "currency": row.get("currency"),
                "income": {},
                "balance_sheet": {},
                "cash_flow": {},
            },
        )
        data = row.get("data")
        if isinstance(data, Mapping):
            period[statement_type] = dict(data)

    periods: list[dict[str, Any]] = []
    for period in grouped.values():
        income = period["income"]
        balance = period["balance_sheet"]
        cash_flow = period["cash_flow"]
        fields = {
            "period_end": period["period_end"],
            "period_type": period["period_type"],
            "currency": period["currency"],
        }
        fields.update(
            {name: _pick(income, keys) for name, keys in _INCOME_FIELDS.items()}
        )
        fields.update(
            {name: _pick(balance, keys) for name, keys in _BALANCE_FIELDS.items()}
        )
        fields.update(
            {
                name: _pick(cash_flow, keys)
                for name, keys in _CASH_FLOW_FIELDS.items()
            }
        )
        capital_employed = None
        if fields["assets"] is not None and fields["current_liabilities"] is not None:
            capital_employed = fields["assets"] - fields["current_liabilities"]
        elif fields["equity"] is not None and fields["debt"] is not None:
            capital_employed = fields["equity"] + fields["debt"]
        fields["capital_employed"] = capital_employed
        capex = fields["capital_expenditure"]
        fields["free_cash_flow"] = (
            fields["operating_cash_flow"] - abs(capex)
            if fields["operating_cash_flow"] is not None and capex is not None
            else None
        )
        fields["net_margin_pct"] = _percentage(
            fields["net_income"], fields["revenue"]
        )
        fields["operating_margin_pct"] = _percentage(
            fields["operating_income"], fields["revenue"]
        )
        fields["debt_to_equity"] = _ratio(fields["debt"], fields["equity"])
        fields["current_ratio"] = _ratio(
            fields["current_assets"], fields["current_liabilities"]
        )
        periods.append(fields)
    return sorted(periods, key=lambda row: (row["period_end"], row["period_type"]))


def _comparable_period(
    period: Mapping[str, Any], periods: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    current_date = date.fromisoformat(str(period["period_end"]))
    candidates: list[Mapping[str, Any]] = []
    for item in periods:
        if item["period_type"] != period["period_type"]:
            continue
        previous_date = date.fromisoformat(str(item["period_end"]))
        if previous_date.year != current_date.year - 1:
            continue
        if abs(previous_date.month - current_date.month) > 1:
            continue
        candidates.append(item)
    if not candidates:
        return None
    target_date = date(
        current_date.year - 1,
        current_date.month,
        min(
            current_date.day,
            monthrange(current_date.year - 1, current_date.month)[1],
        ),
    )
    candidates = [
        (abs((date.fromisoformat(str(item["period_end"])) - target_date).days), item)
        for item in candidates
    ]
    distance, comparable = min(candidates, key=lambda item: item[0])
    return comparable if distance <= 45 else None


def _previous_period(
    period: Mapping[str, Any], periods: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    earlier = [
        item
        for item in periods
        if item["period_type"] == period["period_type"]
        and item["period_end"] < period["period_end"]
    ]
    return max(earlier, key=lambda item: item["period_end"]) if earlier else None


def _trend(values: Sequence[float | None]) -> str:
    available = [value for value in values if value is not None]
    if len(available) < 2:
        return "insufficient_data"
    if available[-1] > available[-2]:
        return "improving"
    if available[-1] < available[-2]:
        return "deteriorating"
    return "unchanged"


def analyze_fundamentals(
    snapshots: Sequence[Mapping[str, Any]],
    statements: Sequence[Mapping[str, Any]],
    sector: str | None = None,
) -> dict[str, Any]:
    periods = _period_fields(statements)
    period_groups = {
        period_type: [row for row in periods if row["period_type"] == period_type]
        for period_type in ("annual", "quarterly")
    }
    for group in period_groups.values():
        for row in group:
            comparable = _comparable_period(row, group)
            row["revenue_yoy_pct"] = _growth(
                row["revenue"], comparable["revenue"] if comparable else None
            )
            row["net_income_yoy_pct"] = _growth(
                row["net_income"], comparable["net_income"] if comparable else None
            )
            row["eps_yoy_pct"] = _growth(
                row["eps"], comparable["eps"] if comparable else None
            )

        for row in group:
            prior_balance = _previous_period(row, group)
            current_equity = row["equity"]
            previous_equity = prior_balance["equity"] if prior_balance else None
            average_equity = (
                (current_equity + previous_equity) / 2
                if current_equity is not None and previous_equity is not None
                else current_equity
            )
            row["roe_pct"] = _percentage(row["net_income"], average_equity)
            current_capital = row["capital_employed"]
            previous_capital = (
                prior_balance["capital_employed"] if prior_balance else None
            )
            average_capital = (
                (current_capital + previous_capital) / 2
                if current_capital is not None and previous_capital is not None
                else current_capital
            )
            row["roce_pct"] = _percentage(
                row["operating_income"], average_capital
            )

    latest_snapshot = max(
        snapshots,
        key=lambda item: str(item.get("as_of_date") or ""),
        default={},
    )
    snapshot_data = latest_snapshot.get("data")
    snapshot_metrics = _flatten(snapshot_data)
    statement_metrics: dict[str, Any] = {}
    for row in sorted(statements, key=lambda item: str(item.get("period_end") or "")):
        statement_metrics.update(_flatten(row.get("data")))
    all_raw = {**snapshot_metrics, **statement_metrics}

    def raw_metric(keys: Sequence[str]) -> float | None:
        return _pick(all_raw, keys)

    latest_annual = next(
        (row for row in reversed(period_groups["annual"]) if row["revenue"] is not None),
        None,
    )
    latest_quarterly = next(
        (
            row
            for row in reversed(period_groups["quarterly"])
            if row["revenue"] is not None
        ),
        None,
    )
    latest_period = latest_quarterly or latest_annual
    earnings_series = [
        row
        for row in periods
        if row["period_type"] == (latest_period["period_type"] if latest_period else "")
    ]

    sector_name = (sector or latest_snapshot.get("sector") or "").strip()
    is_financial_sector = any(
        word in sector_name.lower() for word in _BANKING_SECTORS
    )
    sector_metrics = (
        {
            key: raw_metric(keys)
            for key, keys in _BANKING_FIELDS.items()
        }
        if is_financial_sector
        else {}
    )

    improving = sum(
        latest_period is not None
        and latest_period.get(field) is not None
        and latest_period[field] > 0
        for field in ("revenue_yoy_pct", "net_income_yoy_pct")
    )
    declining = sum(
        latest_period is not None
        and latest_period.get(field) is not None
        and latest_period[field] < 0
        for field in ("revenue_yoy_pct", "net_income_yoy_pct")
    )
    condition = (
        "improving"
        if improving == 2 and declining == 0
        else "deteriorating"
        if declining == 2 and improving == 0
        else "mixed"
        if improving or declining
        else "insufficient_data"
    )

    risk_flags: list[str] = []
    if latest_period:
        debt_to_equity = latest_period["debt_to_equity"]
        if debt_to_equity is not None and debt_to_equity > 2:
            risk_flags.append(
                "Reported debt is more than twice reported equity; interpret against the company's sector and accounting structure."
            )
        if latest_period["net_income"] is not None and latest_period["net_income"] < 0:
            risk_flags.append("Latest comparable reported net income is negative.")
        if (
            latest_period["operating_cash_flow"] is not None
            and latest_period["operating_cash_flow"] < 0
        ):
            risk_flags.append("Latest reported operating cash flow is negative.")
    if is_financial_sector and any(value is None for value in sector_metrics.values()):
        risk_flags.append(
            "At least one banking/financial-sector metric (NPA, NIM, capital adequacy) was not supplied by the provider."
        )

    metrics = {
        "as_of_date": latest_snapshot.get("as_of_date"),
        "sector": sector_name or None,
        "industry": latest_snapshot.get("industry"),
        "market_cap": latest_snapshot.get("market_cap"),
        "pe_ratio": latest_snapshot.get("pe_ratio"),
        "pb_ratio": latest_snapshot.get("pb_ratio"),
        "eps": (
            latest_period.get("eps")
            if latest_period and latest_period.get("eps") is not None
            else latest_snapshot.get("eps")
        ),
        "dividend_yield_pct": raw_metric(
            ("dividendYield", "dividendYieldPercentage", "forwardAnnualDividendYield")
        ),
        "enterprise_value_to_ebitda": raw_metric(
            ("enterpriseValueEbitda", "enterpriseToEbitda", "evToEbitda")
        ),
        "roe_pct": (
            latest_period.get("roe_pct")
            if latest_period and latest_period.get("roe_pct") is not None
            else raw_metric(("returnOnEquity", "roe"))
        ),
        "roce_pct": (
            latest_period.get("roce_pct")
            if latest_period and latest_period.get("roce_pct") is not None
            else raw_metric(("returnOnCapitalEmployed", "roce"))
        ),
        "revenue": latest_period.get("revenue") if latest_period else latest_snapshot.get("revenue"),
        "net_income": latest_period.get("net_income") if latest_period else latest_snapshot.get("net_income"),
        "free_cash_flow": latest_period.get("free_cash_flow") if latest_period else None,
        "debt_to_equity": latest_period.get("debt_to_equity") if latest_period else None,
        "total_assets": latest_period.get("assets") if latest_period else None,
        "total_liabilities": latest_period.get("liabilities") if latest_period else None,
        "equity": latest_period.get("equity") if latest_period else None,
        "net_margin_pct": latest_period.get("net_margin_pct") if latest_period else None,
        "operating_margin_pct": latest_period.get("operating_margin_pct") if latest_period else None,
        "ebitda": latest_period.get("ebitda") if latest_period else None,
        "gross_profit": latest_period.get("gross_profit") if latest_period else None,
        "assets_current_ratio": latest_period.get("current_ratio") if latest_period else None,
    }
    if latest_period:
        metrics["revenue_yoy_pct"] = latest_period.get("revenue_yoy_pct")
        metrics["net_income_yoy_pct"] = latest_period.get("net_income_yoy_pct")
        metrics["eps_yoy_pct"] = latest_period.get("eps_yoy_pct")

    return {
        "status": "available" if periods or snapshots else "insufficient_data",
        "periods": periods,
        "metrics": metrics,
        "sector_specific_metrics": sector_metrics,
        "financial_condition": condition,
        "trends": {
            "revenue": _trend([row["revenue"] for row in earnings_series]),
            "net_income": _trend([row["net_income"] for row in earnings_series]),
            "net_margin_pct": _trend(
                [row["net_margin_pct"] for row in earnings_series]
            ),
            "free_cash_flow": _trend(
                [row["free_cash_flow"] for row in earnings_series]
            ),
        },
        "risk_flags": risk_flags,
        "available_period_counts": {
            period_type: len(rows)
            for period_type, rows in period_groups.items()
        },
        "shareholding_data": _flatten(
            (snapshot_data or {}).get("SharesStats", {})
            if isinstance(snapshot_data, Mapping)
            else {}
        ),
        "methodology": [
            "Revenue, net income, EPS and margins use provider-reported statements; year-over-year comparisons match the same statement type and fiscal month within 45 days.",
            "ROE uses net income divided by average beginning/ending equity when available; otherwise ending equity is used and the result is less comparable.",
            "ROCE uses operating income divided by average capital employed (assets less current liabilities, or equity plus debt when assets are absent).",
            "Free cash flow is operating cash flow minus the absolute reported capital expenditure.",
            "Sector condition is a descriptive trend only, not a universal score or investment recommendation.",
        ],
        "limitations": [
            "Missing provider fields remain null; an absent value is not estimated.",
            "Point-in-time vintages of provider financial statements are not available, so the provider may restate historical values.",
        ],
    }
