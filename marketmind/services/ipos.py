from __future__ import annotations

import logging
import sqlite3
from typing import Any

from marketmind.db import Database
from marketmind.providers.base import ProviderError
from marketmind.providers.ipoguru import IPOGuruProvider


LOGGER = logging.getLogger(__name__)
IPO_SOURCE = IPOGuruProvider.name


class IPOSyncService:
    def __init__(
        self,
        database: Database,
        provider: IPOGuruProvider | None,
    ):
        self.database = database
        self.provider = provider

    def sync(self, force: bool = False) -> dict[str, Any]:
        if self.provider is None:
            raise ProviderError(
                "IPO Guru is not configured. Set IPOGURU_API_KEY in the project .env file."
            )
        if (
            not force
            and not self.database.global_dataset_due(
                IPO_SOURCE, "calendar", interval_days=1
            )
        ):
            return {"status": "skipped", "reason": "IPO calendar is already current today."}
        try:
            rows = self.provider.list_ipos(months=0)
            saved = self.database.upsert_ipo_events(IPO_SOURCE, rows)
        except (ProviderError, sqlite3.Error, OSError) as exc:
            self.database.mark_global_dataset_checked(
                IPO_SOURCE, "calendar", "failed", str(exc)[:1000]
            )
            LOGGER.exception("IPO calendar synchronization failed: %s", exc)
            raise
        self.database.mark_global_dataset_checked(IPO_SOURCE, "calendar")
        return {
            "status": "completed",
            "source": IPO_SOURCE,
            "ipos_received": len(rows),
            "ipos_saved": saved,
        }

    def refresh_gmp_history(self, slug: str) -> dict[str, Any]:
        provider, ipo = self._get_ipo(slug)
        data = provider.get_gmp_history(slug)
        trend = data.get("trend")
        if not isinstance(trend, list):
            raise ProviderError("IPO Guru GMP history did not contain a trend array.")
        rows = [
            {
                "observed_at": str(
                    point.get("recorded_at") or point.get("date") or ""
                ),
                "value": point.get("price_value", point.get("price")),
                "data": point,
            }
            for point in trend
            if isinstance(point, dict)
        ]
        saved = self.database.upsert_ipo_metric_history(
            IPO_SOURCE, ipo["provider_id"], "gmp", rows
        )
        return {"source": IPO_SOURCE, "slug": slug, "rows_saved": saved, "data": data}

    def refresh_details(self, slug: str) -> dict[str, Any]:
        provider, ipo = self._get_ipo(slug)
        details = provider.get_ipo(slug)
        existing = ipo["data"]
        timeline = details.get("timeline")
        timeline = timeline if isinstance(timeline, dict) else {}
        issue = details.get("issue")
        issue = issue if isinstance(issue, dict) else {}
        listing = details.get("listing")
        listing = listing if isinstance(listing, dict) else {}
        subscription = details.get("subscription_summary")
        subscription = subscription if isinstance(subscription, dict) else {}
        gmp = details.get("gmp")

        def present(value: Any, fallback: Any) -> Any:
            return fallback if value is None or value == "" else value

        record = {
            **existing,
            "slug": present(details.get("slug"), slug),
            "name": present(
                details.get("display_name"),
                present(details.get("name"), ipo["name"]),
            ),
            "type": present(details.get("type"), existing.get("type")),
            "sector": present(details.get("sector"), existing.get("sector")),
            "industry": present(details.get("industry"), existing.get("industry")),
            "status": present(details.get("status"), existing.get("status")),
            "stage": present(details.get("stage"), existing.get("stage")),
            "is_listed": present(
                details.get("is_listed"), existing.get("is_listed")
            ),
            "symbol": present(issue.get("nse_symbol"), existing.get("symbol")),
            "exchange": present(issue.get("listing_on"), existing.get("exchange")),
            "currency": present(existing.get("currency"), "INR"),
            "open_date": present(
                timeline.get("open_date"), existing.get("open_date")
            ),
            "close_date": present(
                timeline.get("close_date"), existing.get("close_date")
            ),
            "allotment_date": present(
                timeline.get("allotment_date"), existing.get("allotment_date")
            ),
            "listing_date": present(
                timeline.get("listing_date"), existing.get("listing_date")
            ),
            "price_min": present(issue.get("price_min"), existing.get("price_min")),
            "price_max": present(issue.get("price_max"), existing.get("price_max")),
            "issue_price": present(
                issue.get("issue_price"), existing.get("issue_price")
            ),
            "issue_size": present(
                issue.get("issue_size"), existing.get("issue_size")
            ),
            "lot_size": present(issue.get("lot_size"), existing.get("lot_size")),
            "subscription_total": present(
                subscription.get("total"), existing.get("subscription_total")
            ),
            "gmp": present(gmp, existing.get("gmp", {})),
            "listing_price": present(
                listing.get("listing_price"), existing.get("listing_price")
            ),
            "listing_gain_percent": present(
                listing.get("listing_gain_percent"),
                existing.get("listing_gain_percent"),
            ),
            "cmp": present(listing.get("cmp"), existing.get("cmp")),
            "current_gain_percent": present(
                listing.get("current_gain_percent"),
                existing.get("current_gain_percent"),
            ),
            "web_url": present(details.get("web_url"), existing.get("web_url")),
            "ipo_details": details,
        }
        self.database.upsert_ipo_events(IPO_SOURCE, [record])
        updated = self.database.get_ipo(IPO_SOURCE, str(record["slug"]))
        if updated is None:
            raise ProviderError("IPO details were saved but could not be reloaded.")
        return updated

    def refresh_subscription(self, slug: str) -> dict[str, Any]:
        provider, ipo = self._get_ipo(slug)
        data = provider.get_subscription(slug)
        summary = data.get("summary")
        categories = data.get("categories")
        if not isinstance(categories, list):
            raise ProviderError(
                "IPO Guru subscription response did not contain category data."
            )
        updated_at = (
            str(summary.get("updated_at"))
            if isinstance(summary, dict) and summary.get("updated_at")
            else ""
        )
        rows = [
            {
                "observed_at": updated_at,
                "category": str(category.get("key") or "UNKNOWN"),
                "value": category.get("times_value", category.get("times")),
                "data": category,
            }
            for category in categories
            if isinstance(category, dict)
        ]
        if not updated_at:
            raise ProviderError(
                "IPO Guru subscription response has no provider observation timestamp."
            )
        saved = self.database.upsert_ipo_metric_history(
            IPO_SOURCE, ipo["provider_id"], "subscription", rows
        )
        return {"source": IPO_SOURCE, "slug": slug, "rows_saved": saved, "data": data}

    def refresh_subscription_history(self, slug: str) -> dict[str, Any]:
        provider, ipo = self._get_ipo(slug)
        data = provider.get_subscription_history(slug)
        points = data.get("day_wise")
        if not isinstance(points, list):
            raise ProviderError(
                "IPO Guru subscription history did not contain day-wise data."
            )
        rows = []
        categories = ("qib", "nii", "retail", "employee", "shareholder", "anchor", "total")
        for point in points:
            if not isinstance(point, dict) or not point.get("date"):
                continue
            clock = str(point.get("time") or "00:00:00")
            observed_at = f"{point['date']}T{clock}+05:30"
            for category in categories:
                value = point.get(category)
                if value is not None:
                    rows.append(
                        {
                            "observed_at": observed_at,
                            "category": category.upper(),
                            "value": value,
                            "data": point,
                        }
                    )
        saved = self.database.upsert_ipo_metric_history(
            IPO_SOURCE, ipo["provider_id"], "subscription", rows
        )
        return {"source": IPO_SOURCE, "slug": slug, "rows_saved": saved, "data": data}

    def _get_ipo(self, slug: str) -> tuple[IPOGuruProvider, dict[str, Any]]:
        if self.provider is None:
            raise ProviderError(
                "IPO Guru is not configured. Set IPOGURU_API_KEY in the project .env file."
            )
        ipo = self.database.get_ipo(IPO_SOURCE, slug)
        if ipo is None:
            raise ValueError(f"IPO {slug} is not in the stored IPO calendar.")
        return self.provider, ipo
