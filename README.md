# MarketMind AI

MarketMind AI Part 1 is a local-first financial data collection and market
monitoring application. It contains a SQLite-backed data pipeline, a JSON HTTP
API, and a Streamlit dashboard. It does not produce investment advice,
technical trading signals, IPO recommendations, or price predictions.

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
|   |-- providers/
|   |   |-- __init__.py
|   |   |-- base.py
|   |   `-- eodhd.py
|   `-- services/
|       |-- __init__.py
|       |-- ingestion.py
|       `-- monitoring.py
`-- tests/
    |-- test_api_dashboard.py
    |-- test_data_pipeline.py
    `-- test_eodhd_provider.py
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
- Company-associated financial news.

The adapter calls the documented EODHD [exchange-symbol list],
[end-of-day], [fundamentals], and [news] APIs. Its coverage and history depend
on the specific exchange, endpoint, and account plan. The default configured
exchange is `NSE`; change `MARKETMIND_EXCHANGES` to the exchange code(s) that
your account is entitled to access.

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
license. Keep `.env` private; it is ignored by Git. Adjust the exchange and
API-call-credit budget only to match your account's coverage and quota.

### 3. Start the backend

```powershell
.\venv\Scripts\python.exe -m marketmind.api
```

The API listens on `http://127.0.0.1:8000` by default. With a configured
provider token, the automatic updater starts after five seconds, refreshes the
exchange universe, and updates a bounded batch of due symbols. It repeats at
`MARKETMIND_UPDATE_INTERVAL_HOURS`. The default budget is 18 API-call credits
per UTC day, and the default batch is one company per cycle. EODHD currently
charges 1 credit for exchange listings, 1 for EOD history, 10 for fundamentals,
and 5 for news; attempted calls consume credits even if they fail. The updater
stops provider calls before a request would exceed the configured budget.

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

## Database

By default, the SQLite file is `data/marketmind.sqlite3` (override with
`MARKETMIND_DB_PATH`).

| Table | Contents |
|---|---|
| `companies` | Exchange, symbol, name, currency, security type, sector/industry, active status, provider and last-seen timestamp. |
| `prices` | Daily OHLCV, adjusted close when supplied, source, and fetch timestamp; unique by exchange/symbol/trading date. |
| `fundamentals` | Dated provider snapshots with normalized headline metrics and the retained provider fields as JSON. |
| `financial_statements` | Annual and quarterly income statement, balance sheet, and cash-flow periods with provider-reported fields. |
| `announcements` | Provider-sourced company news, publication time, headline, summary, URL, publisher, and fetch timestamp. These are not asserted to be official exchange filings. |
| `sync_runs` | Per-exchange run status, row counts, rejected rows, timings, and explicit error text. |
| `provider_usage` | UTC-day API-call credits consumed and configured credit budget, reserved atomically before provider requests. |
| `refresh_state` | Per-company/per-dataset refresh timestamps and success/failure status for scheduled updates. |

Foreign keys, unique keys, SQLite WAL mode, parameterized queries, and
transactional upserts are used. Invalid OHLC rows (bad dates, non-finite or
non-positive prices, inconsistent high/low ranges, and invalid volume) are
rejected and counted rather than silently stored.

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
| `GET /api/sync-runs` | Recent collection runs. |
| `GET /api/sync/current` | Most recent manual background sync task. |
| `POST /api/sync` | Start a manual local-only sync (`{"exchange":"NSE","scope":"all"}`). |

Manual sync is restricted to loopback clients. The server binds to loopback by
default; do not expose the unauthenticated read API publicly.

## Dashboard functionality

- Market overview KPIs, latest stored market date, largest observed daily
  advances/declines, volume leaders, and sector movement.
- Searchable and paginated company listings, with available company and
  industry classifications.
- Company detail pages with stored fundamentals, provider financial
  statements, daily price charts, OHLCV rows, and attributed news.
- Data source status, daily API-credit usage, and explicit sync run/error history.
- Manual update action when a provider token is configured.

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
deactivation, multi-period statement/news persistence, monitoring summaries,
API behavior, and Streamlit dashboard rendering against a temporary live API
and SQLite database. Tests do not require a paid market-data key.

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
- This is Part 1 only. Fundamental/technical analysis, valuation conclusions,
  IPO intelligence, predictions, and trading signals are not implemented.

[exchange-symbol list]: https://eodhd.com/financial-apis/exchanges-api-list-of-tickers-and-trading-hours
[end-of-day]: https://eodhd.com/financial-apis/api-for-historical-data-and-volumes
[fundamentals]: https://eodhd.com/financial-apis/stock-etfs-fundamental-data-feeds
[news]: https://eodhd.com/financial-apis/stock-market-financial-news-api
[current terms]: https://eodhd.com/financial-apis/terms-conditions
