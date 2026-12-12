from __future__ import annotations

from collections import defaultdict
from math import fsum
from typing import Any, Mapping, Sequence

from marketmind.analytics.fundamentals import analyze_fundamentals
from marketmind.analytics.historical import (
    analyze_event_reactions,
    analyze_historical_performance,
)
from marketmind.analytics.patterns import analyze_patterns
from marketmind.analytics.technical import analyze_technicals
from marketmind.analytics.valuation import analyze_valuation
from marketmind.db import Database


class AnalysisService:
    def __init__(self, database: Database):
        self.database = database

    def _peer_metrics(self, exchange: str, sector: str) -> list[dict[str, Any]]:
        inputs = self.database.get_sector_fundamental_inputs(exchange, sector)
        peers = []
        for item in inputs:
            analysis = analyze_fundamentals(
                item["fundamentals"], item["statements"], sector
            )
            peers.append(
                {
                    "symbol": item["company"]["symbol"],
                    "name": item["company"]["name"],
                    **analysis["metrics"],
                }
            )
        return peers

    @staticmethod
    def _sector_benchmark(
        items: Sequence[Mapping[str, Any]], exclude_symbol: str
    ) -> list[dict[str, Any]]:
        returns_by_date: dict[str, list[float]] = defaultdict(list)
        for item in items:
            company = item["company"]
            if company["symbol"] == exclude_symbol or not company.get("sector"):
                continue
            rows = item["prices"]
            prices = []
            adjusted_is_complete = bool(rows) and all(
                row.get("adjusted_close") is not None for row in rows
            )
            field = "adjusted_close" if adjusted_is_complete else "close"
            for row in rows:
                try:
                    value = float(row[field])
                except (KeyError, TypeError, ValueError):
                    continue
                if value > 0:
                    prices.append((str(row["trading_date"])[:10], value))
            for previous, current in zip(prices, prices[1:]):
                if previous[1] > 0:
                    returns_by_date[current[0]].append(current[1] / previous[1] - 1)

        benchmark = []
        index_value = 100.0
        for trading_date in sorted(returns_by_date):
            daily_returns = returns_by_date[trading_date]
            if not daily_returns:
                continue
            index_value *= 1 + fsum(daily_returns) / len(daily_returns)
            benchmark.append(
                {
                    "trading_date": trading_date,
                    "close": index_value,
                    "adjusted_close": index_value,
                }
            )
        return benchmark

    def analyze_company(
        self,
        exchange: str,
        symbol: str,
        timeframe: str = "daily",
        dcf_assumptions: Mapping[str, Any] | None = None,
        universe_inputs: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        company = self.database.get_company(exchange, symbol)
        if company is None:
            return None
        prices = self.database.get_prices(exchange, symbol, limit=5000)
        snapshots = self.database.get_fundamentals(exchange, symbol)
        statements = self.database.get_statements(
            exchange, symbol, limit=1000, offset=0
        )
        fundamentals = analyze_fundamentals(
            snapshots, statements, company.get("sector")
        )
        technicals = analyze_technicals(prices, timeframe)
        patterns = analyze_patterns(prices)
        news = self.database.get_announcements(exchange, symbol, limit=500)
        earnings = self.database.get_earnings_events(exchange, symbol, limit=500)
        events = analyze_event_reactions(
            prices, [*earnings, *news]
        )

        if universe_inputs is None:
            universe_inputs = self.database.get_analysis_universe_inputs(
                exchange, price_limit=260
            )
        sector_benchmark = self._sector_benchmark(
            [
                item
                for item in universe_inputs
                if item["company"].get("sector") == company.get("sector")
            ],
            symbol.upper(),
        )
        benchmark = self.database.get_market_benchmark(exchange)
        performance = analyze_historical_performance(
            prices, benchmark["prices"] if benchmark else None
        )
        sector_performance = analyze_historical_performance(
            prices, sector_benchmark
        )
        performance["market_index_ticker"] = (
            benchmark["ticker"] if benchmark else None
        )
        performance["sector_peer_comparison"] = sector_performance[
            "benchmark_comparison"
        ]
        peer_metrics = (
            self._peer_metrics(exchange, company["sector"])
            if company.get("sector")
            else []
        )
        valuation_subject = {
            **fundamentals["metrics"],
            "symbol": symbol.upper(),
            "shareholding_data": fundamentals["shareholding_data"],
        }
        valuation = analyze_valuation(
            valuation_subject,
            peers=peer_metrics,
            assumptions=dcf_assumptions,
            current_price=company.get("latest_close"),
            symbol=symbol.upper(),
        )
        valuation["historical_multiples"] = [
            {
                "as_of_date": row.get("as_of_date"),
                "pe_ratio": row.get("pe_ratio"),
                "pb_ratio": row.get("pb_ratio"),
                "market_cap": row.get("market_cap"),
                "source": row.get("source"),
                "fetched_at": row.get("fetched_at"),
            }
            for row in reversed(snapshots)
        ]
        latest_price = prices[-1] if prices else {}
        latest_fundamentals = snapshots[0] if snapshots else {}
        return {
            "company": company,
            "analysis": {
                "fundamentals": fundamentals,
                "technical": technicals,
                "patterns": patterns,
                "historical_performance": performance,
                "valuation": valuation,
                "event_reactions": events,
            },
            "provenance": {
                "price_source": latest_price.get("source"),
                "price_fetched_at": latest_price.get("fetched_at"),
                "price_latest_date": latest_price.get("trading_date"),
                "fundamentals_source": latest_fundamentals.get("source"),
                "fundamentals_fetched_at": latest_fundamentals.get("fetched_at"),
                "fundamentals_as_of_date": latest_fundamentals.get("as_of_date"),
                "statement_sources": sorted(
                    {str(row["source"]) for row in statements if row.get("source")}
                ),
                "news_sources": sorted(
                    {str(row["source"]) for row in news if row.get("source")}
                ),
                "earnings_sources": sorted(
                    {
                        str(row["source"])
                        for row in earnings
                        if row.get("source")
                    }
                ),
                "sector_benchmark": (
                    "equal-weighted peer basket"
                    if sector_benchmark
                    else "unavailable: no sector peer price history"
                ),
                "market_index_benchmark": (
                    benchmark["ticker"]
                    if benchmark
                    else "unavailable: configure an entitled EODHD .INDX benchmark"
                ),
            },
        }

    def analyze_companies(
        self, exchange: str, symbols: Sequence[str]
    ) -> list[dict[str, Any] | None]:
        universe_inputs = self.database.get_analysis_universe_inputs(
            exchange, price_limit=260
        )
        return [
            self.analyze_company(
                exchange, symbol, universe_inputs=universe_inputs
            )
            for symbol in symbols
        ]

    def analyze_universe(
        self, exchange: str, price_limit: int = 260
    ) -> dict[str, Any]:
        inputs = self.database.get_analysis_universe_inputs(exchange, price_limit)
        fundamentals_by_symbol: dict[str, dict[str, Any]] = {}
        technical_by_symbol: dict[str, dict[str, Any]] = {}
        prices_by_sector: dict[str, list[dict[str, Any]]] = defaultdict(list)
        benchmark = self.database.get_market_benchmark(exchange)
        for item in inputs:
            symbol = item["company"]["symbol"]
            fundamental = analyze_fundamentals(
                item["fundamentals"],
                item["statements"],
                item["company"].get("sector"),
            )
            fundamentals_by_symbol[symbol] = {
                "metrics": fundamental["metrics"],
                "risk_flags": fundamental["risk_flags"],
                "financial_condition": fundamental["financial_condition"],
            }
            technical = analyze_technicals(item["prices"])
            technical_by_symbol[symbol] = {
                "trend": technical.get("trend"),
                "indicators": technical["indicators"],
            }
            sector = item["company"].get("sector")
            if sector:
                prices_by_sector[sector].append(item)

        by_sector: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in inputs:
            company = item["company"]
            analysis = fundamentals_by_symbol[company["symbol"]]
            if company.get("sector"):
                by_sector[company["sector"]].append(
                    {
                        "symbol": company["symbol"],
                        **analysis["metrics"],
                    }
                )

        sector_benchmarks = {
            sector: self._sector_benchmark(sector_items, "")
            for sector, sector_items in prices_by_sector.items()
        }
        summaries: list[dict[str, Any]] = []
        improving: list[dict[str, Any]] = []
        deteriorating: list[dict[str, Any]] = []
        unusual_volume: list[dict[str, Any]] = []
        strong_trends: list[dict[str, Any]] = []
        weak_trends: list[dict[str, Any]] = []
        valuation_outliers: list[dict[str, Any]] = []
        financial_risks: list[dict[str, Any]] = []

        for item in inputs:
            company = item["company"]
            symbol = company["symbol"]
            fundamental = fundamentals_by_symbol[symbol]
            technical = technical_by_symbol[symbol]
            metrics = fundamental["metrics"]
            peers = by_sector.get(company.get("sector") or "", [])
            benchmark_prices = sector_benchmarks.get(
                company.get("sector") or "", []
            )
            market_history = analyze_historical_performance(
                item["prices"], benchmark["prices"] if benchmark else None
            )
            sector_history = analyze_historical_performance(
                item["prices"], benchmark_prices
            )
            valuation = analyze_valuation(
                {**metrics, "symbol": symbol},
                peers=peers,
                symbol=symbol,
            )
            price_rows = item["prices"]
            latest_price = price_rows[-1] if price_rows else {}
            summary = {
                "symbol": symbol,
                "name": company["name"],
                "sector": company.get("sector"),
                "industry": company.get("industry"),
                "price_date": latest_price.get("trading_date"),
                "fundamentals_date": (
                    item["fundamentals"][0].get("as_of_date")
                    if item["fundamentals"]
                    else None
                ),
                "fundamental_condition": fundamental["financial_condition"],
                "technical_trend": technical.get("trend"),
                "rsi14": technical["indicators"].get("rsi14"),
                "adx14": technical["indicators"].get("adx14"),
                "relative_volume20": technical["indicators"].get("relative_volume20"),
                "momentum20_pct": technical["indicators"].get("momentum20_pct"),
                "return_1_month_pct": market_history["returns_pct"].get("1_month"),
                "return_1_year_pct": market_history["returns_pct"].get("1_year"),
                "annualized_volatility_pct": market_history[
                    "annualized_volatility_pct"
                ],
                "maximum_drawdown_pct": (
                    market_history["maximum_drawdown"].get(
                        "maximum_drawdown_pct"
                    )
                    if market_history["status"] == "available"
                    else None
                ),
                "market_index_relative_1_year_pct": (
                    market_history["benchmark_comparison"][
                        "relative_returns_percentage_points"
                    ].get("1_year")
                    if market_history["benchmark_comparison"]
                    else None
                ),
                "sector_relative_1_year_pct": (
                    sector_history["benchmark_comparison"][
                        "relative_returns_percentage_points"
                    ].get("1_year")
                    if sector_history["benchmark_comparison"]
                    else None
                ),
                "market_index_ticker": benchmark["ticker"] if benchmark else None,
                "risk_flags": fundamental["risk_flags"],
                "valuation_relative_to_sector": valuation["sector_peer_comparison"],
            }
            summaries.append(summary)
            if fundamental["financial_condition"] == "improving":
                improving.append(summary)
            elif fundamental["financial_condition"] == "deteriorating":
                deteriorating.append(summary)
            if (
                summary["relative_volume20"] is not None
                and summary["relative_volume20"] >= 2
            ):
                unusual_volume.append(summary)
            if technical.get("trend") in {
                "aligned_uptrend",
                "short_and_medium_term_uptrend",
            }:
                strong_trends.append(summary)
            elif technical.get("trend") in {
                "aligned_downtrend",
                "short_and_medium_term_downtrend",
            }:
                weak_trends.append(summary)
            for metric, comparison in valuation["sector_peer_comparison"].items():
                difference = comparison["difference_from_peer_median_pct"]
                if difference is not None and abs(difference) >= 100:
                    valuation_outliers.append(
                        {
                            "symbol": symbol,
                            "metric": metric,
                            "difference_from_sector_median_pct": difference,
                            "interpretation": "Large relative-multiple difference; investigate accounting, growth, risk, and peer comparability. This is not a mispricing conclusion.",
                        }
                    )
            if fundamental["risk_flags"]:
                financial_risks.append(
                    {
                        "symbol": symbol,
                        "risk_flags": fundamental["risk_flags"],
                        "as_of_date": summary["fundamentals_date"],
                    }
                )

        coverage = {
            "supported_companies": len(inputs),
            "with_price_history": sum(bool(item["prices"]) for item in inputs),
            "with_fundamental_statements": sum(
                bool(item["fundamentals"] or item["statements"]) for item in inputs
            ),
            "with_technical_indicators": sum(
                bool(item["prices"]) for item in inputs
            ),
            "price_history_bars_per_company": min(max(price_limit, 1), 5000),
        }
        return {
            "exchange": exchange.upper(),
            "coverage": coverage,
            "companies": summaries,
            "screens": {
                "improving_fundamentals": improving,
                "deteriorating_financials": deteriorating,
                "strong_technical_trends": strong_trends,
                "weak_technical_trends": weak_trends,
                "unusual_volume": unusual_volume,
                "relative_valuation_outliers": valuation_outliers,
                "financial_risks": financial_risks,
            },
            "methodology": [
                "Each screen is a transparent, separate condition; no universal stock score is calculated.",
                "Improving/deteriorating labels require available year-over-year revenue and net-income growth for a comparable statement period.",
                "Strong/weak trend labels use moving-average alignment; technical values use only stored bars through each company's latest stored date.",
                "Return and risk metrics are computed for each company; index-relative returns require a configured EODHD .INDX benchmark, while sector-relative returns use an equal-weighted peer basket.",
                "Unusual volume means at least 2 times the prior 20-bar average; relative valuation outliers are at least 100% away from the sector median and require manual investigation.",
                "An equal-weighted peer basket may be used for relative performance; it is not an official market index and uses the current classified universe.",
            ],
            "limitations": [
                "Companies without stored or provider-reported data remain in the coverage counts and are not given fabricated metrics.",
                "The provider currently supplies daily bars only; intraday indicators and VWAP are unavailable.",
                "Market-index relative performance requires index history from an entitled provider feed and is not inferred from the sector basket.",
                "Historical universe membership and sector-classification vintages are unavailable; universe screens and sector-relative histories can therefore carry survivorship or classification bias.",
            ],
        }

    def analyze_sector(self, exchange: str, sector: str) -> dict[str, Any]:
        inputs = self.database.get_sector_fundamental_inputs(exchange, sector)
        companies = []
        for item in inputs:
            analysis = analyze_fundamentals(
                item["fundamentals"], item["statements"], sector
            )
            companies.append(
                {
                    "symbol": item["company"]["symbol"],
                    "name": item["company"]["name"],
                    "industry": item["company"]["industry"],
                    "fundamentals": analysis["metrics"],
                    "condition": analysis["financial_condition"],
                    "risk_flags": analysis["risk_flags"],
                }
            )
        return {
            "exchange": exchange.upper(),
            "sector": sector,
            "company_count": len(inputs),
            "companies": companies,
            "improving": [
                row for row in companies if row["condition"] == "improving"
            ],
            "deteriorating": [
                row for row in companies if row["condition"] == "deteriorating"
            ],
            "financial_risks": [
                row for row in companies if row["risk_flags"]
            ],
            "limitations": [
                "Company comparisons depend on the provider's reported fields and comparable fiscal periods.",
                "No sector-level score is used; banking-sector measures are included only when supplied.",
            ],
        }
