from __future__ import annotations

import json
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from marketmind.providers.base import (
    ProviderBudgetExceeded,
    ProviderError,
    ProviderHTTPError,
)


class IPOGuruProvider:
    """IPO Guru API adapter; display rights require visible attribution."""

    name = "IPO Guru"
    base_url = "https://www.ipoguru.in/api/v2"

    def __init__(
        self,
        api_key: str,
        before_request: Callable[[int], bool] | None = None,
        timeout_seconds: float = 20,
    ):
        if not api_key.strip():
            raise ValueError("An IPO Guru API key is required.")
        self._api_key = api_key.strip()
        self._before_request = before_request
        self._timeout_seconds = timeout_seconds

    def _request(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if self._before_request is not None and not self._before_request(1):
            raise ProviderBudgetExceeded(
                "The configured IPO Guru daily request budget has been reached."
            )
        query = urlencode(params or {})
        url = f"{self.base_url}/{path.lstrip('/')}"
        if query:
            url = f"{url}?{query}"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "MarketMindAI/0.1",
                "X-API-KEY": self._api_key,
            },
        )
        try:
            with urlopen(request, timeout=self._timeout_seconds) as response:
                body = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise ProviderHTTPError(
                exc.code,
                f"IPO Guru returned HTTP {exc.code}: {detail or exc.reason}",
            ) from exc
        except URLError as exc:
            raise ProviderError(f"Could not reach IPO Guru: {exc.reason}") from exc
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError("IPO Guru returned a non-JSON response.") from exc
        if not isinstance(payload, dict) or payload.get("success") is not True:
            if isinstance(payload, dict):
                message = payload.get("message") or payload.get("error")
            else:
                message = None
            raise ProviderError(
                f"IPO Guru response was unsuccessful: {str(message or 'invalid response')[:400]}"
            )
        return payload

    def list_ipos(self, months: int = 0) -> list[dict[str, Any]]:
        payload = self._request("ipos", {"months": max(0, months)})
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ProviderError("IPO Guru IPO list did not contain a data array.")
        if not all(isinstance(row, dict) for row in rows):
            raise ProviderError("IPO Guru IPO list contained an invalid record.")
        return rows

    def get_ipo(self, slug: str) -> dict[str, Any]:
        payload = self._request(f"ipos/{quote(slug, safe='')}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError("IPO Guru IPO detail did not contain a data object.")
        return data

    def get_subscription(self, slug: str) -> dict[str, Any]:
        payload = self._request(f"ipos/{quote(slug, safe='')}/subscription")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError(
                "IPO Guru subscription response did not contain a data object."
            )
        return data

    def get_gmp_history(
        self, slug: str, days: int | None = None
    ) -> dict[str, Any]:
        params = {"days": min(max(days, 1), 365)} if days is not None else None
        payload = self._request(
            f"ipos/{quote(slug, safe='')}/gmp/history", params
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError(
                "IPO Guru GMP history did not contain a data object."
            )
        return data

    def get_subscription_history(self, slug: str) -> dict[str, Any]:
        payload = self._request(
            f"ipos/{quote(slug, safe='')}/subscription/history"
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError(
                "IPO Guru subscription history did not contain a data object."
            )
        return data
