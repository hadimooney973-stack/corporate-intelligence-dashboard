# Corporate Intelligence & Financial Analytics Platform

Explore SEC financial statements and 14 financial calculations in a Streamlit dashboard
with Plotly charts, a local SQLite database and filing-level source links.

## Local setup

Install Python 3.12 and Git, then run from the project root:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app.py
```

Open the local URL printed by Streamlit (normally http://localhost:8501). Stop the server with Ctrl+C. SQLite is provided by Python's standard library; no database server or API key is needed.

## Development checks

```bash
python -m pytest
ruff check .
ruff format --check .
```

## Architecture

- `app.py` is the Streamlit entry point.
- `src/corporate_intelligence/ui/` owns presentation. Streamlit keeps the initial interface simple; the theme is configured in `.streamlit/config.toml`.
- `data/` retrieves SEC data with Requests. `database/` persists statement lines and filing metadata with SQLAlchemy and SQLite.
- `analytics/` calculates financial metrics independently of storage and the UI. `forecasting/` is reserved for later models.
- Plotly is installed for future interactive charts.
- The src layout and editable installation make imports consistent during development. `pyproject.toml` owns dependency ranges and tool settings; `requirements.txt` installs the project and development tools.
- Pytest checks imports and renders the dashboard using Streamlit's test runner. Ruff handles linting and formatting.

Keep secrets in environment variables or untracked Streamlit secrets, and never commit local databases.

## Phase 6 · Peer Comparison

From the activated environment, configure SEC_USER_AGENT as described below and run the
following commands to reproduce the local comparison universe. Reimport existing issuers
once to populate the new SEC industry table. The database and contact stay local.

```bash
python -m corporate_intelligence.database AAPL MSFT GOOGL AMZN NVDA DELL SMCI AMD INTC ORCL ADBE CPNG CHWY W META SNAP PINS
python -m streamlit run app.py
```

Choose **Peer Comparison**, a primary company and up to five other issuers. Matching
industries appear first. Change the chart metric, reporting frequency, ending-date range
or snapshot to explore 24 measures. The CSV contains the selected companies' history in
raw USD, fractional rates and multiples, plus each metric's benchmark and contributor count.
Inspect the filing links under the table to check exact dates and sources.

The industry median uses all other local issuers with the same four-digit SEC Standard
Industrial Classification (SIC) as the primary company. Each CIK contributes once, even
with multiple tickers. Changing the visible competitors does not change membership.
Each metric needs two nonmissing peers in the interval. Differences in rates use percentage
points. Dollar and multiple differences use the original units.

Annual reports align by calendar year of the period end. Standalone quarters align by
calendar quarter of the period end. A company with multiple closes in a bucket contributes
the latest one. Fiscal periods can cover different months. The snapshot initially favors
the latest primary period with complete chart coverage. Earlier observations can inform
growth or return calculations. Current classifications apply to historical data, and the
small local sample is not representative of the entire industry.

## Phase 5 · Interactive dashboard

Run `python -m streamlit run app.py` from the repository root. The company selector searches
tickers and issuer names in the local database. To populate or refresh it, run the Phase 4
import command below, then reload the dashboard. Set FINANCIAL_DB to use a different file.

Use Company Overview for earnings and margins. Income Statement, Balance Sheet and Cash Flow
Statement show selected standardized filing lines. Financial Ratios and Historical Performance
use the calculations in [Financial metrics](FINANCIAL_METRICS.md).

- Period ending filters by inclusive fiscal closing dates. KPIs refer to the latest visible
  period. YoY comparisons and trailing calculations can use earlier data outside the range.
- Revenue breakdown allocates revenue across cost of revenue, calculated residual operating
  costs and operating income. Expense categories depend on SEC tags and can be incomplete.
- Charts show gaps and tables show dashes for missing observations. A reported zero remains
  zero. Quarterly views omit cumulative flows and do not generate a fourth quarter.
- Export CSV downloads all standardized source lines for the selected issuer, frequency
  and range in raw USD, including accession numbers, tags and SEC URLs. The filing links
  are also available under SEC filings & data sources.

## Phase 4 · SQLite and financial analytics

Configure the local SEC contact as described below. Run either command from the project root.

```bash
python -m corporate_intelligence.database AAPL MSFT GOOGL AMZN NVDA
python -m corporate_intelligence.database AAPL --period quarterly --years 5
```

Each command imports all available frequencies in the requested window, creates or updates
the ignored local file `financials.sqlite3` and prints the latest selected period as JSON.
Use `--database PATH` for a different file. The default is five completed years plus interim
periods. See [formulas, inputs and limitations](FINANCIAL_METRICS.md).

Read an existing database offline from Python with the following example.

```python
from corporate_intelligence.analytics.financial import calculate
from corporate_intelligence.database.schema import initialize
from corporate_intelligence.database.store import history

engine = initialize()
rows = history(engine, "320193", "annual")
if rows:
    print(calculate(rows[-1], rows[:-1]))
```

## Phase 3 · SEC EDGAR ingestion

The command-line exporter uses the [SEC ticker directory](https://www.sec.gov/files/company_tickers.json),
[Submissions and Company Facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces).
From the repository root with the Python 3.12 virtual environment active, install dependencies.
For first-time setup, copy .env.example to .env and replace the placeholder with your name or
organization followed by a space and a monitored email. Keep existing local settings if configured.

```bash
python -m pip install -r requirements.txt
python -m corporate_intelligence.data.ingest AAPL MSFT GOOGL AMZN NVDA
python -m corporate_intelligence.data.ingest 320193 --years 8 --refresh
SEC_LIVE=1 python -m pytest
```

An exported SEC_USER_AGENT overrides the local .env file. Do not commit contact details.
Use one ingestion process at a time. It shares a four-request-per-second limit across threads,
uses 5-second connect and 45-second read timeouts, and retries transient failures up to three
times with exponential backoff. Long Retry-After delays stop the download. HTTP 403 stops
immediately. Follow the [SEC fair-access guidance](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)
across all devices. JSON responses are cached under ~/.cache/corporate-intelligence/sec for six hours.

Each successful issuer replaces its own exports/CIK##########.csv file. The first error stops
the batch. The Python API is corporate_intelligence.data.edgar.statements(identifier, years=5).
The default window covers five completed fiscal years where available plus subsequent quarters.
An issuer with a shorter history can return fewer periods.

- Each row contains a reported USD amount, source tag, company identifiers, fiscal labels,
  period dates, filing date, accession, filing index and Company Facts URL.
- Annual rows use 10-K filings. Quarterly rows use 10-Q filings. Six- and nine-month flows
  are labeled ytd. No synthetic Q4 or quarter-by-subtraction values are generated.
  Instant balances have no start date. Irregular transition periods can fall outside the duration filters.
- The latest eligible amendment wins per metric. Same-rank conflicts are omitted and logged.
  A later 10-K comparative flow can fill an absent annual fact only when both dates match
  the original annual net income period. The comparative flag and source_report_end identify
  these rows. Use filed to avoid introducing future information into historical analyses.
- Missing tags produce no row. An entirely unsupported issuer raises SECError. This mapping
  covers standard US GAAP USD tags only. Inspect tag before comparing alternative definitions.
  Debt components can overlap. Use debt only when a total is explicitly tagged. Never sum
  the component rows indiscriminately. Operating expenses exclude cost-inclusive expense
  tags. Capex uses positive purchase amounts, preferring PP&E payments and falling back to
  PaymentsToAcquireProductiveAssets. NVIDIA includes intangibles in this broader measure.
  Cash uses cash and cash equivalents.

### FY2024 reconciliation references

Amounts below are USD millions transcribed from the linked 10-Ks. The live tests compare
these with SEC amounts in dollars. Offline replay uses two independently retrieved SEC
Company Concept revenue facts for Apple and Alphabet with mocked filing metadata.

| Filing | Fiscal end | Revenue | Net income |
| --- | --- | ---: | ---: |
| [Apple](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm) | 2024-09-28 | 391,035 | 93,736 |
| [Microsoft](https://www.sec.gov/Archives/edgar/data/789019/000095017024087843/msft-20240630.htm) | 2024-06-30 | 245,122 | 88,136 |
| [Alphabet](https://www.sec.gov/Archives/edgar/data/1652044/000165204425000014/goog-20241231.htm) | 2024-12-31 | 350,018 | 100,118 |
| [Amazon](https://www.sec.gov/Archives/edgar/data/1018724/000101872425000004/amzn-20241231.htm) | 2024-12-31 | 637,959 | 59,248 |
| [NVIDIA](https://www.sec.gov/Archives/edgar/data/1045810/000104581024000029/nvda-20240128.htm) | 2024-01-28 | 60,922 | 29,760 |
