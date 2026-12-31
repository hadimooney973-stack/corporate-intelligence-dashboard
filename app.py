"""Launch the Corporate Intelligence dashboard."""

import logging

from corporate_intelligence.ui.dashboard import render_dashboard

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    render_dashboard()
