from modules.ui import apply_dashboard_style
import base64
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

from modules.ui import apply_global_styles
from modules.production_scraper import get_production_price
from modules.staging_scraper import get_staging_price
from modules.price_verifier import (
    STATUS_ERROR,
    STATUS_FAIL,
    STATUS_NOT_EFFECTIVE,
    STATUS_PASS,
    verify_row,
)


# ==========================================
# 00. PAGE CONFIG
# ==========================================

st.set_page_config(
    page_title="Verify Price - SF2",
    page_icon="🛍️",
    layout="wide"
)
apply_dashboard_style()
apply_global_styles()

st.title("Verify Price")
st.caption("Scrape and verify product prices across supported brands.")

BRANDS = {
    "Charles & Keith (CK)": {
        "code": "CK",
        "master_path_secret": "MASTER_FILE_PATH_CK",
        "default_path": "data/master_inventory_ck.csv",
    },
    "Pedro (PD)": {
        "code": "PD",
        "master_path_secret": "MASTER_FILE_PATH_PD",
        "default_path": "data/master_inventory_pd.csv",
    },
}

MASTER_REQUIRED_COLUMNS = ["SKU", "SKU_VG", "isOnlineProduct"]
PRICE_REQUIRED_COLUMNS = [
    "Article",
    "Price",
    "Price_from_date",
    "Price_to_date",
    "Special_price",
    "Special_from_date",
    "Special_to_date",
]

# ==========================================
# 01. GITHUB MASTER FILE HELPERS
# ==========================================

def get_github_settings():
    """Read GitHub settings from Streamlit Secrets. Never hard-code tokens."""
    token = st.secrets.get("GITHUB_TOKEN", "")
    repo = st.secrets.get("GITHUB_REPO", "")
    branch = st.secrets.get("GITHUB_BRANCH", "main")

    if not token or not repo:
        return None

    settings = {"token": str(token), "repo": str(repo), "branch": str(branch)}
    for brand_name, config in BRANDS.items():
        secret_key = config["master_path_secret"]
        settings[config["code"]] = st.secrets.get(
            secret_key, config["default_path"]
        )
    return settings


def github_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_contents_url(repo, path):
