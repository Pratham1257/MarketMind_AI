from __future__ import annotations

from typing import Any, Protocol


class ProviderError(RuntimeError):
    """A provider request or response failed in a reportable way."""


class ProviderBudgetExceeded(ProviderError):
    """The configured daily API call-credit budget has been reached."""


class ProviderHTTPError(ProviderError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class FinancialDataProvider(Protocol):
    name: str

    def list_companies(self, exchange: str) -> list[dict[str, Any]]: ...

    def get_history(
        self, symbol: str, exchange: str, start_date: str
    ) -> list[dict[str, Any]]: ...

    def get_fundamentals(
        self, symbol: str, exchange: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]: ...

    def get_news(
        self, symbol: str, exchange: str, start_date: str
    ) -> list[dict[str, Any]]: ...

    def get_earnings(
        self, symbol: str, exchange: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]: ...
