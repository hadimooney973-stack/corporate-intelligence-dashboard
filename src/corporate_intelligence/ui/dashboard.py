"""Streamlit presentation for the initial dashboard."""

import logging

import streamlit as st

logger = logging.getLogger(__name__)


def render_dashboard() -> None:
    """Render the platform's initial dashboard shell."""
    st.set_page_config(page_title="Corporate Intelligence", page_icon="📊", layout="wide")
    st.title("Corporate Intelligence")
    st.caption("Financial Analytics Platform")
    st.divider()
    st.subheader("Research workspace")
    st.info("The platform is ready for future research and financial analytics modules.")
    logger.info("Dashboard rendered")
