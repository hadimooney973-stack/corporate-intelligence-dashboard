# Financial metrics and reporting policy

Use `calculate(current, history)` with one CIK and one period frequency. Rates are fractions
(0.12 means 12%), ratios are multiples, and monetary results are USD. Missing or nonfinite
inputs produce null for the affected measure. A zero numerator is valid. Denominators
must be positive. Losses and negative operating cash flows keep their sign.

| Output | Formula and required inputs | Assumptions and limitations |
| --- | --- | --- |
| revenue_growth_yoy | Current revenue / prior-year revenue − 1 | Same fiscal quarter or adjacent fiscal years. Both start and end dates must be 350–380 days apart. Prior revenue must be positive and current revenue nonnegative. |
| revenue_cagr | (Last annual revenue / first annual revenue) raised to 1/n, minus 1 | n is fiscal years elapsed in the latest contiguous annual series. Five years give four intervals. Requires positive opening revenue and nonnegative closing revenue. No quarterly CAGR. |
| gross_profit_margin | Gross profit / revenue | Requires reported gross profit. Missing cost classifications are not reconstructed. |
| operating_profit_margin | Operating income / revenue | Uses the reported operating subtotal, including operating losses. |
| net_profit_margin | Net income / revenue | After-tax income. The scope of consolidated earnings can differ among filers. |
| ebitda | Net income + income tax expense + interest expense + depreciation and amortization | Non-GAAP calculation. Tax benefits are negative. Requires nonnegative gross interest expense and a combined D&A amount. The broader SEC fallback includes depletion. No company-specific adjustments. |
| current_ratio | Current assets / current liabilities | Closing balances. Ignores differences in settlement timing. |
| quick_ratio | (Cash and equivalents + short-term investments + net current trade receivables) / current liabilities | Requires all three asset inputs. Uses current marketable securities or short-term investments once. Excludes inventories, prepayments and other receivables. |
| debt_to_equity | Debt / closing equity | Prefer a reported total, otherwise use current debt plus noncurrent long-term debt only when both are available. Lease scope depends on the tag. Never add commercial paper to an overlapping subtotal. Nonpositive equity yields null. |
| return_on_equity | Net income / mean of opening and closing equity | Both balances must be positive. The opening balance is the preceding contiguous period's close. No annualization. |
| return_on_assets | Net income / mean of opening and closing assets | Same adjacency and positivity checks as ROE. Two endpoints may miss movements within the period. |
| free_cash_flow | Operating cash flow − capital expenditures | Uses a positive spending amount, including zero. Negative capex input is rejected. The productive-assets fallback may include intangibles. This is not cash available after financing obligations. |
| interest_coverage | (Net income + income tax expense + interest expense) / interest expense | EBIT basis using positive interest expense. Negative EBIT gives negative coverage. Zero interest gives null. |
| operating_cash_flow_margin | Operating cash flow / revenue | Requires operating cash flow for the same duration. Cumulative interim amounts cannot supply a standalone quarter. |

The [SEC's non-GAAP guidance, section 103](https://www.sec.gov/rules-regulations/staff-guidance/corporation-finance-interpretations/non-gaap-financial-measures)
explains the net income starting point for EBIT and EBITDA. Inspect source tags when comparing issuers.

## Period rules

Annual durations span 350–380 days and quarters 75–105 days to accommodate 52/53-week years.
Year-to-date Q2 and Q3 flows are stored separately and rejected by the calculator.
An unambiguous enclosing annual net income period resolves an inconsistent interim fiscal
year label. The source filing retains its original year. No quarterly flow is combined
with an annual figure. Without a standalone Q4, first-quarter average-balance returns
are unavailable. Adjacent periods must share a boundary with no missing or overlapping days.
The calculator rejects mixed issuers, mixed frequencies, duplicate fiscal labels and future history.

## Database and audit trail

SQLite stores a company per padded CIK and one row per ticker in symbols. Each reporting
period is keyed by CIK, frequency and closing date. Financial metrics define the statement
type and unit. Financial statements store one integer USD line per period and metric.
The source key joins each line to its filing accession, form, filing date, report end,
original fiscal year and URL. Compare the report end with the period end to identify
later comparative values. Source tags remain on each line.

The importer validates one issuer before a transaction. Reimports leave identical facts
alone. Direct values outrank later comparative disclosures, then the newest filing wins,
with amendments preferred on ties. A conflict in the same filing rolls back the issuer.
This is a latest-value store. It does not retain every superseded amount for historical
backtesting. Recreate a database from SEC data if schema definitions change.

SQLAlchemy binds query values. SQLite enforces foreign keys on each connection and
indexes period lookups, filing dates, issuer symbols, metric history and source references.
`delete_company` cascades through an issuer's dependent rows, preserving shared metric definitions.

## Reconciliation example

[Apple's FY2024 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm)
reports operating cash flow of $118,254 million and PP&E purchases of $9,447 million.
The expected free cash flow is $108,807 million. Tests compare this amount with both a
fixed sample and the optional SEC import after it passes through SQLite.
