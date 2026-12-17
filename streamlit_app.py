from __future__ import annotations


import json

import os

from typing import Any

from urllib.error import HTTPError, URLError

from urllib.parse import quote, urlencode

from urllib.request import Request, urlopen


import pandas as pd

import streamlit as st


from marketmind.config import Settings

from marketmind.analytics.ipo import FIELDS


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


@st.fragment(run_every="5m")
def render_market_overview(api_url: str, exchange: str) -> None:
    try:
        overview = get_json(
            api_url,
            "/api/overview",
            urlencode({"exchange": exchange}),
        )
    except DashboardAPIError as exc:
        st.error(f"Could not load market overview: {exc}")
        return

    sources = ", ".join(overview.get("price_sources", [])) or "No price source"
    st.subheader(f"{exchange} market overview")
    st.caption(f"{sources} · Saved daily prices through {overview['latest_price_date'] or '—'} · {overview.get('latest_session_count', 0):,} listings priced in this session")
    with st.container(horizontal=True):
        st.metric("Tracked companies", f"{overview['company_count']:,}", border=True)
        st.metric("With prices", f"{overview['companies_with_prices']:,}", border=True)
        st.metric("Advances", overview["advances"], border=True)
        st.metric("Declines", overview["declines"], border=True)
    left, right = st.columns(2)
    with left.container(border=True):
        st.subheader("Largest daily advances")
        gainers = pd.DataFrame(overview["gainers"])
        if gainers.empty:
            render_empty_data("No advancing stocks with two stored sessions.")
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
            )

    with right.container(border=True):
        st.subheader("Largest daily declines")
        decliners = pd.DataFrame(overview["decliners"])
        if decliners.empty:
            render_empty_data("No declining stocks with two stored sessions.")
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
            st.bar_chart(chart_data, x="Sector", y="Mean daily change (%)", height=320)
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
        st.error(f"Could not load sectors: {exc}")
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
        st.error(f"Could not load company list: {exc}")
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
        st.error(f"Could not load company list: {exc}")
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
        st.error(f"Could not load {symbol}: {exc}")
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
            st.line_chart(chart_data, x="Date", y="Close", height=360)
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
        st.error(f"Could not load news and announcements: {exc}")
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
    )
    st.caption(
        "Items are shown with their provider timestamps and sources. Their timing "
        "does not establish that they caused a market movement."
    )


def render_analysis_result(result: dict[str, Any]) -> None:
    company = result["company"]
    analysis = result["analysis"]
    st.subheader(f"{company['name']} ({company['symbol']})")
    st.caption(
        "Historical analysis only. Pattern candidates, relative valuation, and "
        "event reactions are not forecasts or investment recommendations."
    )

    fundamentals = analysis["fundamentals"]
    technical = analysis["technical"]
    history = analysis["historical_performance"]
    metrics = fundamentals["metrics"]
    metric_names = {
        "revenue_yoy_pct": "Revenue YoY (%)",
        "net_income_yoy_pct": "Net income YoY (%)",
        "net_margin_pct": "Net margin (%)",
        "operating_margin_pct": "Operating margin (%)",
        "roe_pct": "ROE (%)",
        "roce_pct": "ROCE (%)",
        "debt_to_equity": "Debt / equity",
        "free_cash_flow": "Free cash flow",
        "assets_current_ratio": "Current ratio",
    }
    metric_frame = pd.DataFrame(
        [
            {"Metric": label, "Reported / calculated value": metrics.get(key)}
            for key, label in metric_names.items()
        ]
    )
    st.write(f"Fundamental condition: **{fundamentals['financial_condition']}**")
    st.dataframe(
        metric_frame,
        hide_index=True,
    )
    if fundamentals["risk_flags"]:
        st.warning("Financial risk observations are descriptive, not a rating.")
        for flag in fundamentals["risk_flags"]:
            st.write(f"- {flag}")

    st.write(
        f"Technical trend: **{technical.get('trend', 'unavailable')}** "
        f"(as of {technical.get('latest_date') or 'no stored date'}; "
        f"{technical.get('timeframe', 'daily')} bars)"
    )
    if technical.get("series"):
        technical_frame = pd.DataFrame(technical["series"])
        technical_frame["Date"] = pd.to_datetime(technical_frame.pop("date"))
        columns = {
            "close": "Close",
            "sma20": "SMA 20",
            "sma50": "SMA 50",
            "sma200": "SMA 200",
        }
        chart_frame = technical_frame[["Date", *columns]].rename(columns=columns)
        st.line_chart(chart_frame, x="Date", height=360)
        latest_indicators = technical["indicators"]
        indicator_rows = []
        for key, value in latest_indicators.items():
            if key == "vwap_availability":
                st.caption(f"VWAP: {value}")
            elif value is not None:
                indicator_rows.append({"Indicator": key, "Latest value": value})
        indicator_frame = pd.DataFrame(indicator_rows)
        st.dataframe(
            indicator_frame,
            hide_index=True,
        )
    else:
        render_empty_data("Technical indicators are unavailable without valid stored OHLCV.")
    for observation in technical.get("observations_text", []):
        st.caption(observation)
    if technical.get("levels"):
        with st.expander("Support, resistance, and candidate price events"):
            st.json(technical["levels"])

    st.subheader("Historical performance")
    if history["status"] != "available":
        render_empty_data("Performance requires valid stored daily prices.")
    else:
        returns_frame = pd.DataFrame(
            [
                {"Window": key.replace("_", " ").title(), "Return (%)": value}
                for key, value in history["returns_pct"].items()
            ]
        )
        st.dataframe(
            returns_frame,
            hide_index=True,
        )
        st.caption(
            f"Price basis: {history['price_basis']}. Maximum observed drawdown: "
            f"{history['maximum_drawdown']['maximum_drawdown_pct']}%."
        )
        st.caption(
            "Market index benchmark: "
            f"{history['market_index_ticker'] or 'not configured'}."
        )
        st.json(history["benchmark_comparison"])
        st.caption("Equal-weighted sector peer comparison")
        st.json(history["sector_peer_comparison"])

    patterns = analysis["patterns"]
    pattern_rows = [
        {"Pattern family": "Candlestick", **row}
        for row in patterns["candlesticks"]
    ] + [
        {"Pattern family": "Chart structure", **row}
        for row in patterns["chart_structures"]
    ]
    st.subheader("Candlestick and chart-pattern candidates")
    if pattern_rows:
        st.dataframe(
            pd.DataFrame(pattern_rows),
            hide_index=True,
        )
    else:
        render_empty_data("No rule-based pattern candidates were detected in available history.")

    valuation = analysis["valuation"]
    st.subheader("Valuation context")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Multiple": key,
                    "Company": row["subject_value"],
                    "Sector peer median": row["sector_peer_median"],
                    "Peer count": row["peer_count"],
                    "Difference (%)": row["difference_from_peer_median_pct"],
                }
                for key, row in valuation["sector_peer_comparison"].items()
            ]
        ),
        hide_index=True,
    )
    st.write("DCF scenario")
    st.json(valuation["dcf_scenario"])
    if valuation.get("historical_multiples"):
        with st.expander("Stored valuation snapshots"):
            st.dataframe(
                pd.DataFrame(valuation["historical_multiples"]),
                hide_index=True,
            )

    st.subheader("News and earnings event reactions")
    event_rows = analysis["event_reactions"]["events"]
    if event_rows:
        st.dataframe(
            pd.DataFrame(event_rows),
            hide_index=True,
        )
    else:
        render_empty_data("No event with a matching stored price window is available.")
    with st.expander("Data provenance, methodology, and limitations"):
        st.json(result["provenance"])
        st.write("Fundamentals methodology")
        st.write(fundamentals["methodology"])
        st.write("Historical-performance limitations")
        st.write(history["limitations"])
        st.write("Pattern limitations")
        st.write(patterns["limitations"])


def render_stock_analysis(api_url: str, exchange: str) -> None:
    st.caption(
        "Part 2 analytical intelligence: descriptive calculations over provider "
        "data, not trading signals, forecasts, or investment advice."
    )
    mode = st.selectbox(
        "Analysis view",
        [
            "Whole-universe scan",
            "Company analysis",
            "Sector analysis",
            "Compare companies",
        ],
    )

    if mode == "Whole-universe scan":
        price_limit = st.selectbox("Daily bars per company", [260, 500, 1000], index=0)
        if st.button("Run whole-universe scan", icon=":material/search:"):
            with st.spinner("Calculating screens from currently stored provider data..."):
                try:
                    result = get_json(
                        api_url,
                        "/api/analysis/universe",
                        urlencode(
                            {"exchange": exchange, "price_limit": price_limit}
                        ),
                    )
                except DashboardAPIError as exc:
                    st.error(f"Could not run the universe analysis: {exc}")
                else:
                    st.session_state[f"universe_analysis_{exchange}"] = result
        result = st.session_state.get(f"universe_analysis_{exchange}")
        if result:
            coverage = result["coverage"]
            with st.container(horizontal=True):
                st.metric("Supported companies", coverage["supported_companies"], border=True)
                st.metric("With price history", coverage["with_price_history"], border=True)
                st.metric(
                    "With reported fundamentals",
                    coverage["with_fundamental_statements"],
                    border=True,
                )
            st.caption("Screens are independent conditions; no aggregate score is calculated.")
            screen = st.selectbox(
                "Screen",
                list(result["screens"]),
                format_func=lambda value: value.replace("_", " ").title(),
            )
            rows = result["screens"][screen]
            if rows:
                st.dataframe(
                    pd.DataFrame(rows),
                    hide_index=True,
                )
            else:
                render_empty_data("No matching records with the currently available data.")
            with st.expander("Methodology and coverage limitations"):
                st.write(result["methodology"])
                st.write(result["limitations"])
        else:
            render_empty_data("Run a scan to calculate screens over the current stored universe.")
        return

    if mode == "Company analysis":
        with st.form(f"company_analysis_{exchange}", border=False):
            symbol = st.text_input("Ticker symbol", placeholder="For example, INFY")
            timeframe = st.selectbox("Technical timeframe", ["daily", "weekly", "monthly"])
            use_dcf = st.checkbox("Include an assumption-based DCF scenario")
            growth = st.number_input(
                "Annual FCF growth (decimal)", min_value=-0.5, max_value=1.0,
                value=0.1, step=0.01,
            )
            discount = st.number_input(
                "Discount rate (decimal)", min_value=0.001, max_value=1.0,
                value=0.1, step=0.01,
            )
            terminal = st.number_input(
                "Terminal growth rate (decimal)", min_value=-0.05, max_value=0.1,
                value=0.03, step=0.01,
            )
            years = st.number_input(
                "Projection years", min_value=1, max_value=10, value=5, step=1,
            )
            submitted = st.form_submit_button("Analyze company")
        if submitted and symbol.strip():
            params: dict[str, Any] = {"exchange": exchange, "timeframe": timeframe}
            if use_dcf:
                params.update(
                    {
                        "annual_fcf_growth": growth,
                        "discount_rate": discount,
                        "terminal_growth_rate": terminal,
                        "projection_years": years,
                    }
                )
            try:
                result = get_json(
                    api_url,
                    f"/api/companies/{quote(symbol.strip().upper(), safe='')}/analysis",
                    urlencode(params),
                )
            except DashboardAPIError as exc:
                st.error(f"Could not analyze company: {exc}")
            else:
                st.session_state[f"company_analysis_result_{exchange}"] = result
        result = st.session_state.get(f"company_analysis_result_{exchange}")
        if result:
            render_analysis_result(result)
        elif not submitted:
            render_empty_data("Enter a listed ticker and submit to calculate the analysis.")
        return

    if mode == "Sector analysis":
        try:
            sectors = get_json(
                api_url, "/api/sectors", urlencode({"exchange": exchange})
            )["sectors"]
        except DashboardAPIError as exc:
            st.error(f"Could not load sectors: {exc}")
            return
        if not sectors:
            render_empty_data("No sector classifications are stored for this exchange.")
            return
        sector = st.selectbox("Sector", [row["sector"] for row in sectors])
        if st.button("Analyze sector", icon=":material/analytics:"):
            try:
                result = get_json(
                    api_url,
                    f"/api/sectors/{quote(sector, safe='')}/analysis",
                    urlencode({"exchange": exchange}),
                )
            except DashboardAPIError as exc:
                st.error(f"Could not analyze sector: {exc}")
            else:
                st.session_state[f"sector_analysis_{exchange}"] = result
        result = st.session_state.get(f"sector_analysis_{exchange}")
        if result:
            st.caption(
                f"{result['company_count']} companies classified in {result['sector']}."
            )
            st.dataframe(
                pd.DataFrame(result["companies"]),
                hide_index=True,
            )
            with st.expander("Sector comparison limitations"):
                st.write(result["limitations"])
        return

    with st.form(f"company_comparison_{exchange}", border=False):
        symbols = st.text_input(
            "Comma-separated tickers (up to 5)", placeholder="INFY,TCS,WIPRO"
        )
        submitted = st.form_submit_button("Compare")
    if submitted and symbols.strip():
        try:
            result = get_json(
                api_url,
                "/api/compare",
                urlencode({"exchange": exchange, "symbols": symbols}),
            )
        except DashboardAPIError as exc:
            st.error(f"Could not compare companies: {exc}")
        else:
            comparison_rows = []
            for item in result["comparisons"]:
                fundamentals = item["analysis"]["fundamentals"]
                technical = item["analysis"]["technical"]
                comparison_rows.append(
                    {
                        "Symbol": item["company"]["symbol"],
                        "Company": item["company"]["name"],
                        "Sector": item["company"]["sector"],
                        "Fundamental condition": fundamentals["financial_condition"],
                        "Revenue YoY (%)": fundamentals["metrics"].get("revenue_yoy_pct"),
                        "Net margin (%)": fundamentals["metrics"].get("net_margin_pct"),
                        "ROE (%)": fundamentals["metrics"].get("roe_pct"),
                        "P/E": fundamentals["metrics"].get("pe_ratio"),
                        "P/B": fundamentals["metrics"].get("pb_ratio"),
                        "Technical trend": technical.get("trend"),
                        "Price date": item["provenance"]["price_latest_date"],
                    }
                )
            st.dataframe(
                pd.DataFrame(comparison_rows),
                hide_index=True,
            )
            st.caption(
                "Comparisons can mix reporting dates and coverage. Review each "
                "company's source and fiscal periods before interpreting values."
            )


def render_offer(api_url, selected=None):
    st.subheader("IPO financial health and valuation")
    st.caption("Use the latest full financial year from the offer document. Leave unknown amounts blank. Inputs are session-only.")
    slug = selected["provider_id"] if selected else "manual"
    price = (selected.get("issue_price") or selected.get("price_max")) if selected else None
    if price:
        st.caption("Starting price from IPO Guru - " + ("issue price" if selected.get("issue_price") else "upper band") + ". Verify against the offer document.")
    with st.form(f"offer_{slug}"):
        columns = st.columns(2)
        inputs = {}
        for index, (key, label) in enumerate(FIELDS.items()):
            inputs[key] = columns[index % 2].number_input(
                label, value=float(price) if key == "price" and price else None,
                key=f"offer_{slug}_{key}", format="%.4f")
        submitted = st.form_submit_button("Calculate IPO metrics")
    if submitted:
        try:
            result = post_json(api_url, "/api/ipos/analyze", inputs)
        except DashboardAPIError as exc:
            st.error(str(exc))
            return
        st.table([{"Measure": k, "Value": f"{v:,.2f}" if v is not None else "Unavailable"}
                  for k, v in result["metrics"].items()])
        for flag in result["flags"]:
            st.warning(flag)
        review = result["review"]
        st.markdown(f"**IPO risk review · {review['status']}**")
        if review["unavailable_metrics"]:
            st.caption("Unavailable ratios · " + ", ".join(review["unavailable_metrics"]))
        for check in review["checks"]:
            st.write("• " + check)
        if result["missing"]:
            st.caption("Missing inputs - " + ", ".join(result["missing"]))
        st.caption("P/E divides price by EPS. Premium and growth measure percentage change from peer P/E and prior revenue respectively. Margin divides profit by revenue. Ratios require positive denominators. These checks cannot establish investment safety.")


def render_risk(api_url, exchange):
    st.subheader("Stock risk review")
    st.caption("Choose review thresholds for historical prices. Defaults are illustrative. IPO checks are under IPO intelligence.")
    with st.form("risk_review"):
        a, b, c = st.columns(3)
        symbol = a.text_input("Stock symbol", key="risk_symbol").strip().upper()
        volatility = b.number_input("Annual volatility (%)", 0.1, 1000.0, 30.0)
        drawdown = c.number_input("Maximum decline (%)", 0.1, 100.0, 20.0)
        run = st.form_submit_button("Review risk")
    if not run:
        return
    if not symbol:
        st.warning("Enter a stock symbol.")
        return
    try:
        data = get_json(api_url, f"/api/companies/{quote(symbol, safe='')}/risk",
                        urlencode(dict(exchange=exchange, volatility=volatility, drawdown=drawdown)))
    except DashboardAPIError as exc:
        st.error(str(exc))
        return
    st.subheader(f"{symbol} · {exchange} · {data['status']}")
    for flag in data["flags"]:
        st.warning(flag)
    if data["gaps"]:
        st.info("**Evidence to verify**\n\n" + "\n".join("- " + gap for gap in data["gaps"]))
    market = data["market"]
    if "curve" in market:
        st.caption(f"{market['sessions']} returns through {market['as_of']} · {market['basis']} · {market['source']}")
        cols = st.columns(4)
        for col, (label, key) in zip(cols, [
            ("Annual volatility", "annual_volatility_pct"),
            ("Largest decline", "max_drawdown_pct"),
            ("Below peak now", "current_drawdown_pct"),
            ("Worst 5% mean return", "worst_5pct_mean_return"),
        ]):
            col.metric(label, f"{market[key]:.2f}%")
        st.area_chart(pd.DataFrame(market["curve"]), x="date", y="drawdown_pct",
                      y_label="Change from running peak (%)", color="#C55541")
    if data["financials"]:
        with st.expander("Reported financial evidence"):
            st.json(data["financials"])
    model = data["model"]
    st.markdown("**Five-session model check**")
    if model["eligible"]:
        st.write(f"Experimental return estimate {model['return_pct']:+.2f}%")
    else:
        st.write("Estimate withheld. " + model["reason"])
    st.caption(data["interpretation"])
    if "periods" in model:
        st.caption(f"Mean absolute error over {model['periods']} periods · model {model['mae_pp']:.2f} pp · zero-return baseline {model['baseline_mae_pp']:.2f} pp")
        for warning in model["warnings"]:
            st.caption(warning)
    st.caption("These checks cover historical observations. Passing them does not establish investment safety.")
    st.download_button("Download risk review", json.dumps(data, indent=2),
                       "risk-review.json", "application/json", on_click="ignore")


def render_forecast(api_url, exchange):
    st.subheader("Return forecast")
    st.caption("Experimental ridge regression using stored daily prices and news counts. No trading recommendations.")
    with st.form("forecast"):
        symbol = st.text_input("Stock symbol", placeholder="Exchange ticker").strip().upper()
        horizon = st.selectbox("Forecast horizon in sessions", [1, 5])
        run = st.form_submit_button("Run forecast")
    if not run:
        st.info("Choose a listed company with at least 160 stored daily prices.")
        return
    if not symbol:
        st.warning("Enter a stock symbol.")
        return
    try:
        data = get_json(api_url, f"/api/companies/{quote(symbol, safe='')}/forecast",
                        urlencode({"exchange": exchange, "horizon": horizon}))
    except DashboardAPIError as exc:
        st.error(str(exc))
        return
    if not data["available"]:
        st.info(data["reason"])
        return
    st.subheader(f"{symbol} · {exchange} · {data['as_of']}")
    st.caption(f"{data['training_samples']} training examples · {data['basis']} · {horizon} session horizon")
    for warning in data["warnings"]:
        st.warning(warning)
    a, b, c = st.columns(3)
    a.metric("Estimated return", f"{data['return_pct']:+.2f}%")
    b.metric("Mean absolute error", f"{data['mae_pp']:.2f} pp")
    c.metric("Zero-return baseline error", f"{data['baseline_mae_pp']:.2f} pp")
    history = pd.DataFrame(data["history"])
    st.subheader("Walk-forward results")
    st.caption(f"{len(history)} non-overlapping periods · Direction matched {data['direction_match_pct']:.1f}% · Root mean square error {data['rmse_pp']:.2f} percentage points")
    st.line_chart(history, x="end", y=["forecast", "actual"], y_label="Return (%)")
    with st.expander("How the estimate was calculated"):
        st.write(f"Training mean {data['training_mean_pct']:+.3f}% plus the contributions below.")
        st.dataframe(pd.DataFrame(data["contributions_pp"].items(), columns=["Input", "Percentage points"]), hide_index=True)
        st.caption("News counts use publication dates. Missing coverage looks like zero reports. Contributions are associations. Revised data can change historical results.")
        st.dataframe(history, hide_index=True)
    st.download_button("Download evaluation CSV", history.to_csv(index=False), "forecast.csv", "text/csv")


def render_ipo_intelligence(api_url: str) -> None:
    st.subheader("Indian IPO calendar, GMP, and subscription")
    st.markdown(
        "Data by [IPO Guru](https://www.ipoguru.in/). Grey-market premium is "
        "unofficial and unregulated; it is not an exchange price or a forecast."
    )
    try:
        payload = get_json(api_url, "/api/ipos")
    except DashboardAPIError as exc:
        st.error(f"Could not load the IPO calendar: {exc}")
        return
    status = payload.get("sync_status") or {}
    with st.container(horizontal=True):
        st.metric("Stored IPOs", len(payload["ipos"]), border=True)
        st.metric("IPO Guru API configured", "Yes" if payload["source_configured"] else "No", border=True)
        st.metric("Last calendar sync", status.get("checked_at") or "Not synced", border=True)
    if not payload["source_configured"]:
        st.info(
            "Set IPOGURU_API_KEY to collect the IPO calendar and current GMP. "
            "The API key is optional and is never sent to the browser."
        )
    if st.button(
        "Refresh IPO calendar",
        icon=":material/sync:",
        disabled=not payload["source_configured"],
    ):
        try:
            result = post_json(api_url, "/api/ipos/sync", {})
        except DashboardAPIError as exc:
            st.error(f"Could not refresh the IPO calendar: {exc}")
        else:
            st.success(
                f"IPO calendar refreshed: {result.get('ipos_saved', 0)} records saved."
            )
            payload = get_json(api_url, "/api/ipos")

    ipos = payload["ipos"]
    if not ipos:
        render_empty_data("No IPO records have been synced from IPO Guru yet.")
        render_offer(api_url)
        return
    frame = pd.DataFrame(ipos)
    display_columns = [
        column
        for column in (
            "name", "board", "status", "open_date", "close_date", "listing_date",
            "price_min", "price_max", "issue_price", "subscription_total",
            "gmp_price", "gmp_percentage", "gmp_updated_at",
        )
        if column in frame.columns
    ]
    st.dataframe(
        frame[display_columns].rename(
            columns={
                "name": "Company",
                "board": "Board",
                "status": "Status",
                "open_date": "Opens",
                "close_date": "Closes",
                "listing_date": "Listing date",
                "price_min": "Price min",
                "price_max": "Price max",
                "issue_price": "Issue price",
                "subscription_total": "Subscription (x)",
                "gmp_price": "GMP",
                "gmp_percentage": "GMP (%)",
                "gmp_updated_at": "GMP updated (UTC)",
            }
        ),
        hide_index=True,
    )
    labels = {
        f"{row['name']} ({row['status'] or 'status unavailable'})": row["provider_id"]
        for row in ipos
    }
    slug = st.selectbox("IPO details", list(labels.values()), format_func=lambda value: next(
        label for label, item_slug in labels.items() if item_slug == value
    ))
    selected = next(row for row in ipos if row["provider_id"] == slug)
    if st.button("Refresh detailed IPO information", key=f"refresh_ipo_details_{slug}"):
        try:
            details = post_json(
                api_url,
                f"/api/ipos/{quote(slug, safe='')}/details/refresh",
                {},
            )
        except DashboardAPIError as exc:
            st.error(f"Could not refresh detailed IPO information: {exc}")
        else:
            st.session_state[f"ipo_details_{slug}"] = details["data"].get(
                "ipo_details", details["data"]
            )
    saved_details = st.session_state.get(f"ipo_details_{slug}") or selected[
        "data"
    ].get("ipo_details")
    if saved_details:
        with st.expander("Provider IPO details, financials, risks, and offer documents"):
            st.json(saved_details)
    render_offer(api_url, selected)
    gmp, subscription = st.columns(2)
    with gmp:
        st.write(f"Latest GMP: {selected['gmp_price'] if selected['gmp_price'] is not None else 'Unavailable'}")
        st.write(f"Updated at: {selected['gmp_updated_at'] or 'Unavailable'}")
        if st.button("Refresh GMP history", key=f"refresh_gmp_{slug}"):
            try:
                post_json(
                    api_url,
                    f"/api/ipos/{quote(slug, safe='')}/gmp-history/refresh",
                    {},
                )
                get_json.clear()
            except DashboardAPIError as exc:
                st.error(f"Could not refresh GMP history: {exc}")
    with subscription:
        st.write(
            "Current total subscription: "
            f"{selected['subscription_total'] if selected['subscription_total'] is not None else 'Unavailable'}"
        )
        if st.button("Refresh category subscription", key=f"refresh_subscription_{slug}"):
            try:
                post_json(
                    api_url,
                    f"/api/ipos/{quote(slug, safe='')}/subscription/refresh",
                    {},
                )
                get_json.clear()
            except DashboardAPIError as exc:
                st.error(f"Could not refresh category subscription: {exc}")
        if st.button("Refresh subscription history (Pro)", key=f"refresh_subscription_history_{slug}"):
            try:
                post_json(
                    api_url,
                    f"/api/ipos/{quote(slug, safe='')}/subscription-history/refresh",
                    {},
                )
                get_json.clear()
            except DashboardAPIError as exc:
                st.error(f"Could not refresh subscription history: {exc}")
    try:
        gmp_history = get_json(
            api_url, f"/api/ipos/{quote(slug, safe='')}/gmp-history"
        )["history"]
        subscription_history = get_json(
            api_url, f"/api/ipos/{quote(slug, safe='')}/subscription-history"
        )["history"]
    except DashboardAPIError as exc:
        st.error(f"Could not load IPO metric history: {exc}")
    else:
        if gmp_history:
            st.subheader("Stored GMP history")
            st.dataframe(
                pd.DataFrame(gmp_history),
                hide_index=True,
            )
        if subscription_history:
            st.subheader("Stored subscription snapshots")
            st.dataframe(
                pd.DataFrame(subscription_history),
                hide_index=True,
            )
    for limitation in payload["limitations"]:
        st.caption(limitation)


def render_data_status(api_url: str, status: dict[str, Any]) -> None:
    st.subheader("Data source and update status")
    st.write(f"Provider: {status['provider']}")
    st.write(f"Provider configured: {'Yes' if status['provider_configured'] else 'No'}")
    benchmarks = status["configured_benchmarks"]
    st.write(
        "Index benchmark symbols: "
        + (
            ", ".join(f"{exchange}={ticker}" for exchange, ticker in benchmarks.items())
            if benchmarks
            else "Not configured"
        )
    )
    st.write(f"Automatic updates enabled: {'Yes' if status['auto_update_enabled'] else 'No'}")
    st.write(f"Exchanges: {', '.join(status['configured_exchanges'])}")
    usage = status["daily_api_credit_usage"]
    st.write(
        "Provider API call credits used today: "
        f"{usage['api_call_credits']} / {usage['daily_budget'] or 'not used'}"
    )
    ipo_usage = status["ipo_daily_request_usage"]
    st.write(f"IPO provider: {status['ipo_provider']}")
    st.write(
        "IPO provider configured: "
        f"{'Yes' if status['ipo_provider_configured'] else 'No'}"
    )
    st.write(
        "IPO API requests used today: "
        f"{ipo_usage['api_call_credits']} / {ipo_usage['daily_budget'] or 'not used'}"
    )
    for limitation in status["source_limitations"]:
        st.caption(limitation)
    if not status["provider_configured"]:
        st.warning(
            "EODHD enrichment is disabled. Public exchange files "
            "can update without a provider token.",
        )
    if status.get("exchange_reports"):
        st.subheader("Exchange report checks")
        st.json(status["exchange_reports"])
    st.subheader("Recent sync runs")
    try:
        runs = get_json(api_url, "/api/sync-runs", urlencode({"limit": 30}))["runs"]
    except DashboardAPIError as exc:
        st.error(f"Could not load sync history: {exc}")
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
        )
    else:
        render_empty_data("No data synchronization has run yet.")


api_url = _api_url()

st.title("MarketMind AI")

st.caption("Indian equities · Market monitoring and research")


try:
    status = get_json(api_url, "/api/status")
    exchanges = status["configured_exchanges"]

except DashboardAPIError as exc:
    st.error(
        f"{exc} Start the backend with `python -m marketmind.api`.",
    )
    st.stop()


with st.sidebar:
    st.subheader("Market")
    exchange = st.radio("Exchange", exchanges, horizontal=True)
    if status.get("public_updates"):
        st.caption("Daily exchange reports · Checked hourly while the API runs")
        report = status["exchange_reports"].get(exchange, {})
        if report.get("error"):
            st.warning(report["error"])
        elif report.get("checked"):
            st.caption("Last check " + report["checked"])
        else:
            st.caption("Checking exchange files…")
    elif not status["provider_configured"]:
        st.caption("Using saved prices. Automatic checks are disabled.")
    if status["provider_configured"] and st.button(
        "Sync EODHD data",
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
            st.error(f"Could not start synchronization: {exc}")


section = st.segmented_control(
    "Dashboard section",
    [
        "Market overview",
        "Companies",
        "Company details",
        "Stock & IPO analysis",
        "ML forecasts",
        "Risk review",
        "IPO intelligence",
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

elif section == "Stock & IPO analysis":
    render_stock_analysis(api_url, exchange)

elif section == "Risk review":
    render_risk(api_url, exchange)

elif section == "ML forecasts":
    render_forecast(api_url, exchange)

elif section == "IPO intelligence":
    render_ipo_intelligence(api_url)

elif section == "News and announcements":
    render_news(api_url, exchange)

else:
    render_data_status(api_url, status)


task_state = st.session_state.get("sync_job_id")

if task_state:
    try:
        task = get_json(api_url, "/api/sync/current")["task"]
    except DashboardAPIError as exc:
        st.error(f"Could not check synchronization status: {exc}")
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
