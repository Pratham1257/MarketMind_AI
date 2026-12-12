from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd
import streamlit as st

from marketmind.config import Settings


st.set_page_config(
    page_title="MarketMind AI",
    page_icon=":material/monitoring:",
    layout="wide",
)


class DashboardAPIError(RuntimeError):
    pass


def _api_url() -> str:
    Settings.from_env()
    return os.getenv("MARKETMIND_API_URL", "http://127.0.0.1:8000").rstrip("/")


@st.cache_data(ttl=20, max_entries=100, show_spinner=False)
def get_json(api_url: str, path: str, query_string: str = "") -> dict[str, Any]:
    url = f"{api_url}{path}"
    if query_string:
        url = f"{url}?{query_string}"
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read())
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise DashboardAPIError(
            f"Backend returned HTTP {exc.code}: {message[:500]}"
        ) from exc
    except URLError as exc:
        raise DashboardAPIError(
            f"Could not reach the backend at {api_url}: {exc.reason}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise DashboardAPIError("Backend returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise DashboardAPIError("Backend returned an unexpected response.")
    if "error" in payload:
        raise DashboardAPIError(str(payload["error"]))
    return payload


def post_json(api_url: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = Request(
        f"{api_url}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read())
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise DashboardAPIError(
            f"Backend returned HTTP {exc.code}: {message[:500]}"
        ) from exc
    except URLError as exc:
        raise DashboardAPIError(
            f"Could not reach the backend at {api_url}: {exc.reason}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise DashboardAPIError("Backend returned invalid JSON.") from exc
    if not isinstance(result, dict):
        raise DashboardAPIError("Backend returned an unexpected response.")
    if "error" in result:
        raise DashboardAPIError(str(result["error"]))
    get_json.clear()
    return result


def format_price(value: Any, currency: str | None) -> str:
    if value is None:
        return "Unavailable"
    suffix = f" {currency}" if currency else ""
    return f"{float(value):,.2f}{suffix}"


def render_empty_data(message: str) -> None:
    st.info(message, icon=":material/info:")


def render_market_overview(api_url: str, exchange: str) -> None:
    try:
        overview = get_json(
            api_url,
            "/api/overview",
            urlencode({"exchange": exchange}),
        )
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not load market overview")
        return

    with st.container(horizontal=True):
        st.metric("Supported companies", f"{overview['company_count']:,}", border=True)
        st.metric(
            "Companies with stored prices",
            f"{overview['companies_with_prices']:,}",
            border=True,
        )
        st.metric(
            "Companies with sector classification",
            f"{overview['companies_with_sector']:,}",
            border=True,
        )
        st.metric(
            "Companies with daily change",
            f"{overview['companies_with_daily_change']:,}",
            border=True,
        )

    st.caption(
        f"Latest stored market date: {overview['latest_price_date'] or 'not available'}. "
        f"{overview['movement_method']}"
    )

    left, right = st.columns(2)
    with left.container(border=True):
        st.subheader("Largest daily advances")
        gainers = pd.DataFrame(overview["gainers"])
        if gainers.empty:
            render_empty_data("No two-session price history has been collected yet.")
        else:
            visible = gainers[
                ["symbol", "name", "latest_date", "latest_close", "change_pct"]
            ].rename(
                columns={
                    "symbol": "Symbol",
                    "name": "Company",
                    "latest_date": "Latest date",
                    "latest_close": "Close",
                    "change_pct": "Daily change (%)",
                }
            )
            st.dataframe(
                visible,
                hide_index=True,
                alt="Companies with the largest observed close-to-close advances",
            )

    with right.container(border=True):
        st.subheader("Largest daily declines")
        decliners = pd.DataFrame(overview["decliners"])
        if decliners.empty:
            render_empty_data("No two-session price history has been collected yet.")
        else:
            visible = decliners[
                ["symbol", "name", "latest_date", "latest_close", "change_pct"]
            ].rename(
                columns={
                    "symbol": "Symbol",
                    "name": "Company",
                    "latest_date": "Latest date",
                    "latest_close": "Close",
                    "change_pct": "Daily change (%)",
                }
            )
            st.dataframe(
                visible,
                hide_index=True,
                alt="Companies with the largest observed close-to-close declines",
            )

    sectors = pd.DataFrame(overview["sector_movement"])
    with st.container(border=True):
        st.subheader("Sector movement")
        if sectors.empty or sectors["equal_weighted_mean_daily_change_pct"].isna().all():
            render_empty_data("Sector movement will appear after classified price history is collected.")
        else:
            chart_data = sectors.dropna(
                subset=["equal_weighted_mean_daily_change_pct"]
            ).rename(
                columns={
                    "sector": "Sector",
                    "equal_weighted_mean_daily_change_pct": "Mean daily change (%)",
                }
            )
            st.echarts_chart(
                {
                    "dataset": {"source": chart_data},
                    "tooltip": {"trigger": "axis", "valueFormatter": "%.2f%%"},
                    "xAxis": {"type": "category"},
                    "yAxis": {
                        "type": "value",
                        "name": "Equal-weighted daily change (%)",
                    },
                    "series": [
                        {
                            "type": "bar",
                            "encode": {
                                "x": "Sector",
                                "y": "Mean daily change (%)",
                            },
                        }
                    ],
                },
                height=320,
                alt="Equal-weighted average daily price change for each classified sector",
            )
            st.caption(
                "Sector moves are simple equal-weighted summaries of available "
                "company changes, not official sector index returns."
            )


def render_companies(api_url: str, exchange: str) -> None:
    try:
        sector_payload = get_json(
            api_url, "/api/sectors", urlencode({"exchange": exchange})
        )
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not load sectors")
        return
    with st.form("company_filters", border=False):
        left, right, third, fourth = st.columns(
            [2, 1, 1, 1], vertical_alignment="bottom"
        )
        search = left.text_input("Company or symbol", placeholder="Search listed companies")
        sector_options = ["All sectors"] + [
            row["sector"] for row in sector_payload["sectors"]
        ]
        sector = right.selectbox("Sector", sector_options)
        limit_options = [50, 100, 250, 500, 1000]
        saved_limit = st.session_state.get("company_limit", 250)
        limit_index = (
            limit_options.index(saved_limit)
            if saved_limit in limit_options
            else 2
        )
        limit = third.selectbox("Rows", limit_options, index=limit_index)
        page = fourth.number_input(
            "Page",
            min_value=1,
            value=int(st.session_state.get("company_page", 1)),
            step=1,
        )
        submitted = st.form_submit_button("Apply filters", icon=":material/search:")
    if submitted:
        st.session_state.company_search = search
        st.session_state.company_sector = sector
        st.session_state.company_limit = limit
        st.session_state.company_page = int(page)

    search = st.session_state.get("company_search", "")
    sector = st.session_state.get("company_sector", "All sectors")
    limit = st.session_state.get("company_limit", 250)
    page = st.session_state.get("company_page", 1)
    params = {
        "exchange": exchange,
        "search": search,
        "limit": limit,
        "offset": (page - 1) * limit,
    }
    if sector != "All sectors":
        params["sector"] = sector
    try:
        result = get_json(
            api_url, "/api/companies", urlencode(params)
        )
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not load company list")
        return

    companies = result["companies"]
    if not companies:
        render_empty_data(
            "No company records match these filters. Configure a licensed provider "
            "and collect the exchange universe to populate this view."
        )
        return
    frame = pd.DataFrame(companies)
    visible = frame[
        [
            "symbol",
            "name",
            "sector",
            "industry",
            "currency",
            "latest_date",
            "latest_close",
            "change_pct",
            "latest_volume",
        ]
    ].rename(
        columns={
            "symbol": "Symbol",
            "name": "Company",
            "sector": "Sector",
            "industry": "Industry",
            "currency": "Currency",
            "latest_date": "Latest price date",
            "latest_close": "Latest close",
            "change_pct": "Daily change (%)",
            "latest_volume": "Volume",
        }
    )
    st.dataframe(
        visible,
        hide_index=True,
        alt=f"Supported {exchange} listings with available classification and latest stored prices",
    )
    total = result["total_count"]
    st.caption(
        f"Page {page:,}; showing {len(visible):,} rows of {total:,} matching listings."
    )


def render_company_details(api_url: str, exchange: str) -> None:
    with st.form("company_detail_search", border=False):
        search = st.text_input(
            "Find a company",
            placeholder="Search by ticker symbol or company name",
        )
        submitted = st.form_submit_button("Find", icon=":material/search:")
    if submitted:
        st.session_state.detail_search = search
    search = st.session_state.get("detail_search", "")
    try:
        companies = get_json(
            api_url,
            "/api/companies",
            urlencode({"exchange": exchange, "search": search, "limit": 250}),
        )["companies"]
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not load company list")
        return
    if not companies:
        render_empty_data("Collect the exchange universe before opening a company page.")
        return

    labels = {
        f"{row['symbol']} - {row['name']}": row["symbol"] for row in companies
    }
    selected_label = st.selectbox("Company", list(labels))
    symbol = labels[selected_label]
    query = urlencode({"exchange": exchange})
    statement_page = st.number_input(
        "Financial statement page",
        min_value=1,
        value=1,
        step=1,
        key=f"statement_page_{exchange}_{symbol}",
    )
    statement_page_size = 100
    try:
        details = get_json(api_url, f"/api/companies/{symbol}", query)
        prices = get_json(
            api_url,
            f"/api/companies/{symbol}/prices",
            urlencode({"exchange": exchange, "limit": 1500}),
        )["prices"]
        statement_result = get_json(
            api_url,
            f"/api/companies/{symbol}/statements",
            urlencode(
                {
                    "exchange": exchange,
                    "limit": statement_page_size,
                    "offset": (statement_page - 1) * statement_page_size,
                }
            ),
        )
    except DashboardAPIError as exc:
        st.error(str(exc), title=f"Could not load {symbol}")
        return

    company = details["company"]
    st.subheader(f"{company['name']} ({company['symbol']})")
    st.caption(
        " | ".join(
            value for value in (company["exchange"], company["sector"], company["industry"])
            if value
        )
        or "Sector and industry are unavailable from the configured source."
    )

    fundamentals = details["fundamentals"]
    if fundamentals:
        latest = fundamentals[0]
        with st.container(horizontal=True):
            st.metric(
                "Market capitalization",
                format_price(latest["market_cap"], company["currency"]),
                border=True,
            )
            st.metric("P/E", latest["pe_ratio"] if latest["pe_ratio"] is not None else "Unavailable", border=True)
            st.metric("P/B", latest["pb_ratio"] if latest["pb_ratio"] is not None else "Unavailable", border=True)
            st.metric("EPS", latest["eps"] if latest["eps"] is not None else "Unavailable", border=True)
            st.metric("Revenue", format_price(latest["revenue"], company["currency"]), border=True)
        st.caption(
            f"Fundamental snapshot as of {latest['as_of_date']}; source: {latest['source']}."
        )
        with st.expander("Provider fundamentals and valuation fields"):
            st.json(latest["data"])
    else:
        render_empty_data("Fundamentals have not been collected for this company.")

    with st.container(border=True):
        st.subheader("Historical daily prices")
        if not prices:
            render_empty_data("Historical market data has not been collected for this company.")
        else:
            price_frame = pd.DataFrame(prices)
            price_frame["Date"] = pd.to_datetime(price_frame.pop("trading_date"))
            price_frame = price_frame.rename(
                columns={"close": "Close", "adjusted_close": "Adjusted close"}
            )
            chart_data = price_frame[["Date", "Close"]]
            st.echarts_chart(
                {
                    "dataset": {"source": chart_data},
                    "tooltip": {"trigger": "axis", "valueFormatter": "%.2f"},
                    "xAxis": {"type": "time"},
                    "yAxis": {"type": "value", "scale": True},
                    "dataZoom": [{"type": "inside"}, {"type": "slider"}],
                    "series": [
                        {
                            "type": "line",
                            "encode": {"x": "Date", "y": "Close"},
                            "showSymbol": False,
                        }
                    ],
                },
                height=360,
                alt=f"Daily closing prices for {company['name']} over the stored period",
            )
            st.dataframe(
                price_frame[
                    [
                        "Date",
                        "open",
                        "high",
                        "low",
                        "Close",
                        "Adjusted close",
                        "volume",
                    ]
                ].sort_values("Date", ascending=False),
                hide_index=True,
                alt=f"Daily OHLCV history collected for {company['name']}",
            )

    statements = statement_result["statements"]
    if statements:
        st.subheader("Financial statements")
        statement_frame = pd.DataFrame(
            [
                {
                    "Statement": row["statement_type"].replace("_", " ").title(),
                    "Period": row["period_type"].title(),
                    "Period end": row["period_end"],
                    "Currency": row["currency"],
                    "Reported fields": ", ".join(row["data"].keys()),
                    "Reported values": json.dumps(row["data"], ensure_ascii=True),
                }
                for row in statements
            ]
        )
        st.dataframe(
            statement_frame,
            hide_index=True,
            alt=f"Provider-reported annual and quarterly financial statements for {company['name']}",
        )
        st.caption(
            f"Showing {len(statements)} of {statement_result['total_count']} "
            f"statement periods, page {statement_page}."
        )
    else:
        if statement_result["total_count"]:
            render_empty_data("No statements on this page. Choose a lower page number.")
        else:
            render_empty_data("Annual and quarterly statements have not been collected.")

    announcements = details["announcements"]
    if announcements:
        st.subheader("Recent company news")
        news_frame = pd.DataFrame(announcements)
        st.dataframe(
            news_frame[["published_at", "title", "publisher", "url"]],
            hide_index=True,
            column_config={
                "url": st.column_config.LinkColumn("Article"),
            },
            alt=f"Recent provider-sourced news associated with {company['name']}",
        )
    else:
        render_empty_data("No news items are currently stored for this company.")


def render_news(api_url: str, exchange: str) -> None:
    try:
        rows = get_json(
            api_url,
            "/api/announcements",
            urlencode({"exchange": exchange, "limit": 200}),
        )["announcements"]
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not load news and announcements")
        return
    if not rows:
        render_empty_data("No company news is stored yet. A provider with news access is required.")
        return
    frame = pd.DataFrame(rows)
    frame = frame[
        ["published_at", "symbol", "title", "publisher", "url", "source"]
    ].rename(
        columns={
            "published_at": "Published",
            "symbol": "Symbol",
            "title": "Headline",
            "publisher": "Publisher",
            "url": "Article",
            "source": "Data provider",
        }
    )
    st.dataframe(
        frame,
        hide_index=True,
        column_config={"Article": st.column_config.LinkColumn("Article")},
        alt="Recent company news and corporate announcements with provider attribution",
    )
    st.caption(
        "Items are shown with their provider timestamps and sources. Their timing "
        "does not establish that they caused a market movement."
    )


def render_data_status(api_url: str, status: dict[str, Any]) -> None:
    st.subheader("Data source and update status")
    st.write(f"Provider: {status['provider']}")
    st.write(f"Provider configured: {'Yes' if status['provider_configured'] else 'No'}")
    st.write(f"Automatic updates enabled: {'Yes' if status['auto_update_enabled'] else 'No'}")
    st.write(f"Exchanges: {', '.join(status['configured_exchanges'])}")
    usage = status["daily_api_credit_usage"]
    st.write(
        "Provider API call credits used today: "
        f"{usage['api_call_credits']} / {usage['daily_budget'] or 'not used'}"
    )
    for limitation in status["source_limitations"]:
        st.caption(limitation)
    if not status["provider_configured"]:
        st.warning(
            "Add your EODHD API token to the project .env file. Data collection "
            "will remain disabled until a token is configured.",
            title="Financial data provider not configured",
        )
    st.subheader("Recent sync runs")
    try:
        runs = get_json(api_url, "/api/sync-runs", urlencode({"limit": 30}))["runs"]
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not load sync history")
        return
    if runs:
        run_frame = pd.DataFrame(runs)
        st.dataframe(
            run_frame[
                [
                    "run_id",
                    "exchange",
                    "scope",
                    "status",
                    "started_at",
                    "completed_at",
                    "companies_seen",
                    "rows_saved",
                    "rows_rejected",
                    "error",
                ]
            ],
            hide_index=True,
            alt="Recent provider data synchronization runs and their outcomes",
        )
    else:
        render_empty_data("No data synchronization has run yet.")


api_url = _api_url()
st.title("MarketMind AI", icon=":material/monitoring:")
st.caption("Financial data infrastructure and market monitoring")

try:
    status = get_json(api_url, "/api/status")
    exchanges = status["configured_exchanges"]
except DashboardAPIError as exc:
    st.error(
        f"{exc} Start the backend with `python -m marketmind.api`.",
        title="Backend unavailable",
    )
    st.stop()

with st.sidebar:
    st.subheader("Market")
    exchange = st.selectbox("Exchange", exchanges)
    if not status["provider_configured"]:
        st.warning(
            "No licensed financial data token is configured. Live collection is disabled."
        )
    if st.button(
        "Sync exchange data",
        icon=":material/sync:",
        disabled=not status["provider_configured"],
    ):
        try:
            task = post_json(
                api_url,
                "/api/sync",
                {"exchange": exchange, "scope": "all"},
            )
            st.session_state.sync_job_id = task["job_id"]
            st.success("Data synchronization started.")
        except DashboardAPIError as exc:
            st.error(str(exc), title="Could not start synchronization")

section = st.segmented_control(
    "Dashboard section",
    [
        "Market overview",
        "Companies",
        "Company details",
        "News and announcements",
        "Data status",
    ],
    default="Market overview",
    required=True,
    key="dashboard_section",
)

if section == "Market overview":
    render_market_overview(api_url, exchange)
elif section == "Companies":
    render_companies(api_url, exchange)
elif section == "Company details":
    render_company_details(api_url, exchange)
elif section == "News and announcements":
    render_news(api_url, exchange)
else:
    render_data_status(api_url, status)

task_state = st.session_state.get("sync_job_id")
if task_state:
    try:
        task = get_json(api_url, "/api/sync/current")["task"]
    except DashboardAPIError as exc:
        st.error(str(exc), title="Could not check synchronization status")
    else:
        if task and task["job_id"] == task_state:
            if task["status"] in {"queued", "running"}:
                st.info(
                    f"Synchronization is {task['status']}. Refresh this page to see updates."
                )
            elif task["status"] == "completed":
                st.success("Synchronization completed.")
                st.session_state.pop("sync_job_id", None)
            else:
                st.warning(
                    "Synchronization finished with issues: "
                    + "; ".join(task.get("errors", []))
                )
                st.session_state.pop("sync_job_id", None)
