# MarketMind AI

MarketMind AI is a local-first financial data collection, analysis, IPO
intelligence, and market monitoring application. It contains a SQLite-backed
data pipeline, a JSON HTTP API, and a Streamlit dashboard. Its analyses are
descriptive and assumption-driven; it does not produce machine-learning
predictions, trading signals, or investment recommendations.

## Project structure

```text
MarketMind-AI/
|-- .env.example
|-- .gitignore
|-- README.md
|-- pyproject.toml
|-- requirements.txt
|-- streamlit_app.py
|-- marketmind/
|   |-- __init__.py
|   |-- api.py
|   |-- cli.py
|   |-- config.py
|   |-- db.py
|   |-- analytics/
|   |   |-- __init__.py
|   |   |-- fundamentals.py
|   |   |-- historical.py
|   |   |-- patterns.py
|   |   |-- technical.py
|   |   `-- valuation.py
|   |-- providers/
|   |   |-- __init__.py
|   |   |-- base.py
|   |   |-- eodhd.py
|   |   `-- ipoguru.py
|   `-- services/
|       |-- __init__.py
|       |-- analysis.py
|       |-- ingestion.py
|       |-- ipos.py
|       `-- monitoring.py
`-- tests/
    |-- test_api_dashboard.py
    |-- test_data_pipeline.py
    |-- test_eodhd_provider.py
    |-- test_fundamental_analysis.py
    |-- test_historical_analysis.py
    |-- test_ipo_integration.py
    |-- test_pattern_analysis.py
    |-- test_technical_analysis.py
    `-- test_valuation_analysis.py
```

The local Python environment, `.env`, SQLite database, and Python cache files
are excluded from version control.

## Technology

- Python 3.10+; verified in this workspace with Python 3.14.6.
- SQLite for local persistence; no database server is required.
- Python standard library for HTTP API, provider requests, scheduling, and
  SQLite access.
- Streamlit for the interactive dashboard.
- Apache ECharts through Streamlit for price and sector charts.

## Financial data source

The implemented provider is EOD Historical Data (EODHD). It is used for:

- Exchange symbol lists.
- Daily OHLCV history, including adjusted close where returned by the source.
- Company profile, sector/industry, valuation highlights, and fundamentals.
- Annual and quarterly financial statements.
- Company-associated financial news and earnings-calendar actuals/estimates.

The adapter calls the documented EODHD [exchange-symbol list],
[end-of-day], [fundamentals], [news], and [earnings calendar] APIs. Its
coverage and history depend on the specific exchange, endpoint, and account
plan. The default configured exchange is `NSE`; change
`MARKETMIND_EXCHANGES` to exchange code(s) covered by your account.

**Licensing matters:** an API token alone does not grant every display or
redistribution right. EODHD's [current terms] restrict non-professional use
and prohibit displaying or redistributing information under that category.
Because this app renders provider data, obtain an account/license that
explicitly permits the intended display and use before populating it; do not
expose it to other users or publish it without the required rights. Confirm
the current exchange coverage, endpoint access, quotas, and terms with EODHD.

The shared EODHD `demo` token is limited to sample tickers. It was verified
against AAPL.US price history, fundamentals/statements, and news, but it does
not permit exchange-symbol-list access (the live listing request returned
HTTP 403). It is not a substitute for an entitled API token and is not
configured by default. Demo responses were not written to the project database.

No NSE/BSE pages are scraped. Official exchange market data has access,
automation, and licensing conditions; this project uses the provider API
instead. Company-associated news is not represented as an official issuer or
exchange filing.

Indian IPO calendar, current GMP, and aggregate subscription data use the
optional IPO Guru v2 API. Its API requires a server-side key and visible
attribution on each screen that shows its data. Category-level subscription
and daily GMP history require at least the Standard plan; daily subscription
history requires Pro. Current GMP is an unofficial grey-market indication,
not an exchange quote, regulated valuation, or forecast. No IPO tracker pages
are scraped.

Market-index comparisons are optional. Configure a provider-confirmed EODHD
index ticker for each exchange in `MARKETMIND_BENCHMARK_SYMBOLS`; no index is
assumed when no entitled ticker is configured. Sector-relative returns use a
descriptive equal-weighted basket of currently classified peers, not an
official sector index.

## Configure and run

Use two PowerShell terminals from the repository root.

### 1. Install the dashboard dependency

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

The checked-in Python package is otherwise standard-library-only. If using the
existing project environment, run its `venv\Scripts\python.exe` directly.

### 2. Configure the provider

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set `EODHD_API_TOKEN` to a token covered by an appropriate
license. Optionally set `IPOGURU_API_KEY` from the IPO Guru developer portal
for India IPO calendar/GMP data. Keep `.env` private; it is ignored by Git.
Adjust provider budgets only to match the corresponding plan and API quotas.
For market-index comparisons, set `MARKETMIND_BENCHMARK_SYMBOLS` using exact
provider symbols in `EXCHANGE=TICKER.INDX` format; leave it blank if you do not
have an entitled index ticker.

### 3. Start the backend

```powershell
.\venv\Scripts\python.exe -m marketmind.api
```

The API listens on `http://127.0.0.1:8000` by default. With a configured
provider token, the automatic updater starts after five seconds, refreshes the
exchange universe, and updates a bounded batch of due symbols. With an IPO
Guru key it also refreshes the IPO calendar daily. It repeats at
`MARKETMIND_UPDATE_INTERVAL_HOURS`. The default EODHD budget is 19 API-call
credits per UTC day, and the default batch is one company per cycle. EODHD
charges 1 credit for exchange listings, 1 for EOD history, 10 for fundamentals,
5 for news, 1 for the earnings calendar, and 1 for each configured market
index history. The updater reserves credits before calls and stops before a
request would exceed the configured budget. IPO Guru requests use a separate
daily request budget (default 10); the external API also enforces its plan's
rate and scope limits.

### 4. Start the dashboard

In another terminal:

```powershell
.\venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

Open the local URL printed by Streamlit (normally `http://localhost:8501`).
Set `MARKETMIND_API_URL` if the backend is listening at a different local URL.
The dashboard reads only the backend API; provider credentials stay on the
backend.

### Useful CLI commands

```powershell
.\venv\Scripts\python.exe -m marketmind.cli init-db
.\venv\Scripts\python.exe -m marketmind.cli status
.\venv\Scripts\python.exe -m marketmind.cli sync --exchange NSE --scope universe
.\venv\Scripts\python.exe -m marketmind.cli sync --exchange NSE --scope all --limit 5
```

`universe` refreshes the active symbol list. `all` also pulls due data for a
bounded number of companies. The initial daily history request asks for up to
five years; later requests overlap the latest stored week to account for late
updates. Prices are refreshed daily, fundamentals every seven days, and news
daily. A larger paid request plan can be reflected in the local budget setting.
Earnings are refreshed every 30 days; each request covers five years of past
and 180 days of scheduled events for one company.

## Database

By default, the SQLite file is `data/marketmind.sqlite3` (override with
`MARKETMIND_DB_PATH`).

| Table | Contents |
|---|---|
| `companies` | Exchange, symbol, name, currency, security type, sector/industry, active status, provider and last-seen timestamp. |
| `prices` | Daily OHLCV, adjusted close when supplied, source, and fetch timestamp; unique by exchange/symbol/trading date. |
| `benchmark_prices` | Separately keyed EODHD index OHLCV history configured per exchange; no market index is assumed when none is configured. |
| `fundamentals` | Dated provider snapshots with normalized headline metrics and the retained provider fields as JSON. |
| `financial_statements` | Annual and quarterly income statement, balance sheet, and cash-flow periods with provider-reported fields. |
| `announcements` | Provider-sourced company news, publication time, headline, summary, URL, publisher, and fetch timestamp. These are not asserted to be official exchange filings. |
| `earnings_events` | EODHD report dates, fiscal period dates, market timing, actual/estimated EPS, and source/fetch timestamps. |
| `ipo_events` | IPO Guru issue details, dates, source/status, offer terms, current GMP/subscription fields, original response JSON, and fetch timestamp. |
| `ipo_metric_history` | Timestamped provider GMP and category subscription snapshots, including source payloads. |
| `sync_runs` | Per-exchange run status, row counts, rejected rows, timings, and explicit error text. |
| `provider_usage` | Per-source daily API-call credits and configured budget, reserved atomically before requests. |
| `refresh_state` | Per-company/per-dataset refresh timestamps and success/failure status for scheduled updates. |
| `global_refresh_state` | Daily refresh state for non-company datasets such as index prices and the IPO calendar. |

Foreign keys, unique keys, SQLite WAL mode, parameterized queries, and
transactional upserts are used. Invalid OHLC rows (bad dates, non-finite or
non-positive prices, inconsistent high/low ranges, and invalid volume) are
rejected and counted rather than silently stored.

## Analysis methodology

- Technical indicators use stored daily OHLCV; weekly/monthly bars are
  aggregated from those daily observations. Moving averages, RSI, MACD,
  Bollinger bands, ATR/ADX, stochastic, relative volume, and momentum are
  reported only when enough valid observations exist. Pattern and breakout
  outputs are rule-based candidates, not forecasts; confirmation dates do not
  precede when the necessary observations become available.
- Historical returns use provider adjusted close only when it is complete for
  the price series; otherwise they use close-only returns and label that
  limitation. Windows are trading sessions (21, 63, 126, 252, 756, and 1,260);
  annualized volatility uses sample standard deviation of daily returns
  multiplied by `sqrt(252)`. Drawdown is measured from the running price peak.
- Fundamental ratios and growth rates are calculated from fields present in
  provider fundamentals/statements. Missing denominators, provider fields,
  or comparable peer data remain unavailable. Peer P/E, P/B, and
  EV/EBITDA comparisons use the median of positive available peer values and
  exclude the company being compared.
- The optional DCF is a scenario: explicit annual FCF growth projects reported
  positive FCF for 1–10 years; terminal value uses the Gordon-growth formula
  and is discounted alongside the projected cash flows. Equity value is
  unavailable without reported debt and cash, and per-share value additionally
  requires shares outstanding. Results are sensitive to assumptions and are
  not forecasts, target prices, or investment advice.
- News and earnings event windows compare observed session returns to a
  preceding close when event timing supports it. These associations do not
  establish causality. Current industry classifications and company universe
  are used for sector/market screens; historical membership snapshots are not
  available.

## Backend API

The local JSON API exposes:

| Route | Purpose |
|---|---|
| `GET /api/health` | Backend health. |
| `GET /api/status` | Provider configuration, exchange configuration, API-credit usage, and update settings. |
| `GET /api/exchanges` | Configured exchanges. |
| `GET /api/overview?exchange=NSE` | Company coverage, latest date, daily movers, volume leaders, and equal-weighted sector movement. |
| `GET /api/companies?exchange=NSE&search=&sector=&limit=250&offset=0` | Searchable/paginated active company universe. |
| `GET /api/companies/{symbol}?exchange=NSE` | Company profile, stored fundamentals, and recent company news. |
| `GET /api/companies/{symbol}/prices?exchange=NSE&limit=500` | Daily history. |
| `GET /api/companies/{symbol}/fundamentals?exchange=NSE` | Fundamentals snapshots. |
| `GET /api/companies/{symbol}/statements?exchange=NSE&limit=200&offset=0` | Paginated annual/quarterly statements. |
| `GET /api/companies/{symbol}/announcements?exchange=NSE` | Company-associated news. |
| `GET /api/announcements?exchange=NSE&symbol=&limit=100` | Recent provider-sourced news. |
| `GET /api/companies/{symbol}/analysis?exchange=NSE&timeframe=daily` | Database-backed fundamentals, daily/weekly/monthly technical indicators, pattern candidates, historical returns/risk, peer multiples, and descriptive news/earnings event windows. Optional complete DCF assumption query fields: `annual_fcf_growth`, `discount_rate`, `terminal_growth_rate`, `projection_years`. |
| `GET /api/analysis/universe?exchange=NSE&price_limit=260` | Whole active-universe screens for fundamentals, trends, unusual volume, relative valuation, performance, and risk observations, with data coverage counts. |
| `GET /api/sectors/{sector}/analysis?exchange=NSE` | Reported fundamentals and risk observations for stored sector peers. |
| `GET /api/compare?exchange=NSE&symbols=INFY,TCS` | Side-by-side company analyses for up to five symbols. |
| `GET /api/ipos?status=Open` | Stored IPO Guru calendar/current GMP and aggregate subscription fields. |
| `GET /api/ipos/{slug}` | Stored IPO terms and any refreshed detailed IPO response. |
| `GET /api/ipos/{slug}/gmp-history` | Stored GMP observations. |
| `GET /api/ipos/{slug}/subscription` | Stored current category subscription observations. |
| `GET /api/ipos/{slug}/subscription-history` | Stored day-wise subscription history when the plan supplies it. |
| `GET /api/sync-runs` | Recent collection runs. |
| `GET /api/sync/current` | Most recent manual background sync task. |
| `POST /api/sync` | Start a manual local-only sync (`{"exchange":"NSE","scope":"all"}`). |
| `POST /api/ipos/sync` | Refresh the IPO calendar (loopback only). |
| `POST /api/ipos/{slug}/details/refresh` | Refresh IPO details/financial disclosures subject to provider plan scope (loopback only). |
| `POST /api/ipos/{slug}/gmp-history/refresh` | Refresh source GMP history subject to provider plan scope (loopback only). |
| `POST /api/ipos/{slug}/subscription/refresh` | Refresh current category subscription subject to provider plan scope (loopback only). |
| `POST /api/ipos/{slug}/subscription-history/refresh` | Refresh day-wise subscription history subject to provider plan scope (loopback only). |

Manual sync is restricted to loopback clients. The server binds to loopback by
default; do not expose the unauthenticated read API publicly.

## Dashboard functionality

- Market overview KPIs, latest stored market date, largest observed daily
  advances/declines, volume leaders, and sector movement.
- Searchable and paginated company listings, with available company and
  industry classifications.
- Company detail pages with stored fundamentals, provider financial
  statements, daily price charts, OHLCV rows, and attributed news.
- Company/sector comparison, whole-active-universe screens, adjusted
  historical returns and risk measures, technical indicators, heuristic
  candlestick/chart structures, valuation peer context, and event-study windows.
- Indian IPO calendar, current GMP/aggregate subscription, and optional
  provider-plan-gated category/history refreshes with visible IPO Guru credit.
- Data source status, daily API-credit usage, and explicit sync run/error history.
- Manual update actions when the corresponding provider token is configured.

An empty view means the database has not collected that data, the provider has
not returned it, or the configured plan does not include that endpoint. The app
does not generate sample financial values or fill missing data with estimates.

## Tests

Run the local unit and integration suite:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

The suite covers provider response normalization using a local HTTP fixture,
daily request-budget enforcement, OHLC validation, database upserts and
deactivation, multi-period statement/news/earnings persistence, IPO API auth
and snapshot storage, formula/pattern edge cases, benchmark handling,
monitoring summaries, analysis/API behavior, and Streamlit rendering against a
temporary live API and SQLite database. Tests do not require paid data keys.

## Current limitations

- Live exchange listings and the default NSE data path require an EODHD token
  with suitable endpoint coverage. The shared demo token cannot list exchanges.
- Exchange and endpoint coverage, real-time delay, history depth, and call
  quota vary by provider plan. The app collects end-of-day data, not a
  guaranteed real-time feed.
- The live demo feed verified prices, fundamentals/statements, and news for
  AAPL.US. The full exchange-list endpoint could not be live-verified with the
  demo token; its request/normalization path is covered by local fixture tests.
- No official NSE/BSE corporate-announcement feed is implemented. Collected
  company-associated news is attributed to its publisher and is not treated as
  an official filing or as the cause of a stock movement.
- A configured license must permit rendering the provider's data in this
  dashboard. No public redistribution or multi-user access is enabled.
- Automatic collection is bounded by the local daily call budget. Full
  enrichment of a large exchange takes multiple cycles; companies without
  recent collection retain visibly missing/stale data rather than fabricated
  values.
- IPO Guru API keys are not included. The free plan exposes calendar, current
  GMP, and aggregate subscription; category subscription and historical data
  can return plan-scope errors unless the key has the required paid plan.
- NSE/BSE do not publish grey-market premium as official exchange data. IPO
  Guru describes GMP as unofficial and aggregates public trackers; source
  timestamps and attribution are shown, but values can be stale or disagree.
- Company and sector histories use current provider classifications; historical
  point-in-time universe/sector membership is not available, so universe and
  peer screens can contain survivorship/classification bias.
- The default benchmark list is empty because a valid EODHD index ticker and
  display entitlement must be confirmed for the user's plan. Without it,
  index-relative metrics remain unavailable; a sector basket is not presented
  as an official market index.
- Price history and financial statements may be revised by their providers;
  no point-in-time vintage store is implemented. Historical event-window
  associations are descriptive and do not establish causality.
- Banking/financial-sector ratios are calculated only where the provider
  supplies the required fields. Intraday bars/VWAP, formal exchange filings,
  and complete issuer event histories are unavailable unless separately
  licensed and provided.
- No machine-learning models, trading signals, execution, or Part 3 analysis
  are implemented.

[exchange-symbol list]: https://eodhd.com/financial-apis/exchanges-api-list-of-tickers-and-trading-hours
[end-of-day]: https://eodhd.com/financial-apis/api-for-historical-data-and-volumes
[fundamentals]: https://eodhd.com/financial-apis/stock-etfs-fundamental-data-feeds
[news]: https://eodhd.com/financial-apis/stock-market-financial-news-api
[earnings calendar]: https://eodhd.com/financial-apis/calendar-upcoming-earnings-ipos-and-splits
[current terms]: https://eodhd.com/financial-apis/terms-conditions
