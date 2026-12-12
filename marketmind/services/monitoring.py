from __future__ import annotations

from collections import defaultdict
from typing import Any

from marketmind.db import Database


class MarketMonitor:
    """Summarize observed exchange data without inferring trading signals."""

    def __init__(self, database: Database):
        self.database = database

    def overview(self, exchange: str) -> dict[str, Any]:
        counts = self.database.get_overview_counts(exchange)
        companies = self.database.get_market_snapshot(exchange)
        movers = [
            row for row in companies
            if row["change_pct"] is not None and row["latest_close"] is not None
        ]
        gainers = sorted(movers, key=lambda row: row["change_pct"], reverse=True)[:10]
        decliners = sorted(movers, key=lambda row: row["change_pct"])[:10]
        most_active = sorted(
            (row for row in companies if row["latest_volume"] is not None),
            key=lambda row: row["latest_volume"],
            reverse=True,
        )[:10]

        sector_moves: dict[str, list[float]] = defaultdict(list)
        sector_counts: dict[str, int] = defaultdict(int)
        for row in companies:
            sector = row["sector"]
            if not sector:
                continue
            sector_counts[sector] += 1
            if row["change_pct"] is not None:
                sector_moves[sector].append(row["change_pct"])
        sectors = [
            {
                "sector": sector,
                "company_count": sector_counts[sector],
                "companies_with_daily_change": len(changes),
                "equal_weighted_mean_daily_change_pct": (
                    sum(changes) / len(changes) if changes else None
                ),
            }
            for sector, changes in sector_moves.items()
        ]
        sectors.sort(
            key=lambda item: (
                item["equal_weighted_mean_daily_change_pct"] is not None,
                item["equal_weighted_mean_daily_change_pct"] or 0,
            ),
            reverse=True,
        )

        return {
            **counts,
            "companies_evaluated": len(companies),
            "companies_with_daily_change": len(movers),
            "gainers": gainers,
            "decliners": decliners,
            "most_active_by_reported_volume": most_active,
            "sector_movement": sectors,
            "movement_method": (
                "Unweighted close-to-close percentage change for companies with "
                "two stored trading sessions; sector values are equal-weighted "
                "means, not index returns."
            ),
        }
