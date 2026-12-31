"""Smoke tests for the dashboard scaffold."""

from importlib import import_module
from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_layer_imports() -> None:
    """All architectural layers can be imported."""
    for layer in ("data", "database", "analytics", "forecasting", "ui.dashboard"):
        assert import_module(f"corporate_intelligence.{layer}")


def test_dashboard_renders() -> None:
    """The Streamlit entry point renders without exceptions."""
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run(timeout=15)
    assert not app.exception
    assert app.title[0].value == "Corporate Intelligence"
