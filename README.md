# Corporate Intelligence & Financial Analytics Platform

Explore SEC financial statements, financial ratios, peer benchmarks and company valuations
in a Streamlit dashboard with Plotly charts, local SQLite storage and filing-level source links.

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
- `analytics/` calculates financial metrics independently of storage and the UI. `forecasting/` fits annual trends, estimates uncertainty and backtests predictions.
- Plotly renders interactive financial history, peer comparisons and valuation scenarios.
- The src layout and editable installation make imports consistent during development. `pyproject.toml` owns dependency ranges and tool settings; `requirements.txt` installs the project and development tools.
- Pytest checks imports and renders the dashboard using Streamlit's test runner. Ruff handles linting and formatting.

Keep secrets in environment variables or untracked Streamlit secrets, and never commit local databases.

## Phase 8 · Financial forecasting

Open **Forecasting** and select a company, a one-to-five-year horizon and an 80%, 90%
or 95% interval level. The three cards show next year's estimates. Select a metric
to inspect its history, forecast and intervals. **Export CSV** downloads all available
projections and interval endpoints in USD. No future values are saved as SEC facts.

The model uses annual filings already in SQLite. To load more history, configure
`SEC_USER_AGENT` as described below and run, for example,

```bash
python -m corporate_intelligence.database --years 10 AAPL MSFT GOOGL AMZN NVDA
python -m streamlit run app.py
```

Each target uses its own latest uninterrupted series of at least five fiscal years.
The model stops at missing inputs or a break in the fiscal calendar. Free cash flow
is operating cash flow less capital expenditures. Quarterly values are excluded.

Scikit-learn fits a separate ordinary least squares regression of each USD amount on
elapsed fiscal years. A single feature keeps the fit interpretable with short histories.
The model extrapolates a straight line and can produce implausible values during
turnarounds or rapid growth. It does not impose accounting relationships across targets.

For each future year the mean confidence interval is the fitted value plus or minus
`t × s × sqrt(h)`. The prediction interval for an individual observation uses
`t × s × sqrt(1 + h)`. Here `h = 1/n + (x − mean(x_train))² / Σ(x_train − mean(x_train))²`,
`s` is residual standard error, and SciPy supplies the two-sided Student-t critical
value with n − 2 degrees of freedom. Coverage is pointwise and assumes independent,
normally distributed errors of constant variance around a stable trend. Real business
cycles and correlated errors can invalidate these assumptions.

Backtesting starts with three years, predicts the next year, then adds that observation
and refits. The accuracy table reports mean absolute error (MAE), root mean squared
error (RMSE) and the MAE from repeating the last observed value on identical test years.
Lower is better. The test count matters, especially with only two holdouts. These
one-year tests use the latest stored filings, including amendments. They cannot
establish multi-year accuracy or reproduce historical information availability.

## Phase 7 · Company valuation

Run the Phase 6 import below once, including for existing companies, to load annual
weighted-average diluted shares. Schema initialization adds the two valuation tables
without rebuilding the database. In **Valuation**, select a company and adjust the
forecast or peer group. All estimates use the latest annual data stored for each issuer.
Quarterly filters on other pages have no effect here.

### Discounted cash flow

The DCF estimates enterprise value at fiscal year-end using annual free cash flow to the
firm (FCFF). The starting assumptions are illustrative. Replace them with your own
estimates before interpreting a result.

1. Revenue compounds at the selected rate (initially 5%) for 1–15 years (default 5).
   Operating margin moves linearly from reported operating income / revenue to the
   target. The default holds the reported margin approximately flat. A loss-making
   business requires an explicit positive terminal margin.
2. After-tax operating profit (NOPAT) equals operating income less tax on positive
   operating income (initially 21%). FCFF deducts reinvestment (initially 25% of positive
   NOPAT). This simplified model ignores loss carryforwards and assumes zero net
   reinvestment in loss years. It does not forecast individual working capital or capex lines.
3. Discount each year-end FCFF at the weighted average cost of capital (WACC, initially
   9%). Stable growth `g` starts at 2.5% and terminal return on invested capital (ROIC)
   at 12%. Terminal value at year N equals
   `NOPAT_N × (1 + g) × (1 − g / ROIC) / (WACC − g)`. Growth must be nonnegative and
   below both WACC and ROIC. Add the discounted terminal value to discounted annual
   FCFF. **Terminal PV / EV** shows the share of positive enterprise value attributable
   to the perpetuity. [DCF methodology and reinvestment](https://pages.stern.nyu.edu/adamodar/pdfiles/eqnotes/valenhdcf.pdf)
4. Equity equals enterprise value plus cash less gross debt. The model prefers a reported
   total or current plus noncurrent debt. It labels long-term debt with or without
   short-term borrowings or commercial paper as a proxy. Review the filing for overlap,
   investments, leases, preferred equity or other claims. A missing or ambiguous debt
   figure requires manual input. A negative equity residual is shown without a share price.
5. Both methods divide equity by the same editable diluted share count. Annual weighted
   averages may differ from outstanding shares today. Check subsequent splits and issuance.
   For multiple share classes the estimate is company-wide.

The sensitivity grid recomputes 25 scenarios at WACC steps of one percentage point
and growth steps of half a point. The outline marks the selected inputs. Invalid
perpetuities and unavailable prices stay blank. The grid falls back to equity or
enterprise value when a per-share result is unavailable.

### Comparable companies

Choose up to six other issuers. Defaults use the same SEC industry code, with each CIK
counted once. **Refresh market caps** downloads a public US company list from
[CompaniesMarketCap](https://companiesmarketcap.com/usa/largest-companies-in-the-usa-by-market-cap/)
in one request. Only unambiguous matches to local issuers are retained. The timestamp
records retrieval, not trade time. The provider may delay or omit prices. The dashboard
warns after seven days and excludes snapshot inputs predating the selected filings.
Alternatively enter market caps manually in USD millions for a common pricing date.
A successful refresh replaces the local snapshot and resets price overrides.

Divide equity market value by annual net income (P/E), revenue (P/S) or closing book
equity (P/B). Each method requires two peers with positive market caps and positive
denominators. Multiply their median multiple by the corresponding positive target
fundamental. The range uses the lowest and highest eligible peer multiples, and the
gap equals implied equity / target market cap − 1. The target never enters its own
benchmark. Differences in fiscal calendars, leverage, margins, growth and accounting
can limit comparability. The pricing snapshot can be later than the DCF base date.
[Equity multiples and comparables](https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/market-based-valuation-price-enterprise-value-multiples)

**Reset scenario** restores defaults. **Export ZIP** saves the available calculations,
market inputs, peer valuations and SEC source lines as CSVs. Exported dollars and
share counts are unscaled except fields ending in `_m` (millions). Rates are fractions.
Scenario overrides are temporary and leave the SEC records unchanged.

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
