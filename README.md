# Corporate Intelligence & Financial Analytics Platform

Phase one provides the development foundation and a dark Streamlit dashboard shell. Company research, financial calculations, forecasting and persistence are planned for later phases.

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
- `data/` is reserved for retrieval with Requests; `database/` for SQLAlchemy and SQLite. Keeping them separate isolates network and storage concerns.
- `analytics/` is reserved for financial transformations with Pandas and NumPy; `forecasting/` for scikit-learn models. Separate packages keep analytical logic independent of UI.
- Plotly is installed for future interactive charts.
- The src layout and editable installation make imports consistent during development. `pyproject.toml` owns dependency ranges and tool settings; `requirements.txt` installs the project and development tools.
- Pytest checks imports and renders the dashboard using Streamlit's test runner. Ruff handles linting and formatting.

No credentials or external financial data sources are configured in this phase. Keep secrets in environment variables or untracked Streamlit secrets, and never commit local databases.
