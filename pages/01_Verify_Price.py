from modules.ui import apply_dashboard_style
import base64
import hashlib
import io
import json
import os
import re
import tempfile
import time as time_module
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

    settings = {
        "token": str(token),
        "repo": str(repo),
        "branch": str(branch),
    }

    for brand_name, config in BRANDS.items():
        secret_key = config["master_path_secret"]
        settings[config["code"]] = st.secrets.get(
            secret_key,
            config["default_path"]
        )

    return settings


def github_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_contents_url(repo, path):
    encoded_path = "/".join(
        requests.utils.quote(part, safe="")
        for part in path.split("/")
    )

    return f"https://api.github.com/repos/{repo}/contents/{encoded_path}"


def validate_master_dataframe(df):
    """Validate the shared fields while allowing brand-specific extra columns."""

    df = df.copy()
    df.columns = df.columns.astype(str).str.strip()

    missing = [
        col for col in MASTER_REQUIRED_COLUMNS
        if col not in df.columns
    ]

    if missing:
        raise ValueError(
            "Missing required Master File columns: "
            + ", ".join(missing)
        )

    # Keep all original columns, including PD-specific fields.
    for col in ["SKU", "SKU_VG", "isOnlineProduct"]:
        df[col] = df[col].fillna("").astype(str).str.strip()

    if df["SKU"].eq("").all():
        raise ValueError(
            "The Master File does not contain any usable SKU values."
        )

    online_values = set(
        df["isOnlineProduct"].str.lower().unique()
    )

    if "online" not in online_values:
        raise ValueError(
            "No rows with isOnlineProduct = 'online' "
            "were found in this Master File."
        )

    return df


def parse_master_bytes(file_bytes, filename):
    """Read CSV independently of column order and tolerate UTF-8 BOM."""

    try:
        df = pd.read_csv(
            io.BytesIO(file_bytes),
            low_memory=False,
            encoding="utf-8-sig"
        )

    except UnicodeDecodeError:
        df = pd.read_csv(
            io.BytesIO(file_bytes),
            low_memory=False,
            encoding="latin-1"
        )

    df = validate_master_dataframe(df)

    return df


@st.cache_data(ttl=300, show_spinner=False)
def load_master_from_github(repo, branch, path, token):
    """Download a Master File and its latest commit date from GitHub."""

    headers = github_headers(token)
    url = github_contents_url(repo, path)

    response = requests.get(
        url,
        headers=headers,
        params={"ref": branch},
        timeout=30,
    )

    if response.status_code == 404:
        return None, None, "Missing"

    response.raise_for_status()
    payload = response.json()

    if payload.get("type") != "file":
        raise ValueError(
            f"{path} is not a file in the configured GitHub repository."
        )

    # Master Files are several MB, so request raw content.
    raw_headers = dict(headers)
    raw_headers["Accept"] = "application/vnd.github.raw+json"

    raw_response = requests.get(
        url,
        headers=raw_headers,
        params={"ref": branch},
        timeout=60,
    )

    raw_response.raise_for_status()

    file_bytes = raw_response.content
    df = parse_master_bytes(file_bytes, path)

    updated_at = "Unknown"
    display_name = payload.get(
        "name",
        path.split("/")[-1]
    )

    commits_url = f"https://api.github.com/repos/{repo}/commits"

    commit_response = requests.get(
        commits_url,
        headers=headers,
        params={
            "path": path,
            "sha": branch,
            "per_page": 1,
        },
        timeout=30,
    )

    if commit_response.ok:
        commits = commit_response.json()

        if commits:
            latest_commit = commits[0].get("commit", {})

            updated_at = (
                latest_commit
                .get("committer", {})
                .get("date", "Unknown")
            )

            commit_message = latest_commit.get("message", "")

            if " from " in commit_message:
                display_name = (
                    commit_message
                    .split(" from ", 1)[1]
                    .splitlines()[0]
                    .strip()
                )

    return df, updated_at, display_name


def save_master_to_github(
    file_bytes,
    filename,
    brand_code,
    settings
):
    """Create or replace one brand's Master File in GitHub."""

    path = settings[brand_code]
    repo = settings["repo"]
    branch = settings["branch"]
    token = settings["token"]

    headers = github_headers(token)
    url = github_contents_url(repo, path)

    # Read existing SHA when replacing a file.
    current = requests.get(
        url,
        headers=headers,
        params={"ref": branch},
        timeout=30,
    )

    sha = None

    if current.status_code == 200:
        sha = current.json().get("sha")

    elif current.status_code != 404:
        current.raise_for_status()

    payload = {
        "message": f"Update {brand_code} Master File from {filename}",
        "content": base64.b64encode(file_bytes).decode("utf-8"),
        "branch": branch,
    }

    if sha:
        payload["sha"] = sha

    response = requests.put(
        url,
        headers=headers,
        json=payload,
        timeout=60
    )

    if response.status_code not in (200, 201):
        try:
            detail = response.json().get(
                "message",
                response.text
            )
        except Exception:
            detail = response.text

        raise RuntimeError(
            f"GitHub could not save the file: {detail}"
        )

    st.cache_data.clear()

    return path


def render_master_management(settings, brand_label):
    """Render the selected brand's inventory upload and connection status."""

    config = BRANDS[brand_label]
    brand_code = config["code"]

    if settings is None:
        st.error(
            "GitHub storage is not configured. Add GITHUB_TOKEN and "
            "GITHUB_REPO to Streamlit Secrets before using "
            "Master File Management."
        )
        return {}

    loaded = {}
    path = settings[brand_code]

    try:
        with st.spinner(f"Loading {brand_code} Master File..."):

            df, updated_at, display_name = load_master_from_github(
                settings["repo"],
                settings["branch"],
                path,
                settings["token"],
            )

        if df is None:
            st.warning(
                f"{brand_code} Master File is missing."
            )

        else:
            loaded[brand_code] = {
                "df": df,
                "updated_at": updated_at,
                "filename": display_name,
                "path": path,
            }

    except Exception as exc:
        st.error(
            f"Unable to load {brand_code} Master File: {exc}"
        )

    upload = st.file_uploader(
        f"Upload/Replace {brand_code} Inventory File",
        type=["csv"],
        key=f"master_upload_{brand_code}",
        help=(
            "Upload a CSV inventory file to replace "
            "the selected brand's Master File."
        ),
    )

    if brand_code in loaded:

        filename_col, connection_col = st.columns([0.68, 0.32])

        with filename_col:
            st.caption(loaded[brand_code]["filename"])

        with connection_col:
            st.markdown(
                f"<div style='text-align:right;color:#72a85b;font-size:0.82rem'>"
                f"<em>*{brand_code} Master File connected</em></div>",
                unsafe_allow_html=True,
            )

    if upload is not None and st.button(
        f"Save {brand_code} Master File to GitHub",
        key=f"save_master_{brand_code}",
        use_container_width=True,
    ):

        try:
            file_bytes = upload.getvalue()

            parse_master_bytes(
                file_bytes,
                upload.name
            )

            with st.spinner(
                f"Saving {brand_code} Master File..."
            ):

                saved_path = save_master_to_github(
                    file_bytes,
                    upload.name,
                    brand_code,
                    settings,
                )

            st.success(
                f"{brand_code} Master File saved to `{saved_path}`."
            )

            st.rerun()

        except Exception as exc:
            st.error(
                f"Upload failed. Existing Master File was not replaced: {exc}"
            )

    return loaded


github_settings = get_github_settings()


# ==========================================
# 02. INPUT
# ==========================================

left_col, right_col = st.columns(2)

# LEFT: Brand + Environment
with left_col:

    brand_col, environment_col = st.columns([1, 1])

    with brand_col:
        brand_label = st.selectbox(
            "Brand",
            list(BRANDS.keys()),
            index=0
        )

        brand = BRANDS[brand_label]["code"]

    with environment_col:
        environment = st.selectbox(
            "Environment",
            ["Staging", "Production"],
            index=0
        )

    price_file = st.file_uploader(
        "Upload Price File (Optional)",
        type=["xlsx", "xls", "txt", "csv"]
    )


# RIGHT: Site Date + Inventory File
with right_col:

    if environment == "Staging":

        date_col, time_col = st.columns([1, 0.8])

        today_vn = datetime.now(
            ZoneInfo("Asia/Ho_Chi_Minh")
        ).date()

        with date_col:
            selected_date = st.date_input(
                "Site Date",
                value=today_vn,
                format="YYYY-MM-DD"
            )

        with time_col:
            selected_time = st.time_input(
                "Time",
                value=time(0, 0),
                label_visibility="hidden"
            )

        site_date = datetime.combine(
            selected_date,
            selected_time,
        ).strftime("%Y%m%d%H%M")

    else:
        site_date = None

    master_files = render_master_management(
        github_settings,
        brand_label
    )


selected_master = master_files.get(brand)


# ==========================================
# 03. SKU INPUT
# ==========================================

sku_input_col, sku_preview_col = st.columns(2)

with sku_input_col:

    sku_mode = st.radio(
        "SKU Input Type",
        ["Style Code", "VG SKU"],
        horizontal=True,
        help=(
            "Style Code expands to all online colours and sizes. "
            "VG SKU expands to all online sizes for the selected colour."
        ),
    )

    sku_input = st.text_area(
        "Enter SKUs",
        height=480,
        placeholder=(
            "Paste one entry per line.\n"
            "Style Code example: CK-FSCCARRIERM\n"
            "VG SKU example: CK-FSCCARRIERM_GREY-VN"
        ),
    )


# ==========================================
# 03. CONSTANTS & HELPER FUNCTIONS
# ==========================================

PRICE_PREFIX = environment

FULL_PRICE_COLUMN = f"{PRICE_PREFIX} Full Price"
CURRENT_PRICE_COLUMN = f"{PRICE_PREFIX} Current Price"
SPECIAL_PRICE_COLUMN = f"{PRICE_PREFIX} Special Price"


def special_price_for_display(full_price, current_price):
    """Show Current Price as Special Price only when it differs from Full Price."""

    if pd.isna(current_price):
        return None

    if pd.isna(full_price):
        return current_price

    try:
        if float(full_price) == float(current_price):
            return None

    except (TypeError, ValueError):
        if str(full_price).strip() == str(current_price).strip():
            return None

    return current_price


def load_price_file(file):

    file.seek(0)

    if file.name.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(file)

    else:
        df = pd.read_csv(
            file,
            sep=None,
            engine="python"
        )

    df.columns = df.columns.astype(str).str.strip()

    missing_columns = [
        col for col in PRICE_REQUIRED_COLUMNS
        if col not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            "Missing columns: " + ", ".join(missing_columns)
        )

    df["Article"] = df["Article"].astype(str).str.strip()

    for col in ["Price", "Special_price"]:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    return df


def parse_sku_list(text):
    skus = re.split(r"[\n,;]+", text or "")

    return list(dict.fromkeys(
        sku.strip()
        for sku in skus
        if sku.strip()
    ))


def expand_skus(input_values, mode, master_df):
    """Style Code -> all VG SKUs; each VG SKU -> one representative online VP SKU."""

    master = master_df.copy()

    for col in ["SKU", "SKU_VG", "isOnlineProduct"]:
        master[col] = master[col].fillna("").astype(str).str.strip()

    online = master[
        master["isOnlineProduct"].str.casefold().eq("online")
        & master["SKU"].ne("")
    ].copy()

    # Group VP SKUs by VG SKU. Each VG SKU must contribute only one VP SKU.
    online["_VG Key"] = online["SKU_VG"].where(
        online["SKU_VG"].ne(""),
        online["SKU"],
    ).str.strip()

    online["_Style Code"] = online["_VG Key"].str.split("_", n=1).str[0]

    # Prefer the smallest numeric size; if size is unavailable, keep the
    # first matching VP SKU in Master File order.
    size_text = online["SKU"].str.replace(r"-VN$", "", regex=True).str.extract(
        r"(?:-|_)(\d+(?:\.\d+)?)$"
    )[0]
    online["_Size"] = pd.to_numeric(size_text, errors="coerce")
    online["_Order"] = range(len(online))
    online = online.sort_values(
        ["_VG Key", "_Size", "_Order"],
        ascending=[True, True, True],
        na_position="last",
        kind="stable",
    )
    one_vp_per_vg = online.drop_duplicates(subset=["_VG Key"], keep="first")

    expanded_rows = []
    input_status_rows = []

    for entered in input_values:
        value = entered.strip()

        if mode == "Style Code":
            # Accept a plain Style Code or a colour SKU pasted by mistake.
            style_value = value.removesuffix("-VN").split("_", 1)[0].strip()
            matched = one_vp_per_vg[
                one_vp_per_vg["_Style Code"].str.casefold() == style_value.casefold()
            ].copy()
        else:
            # Match one exact VG SKU and return its one representative VP SKU.
            matched = one_vp_per_vg[
                one_vp_per_vg["_VG Key"].str.casefold() == value.casefold()
            ].head(1).copy()

        if matched.empty:
            input_status_rows.append({
                "Input": value,
                "Input Type": mode,
                "Mapping Status": "Not Found",
                "VP SKU Count": 0,
            })
            continue

        # Both modes now count the returned VP SKU rows:
        # Style Code = number of VG SKUs under the style; VG SKU = exactly 1.
        vp_count = int(matched["SKU"].nunique())
        input_status_rows.append({
            "Input": value,
            "Input Type": mode,
            "Mapping Status": "Mapped",
            "VP SKU Count": vp_count,
        })

        for _, row in matched.iterrows():
            expanded_rows.append({
                "Input": value,
                "Input Type": mode,
                "Style Code": row["_Style Code"],
                "VG SKU": row["SKU_VG"],
                "SKU": row["SKU"],
            })

    expanded_df = pd.DataFrame(
        expanded_rows,
        columns=["Input", "Input Type", "Style Code", "VG SKU", "SKU"],
    )

    if not expanded_df.empty:
        expanded_df = expanded_df.drop_duplicates(
            subset=["VG SKU"],
            keep="first",
        ).reset_index(drop=True)

    status_df = pd.DataFrame(
        input_status_rows,
        columns=["Input", "Input Type", "Mapping Status", "VP SKU Count"],
    )

    return expanded_df, status_df



# ==========================================
# 04. SCRAPING PROCESS
# ==========================================

def scrape_skus(
    sku_list,
    selected_environment,
    selected_site_date,
    selected_brand,
    progress,
    status_text=None,
    batch_size=100,
    max_workers=10,
):
    """
    Scrape prices in batches and save a checkpoint after each batch.

    Successful SKUs from a recent matching checkpoint are reused.
    Failed SKUs are retried when the process is run again.
    """

    sku_list = list(dict.fromkeys(sku_list))
    total_skus = len(sku_list)

    result_columns = [
        "SKU",
        FULL_PRICE_COLUMN,
        CURRENT_PRICE_COLUMN,
        "Discount (%)",
        "Retrieval Error",
        "URL",
    ]

    if not sku_list:
        return pd.DataFrame(columns=result_columns)

    # ----------------------------------
    # 1. Prepare scraper
    # ----------------------------------

    if selected_environment == "Staging":

        username = st.secrets.get(
            f"STAGING_USERNAME_{selected_brand}",
            ""
        )

        password = st.secrets.get(
            f"STAGING_PASSWORD_{selected_brand}",
            ""
        )

        if not username or not password:
            raise ValueError(
                "Missing STAGING_USERNAME or STAGING_PASSWORD "
                "in Streamlit Secrets."
            )

        def scrape_one(sku):

            raw = get_staging_price(
                sku,
                selected_site_date,
                username,
                password,
                selected_brand,
            )

            return {
                "SKU": sku,
                FULL_PRICE_COLUMN: raw.get("Staging Full Price"),
                CURRENT_PRICE_COLUMN: raw.get("Staging Current Price"),
                "Discount (%)": raw.get("Discount (%)"),
                "Retrieval Error": raw.get("Retrieval Error", "") or "",
                "URL": raw.get("URL", ""),
            }

    else:

        # Keep the existing Production scraper and its behaviour unchanged.
        def scrape_one(sku):

            raw = get_production_price(
                sku,
                selected_brand
            )

            return {
                "SKU": sku,
                FULL_PRICE_COLUMN: raw.get("Full Price"),
                CURRENT_PRICE_COLUMN: raw.get("Current Price/Markdown"),
                "Discount (%)": raw.get("Discount (%)"),
                "Retrieval Error": raw.get("Error", "") or "",
                "URL": raw.get("URL", ""),
            }

    # ----------------------------------
    # 2. Create checkpoint
    # ----------------------------------

    # Checkpoint identity includes the exact SKU list
    # and run configuration.
    checkpoint_payload = "\n".join([
        "scraper_version_20261210_pd_price_fix",
        str(selected_environment),
        str(selected_brand),
        str(selected_site_date or ""),
        *sku_list,
    ])

    checkpoint_id = hashlib.sha256(
        checkpoint_payload.encode("utf-8")
    ).hexdigest()[:24]

    checkpoint_dir = os.path.join(
        tempfile.gettempdir(),
        "verify_price_checkpoints",
    )

    os.makedirs(
        checkpoint_dir,
        exist_ok=True
    )

    checkpoint_path = os.path.join(
        checkpoint_dir,
        f"{checkpoint_id}.csv",
    )

    # Only reuse checkpoints created within the last 2 hours.
    checkpoint_max_age_seconds = 2 * 60 * 60

    results_by_sku = {}

    if os.path.exists(checkpoint_path):

        checkpoint_age = (
            time_module.time()
            - os.path.getmtime(checkpoint_path)
        )

        if checkpoint_age <= checkpoint_max_age_seconds:

            try:
                cached_df = pd.read_csv(
                    checkpoint_path
                ).fillna("")

                if "SKU" in cached_df.columns:

                    for _, cached_row in cached_df.iterrows():

                        cached_sku = str(
                            cached_row["SKU"]
                        ).strip()

                        cached_error = str(
                            cached_row.get(
                                "Retrieval Error",
                                ""
                            )
                        ).strip()

                        # Reuse successful results only.
                        # Failed rows are retried.
                        if (
                            cached_sku in sku_list
                            and not cached_error
                        ):
                            results_by_sku[cached_sku] = (
                                cached_row.to_dict()
                            )

            except Exception:
                # An unreadable checkpoint must not block a fresh scrape.
                results_by_sku = {}

        else:

            try:
                os.remove(checkpoint_path)

            except OSError:
                pass

    # ----------------------------------
    # 3. Determine remaining SKUs
    # ----------------------------------

    pending_skus = [
        sku for sku in sku_list
        if sku not in results_by_sku
    ]

    completed = len(results_by_sku)
    processed_this_run = 0

    started_at = time_module.monotonic()

    # ----------------------------------
    # 4. Save checkpoint
    # ----------------------------------

    def save_checkpoint():

        checkpoint_df = pd.DataFrame(
            [
                results_by_sku[sku]
                for sku in sku_list
                if sku in results_by_sku
            ],
            columns=result_columns
        )

        # Write to a temporary file first to avoid partial files.
        temporary_path = checkpoint_path + ".tmp"

        checkpoint_df.to_csv(
            temporary_path,
            index=False,
            encoding="utf-8-sig",
        )

        os.replace(
            temporary_path,
            checkpoint_path
        )

    # ----------------------------------
    # 5. Update progress
    # ----------------------------------

    def update_progress(batch_number, total_batches):

        elapsed = (
            time_module.monotonic()
            - started_at
        )

        elapsed_minutes = int(elapsed // 60)
        elapsed_seconds = int(elapsed % 60)

        success_count = sum(
            1
            for item in results_by_sku.values()
            if not str(
                item.get("Retrieval Error", "")
            ).strip()
        )

        failed_count = (
            len(results_by_sku)
            - success_count
        )

        remaining_count = (
            total_skus
            - completed
        )

        if (
            processed_this_run > 0
            and remaining_count > 0
        ):

            average_seconds = (
                elapsed / processed_this_run
            )

            eta_seconds = int(
                average_seconds * remaining_count
            )

            eta_text = (
                f"{eta_seconds // 60}m "
                f"{eta_seconds % 60}s"
            )

        elif remaining_count == 0:

            eta_text = "0m 0s"

        else:

            eta_text = "Calculating..."

        if progress is not None:

            progress.progress(
                min(
                    int(completed / total_skus * 100),
                    100
                )
            )

        if status_text is not None:

            status_text.markdown(
                f"""
                **Scraping {selected_environment} prices**

                | Metric | Progress |
                |---|---:|
                | Completed | **{completed:,} / {total_skus:,}** |
                | Successful | **{success_count:,}** |
                | Failed | **{failed_count:,}** |
                | Remaining | **{remaining_count:,}** |
                | Batch | **{batch_number:,} / {total_batches:,}** |
                | Elapsed | **{elapsed_minutes}m {elapsed_seconds}s** |
                | Estimated remaining | **{eta_text}** |
                """
            )

    # ----------------------------------
    # 6. Scrape by batches
    # ----------------------------------

    total_batches = (
        (len(pending_skus) + batch_size - 1)
        // batch_size
    )

    # Show cached progress even when there is nothing left to scrape.
    if not pending_skus:
        update_progress(0, 0)

    for batch_index in range(total_batches):

        batch_start = batch_index * batch_size

        batch_skus = pending_skus[
            batch_start:batch_start + batch_size
        ]

        with ThreadPoolExecutor(
            max_workers=max_workers
        ) as executor:

            future_to_sku = {
                executor.submit(scrape_one, sku): sku
                for sku in batch_skus
            }

            for future in as_completed(future_to_sku):

                sku = future_to_sku[future]

                try:
                    result = future.result()

                except Exception as exc:

                    result = {
                        "SKU": sku,
                        FULL_PRICE_COLUMN: None,
                        CURRENT_PRICE_COLUMN: None,
                        "Discount (%)": None,
                        "Retrieval Error": str(exc),
                        "URL": "",
                    }

                results_by_sku[sku] = result

                completed += 1
                processed_this_run += 1

                update_progress(
                    batch_index + 1,
                    total_batches
                )

        # Save completed results after every batch.
        save_checkpoint()

    # ----------------------------------
    # 7. Return results in original order
    # ----------------------------------

    final_results = []

    for sku in sku_list:

        result = results_by_sku.get(sku)

        if result is None:

            result = {
                "SKU": sku,
                FULL_PRICE_COLUMN: None,
                CURRENT_PRICE_COLUMN: None,
                "Discount (%)": None,
                "Retrieval Error": "Not processed",
                "URL": "",
            }

        final_results.append(result)

    final_df = pd.DataFrame(
        final_results,
        columns=result_columns
    )

    if progress is not None:
        progress.progress(100)

    success_count = sum(
        1
        for item in final_results
        if not str(
            item.get("Retrieval Error", "")
        ).strip()
    )

    failed_count = (
        total_skus
        - success_count
    )

    if status_text is not None:

        status_text.success(
            f"Scraping completed: "
            f"{success_count:,} successful, "
            f"{failed_count:,} failed out of "
            f"{total_skus:,} SKUs."
        )

    return final_df


# ==========================================
# 05. PRICE VERIFICATION
# ==========================================

def verify_prices(
    final_df,
    reference_dt,
    selected_environment
):

    results = [
        verify_row(
            row,
            reference_dt,
            selected_environment,
            FULL_PRICE_COLUMN,
            CURRENT_PRICE_COLUMN,
        )
        for _, row in final_df.iterrows()
    ]

    return pd.DataFrame(results)


# ==========================================
# 06. COPY RESULTS
# ==========================================

def copy_all_button(df, button_id="copy-all"):
    """Copy a DataFrame to Excel or Google Sheets."""

    copy_text = df.fillna("").to_csv(
        sep="\t",
        index=False,
        lineterminator="\n",
    )

    copy_text_js = json.dumps(
        copy_text
    ).replace("</", "<\\/")

    components.html(
        f"""
        <button
            id="{button_id}"
            style="
                padding: 7px 14px;
                border: 1px solid #d0d0d0;
                border-radius: 6px;
                background: white;
                color: #333;
                cursor: pointer;
                font-size: 14px;
                height: 40px;
                box-sizing: border-box;
                display: inline-flex;
                align-items: center;
                justify-content: center;
                min-width: 140px;
                white-space: nowrap;
            "
        >
            📋 Copy all
        </button>

        <script>
            const copyText = {copy_text_js};
            const button = document.getElementById("{button_id}");

            button.addEventListener("click", async () => {{

                try {{
                    await navigator.clipboard.writeText(copyText);
                    button.innerText = "Copied!";

                }} catch (error) {{

                    const textarea = document.createElement("textarea");
                    textarea.value = copyText;

                    document.body.appendChild(textarea);
                    textarea.select();

                    const success = document.execCommand("copy");

                    textarea.remove();

                    button.innerText = success
                        ? "Copied!"
                        : "Copy failed";
                }}
            }});
        </script>
        """,
        height=45,
    )


def render_result_actions(
    df,
    button_id,
    environment,
    brand_code
):
    """Render the copy and Excel download controls on one row."""

    output = io.BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl"
    ) as writer:

        df.to_excel(
            writer,
            sheet_name="SKU Details",
            index=False
        )

    env_prefix = (
        "Stag"
        if environment == "Staging"
        else "Prod"
    )

    file_name = (
        f"Pricing_{brand_code}_{env_prefix}_"
        f"{datetime.now().strftime('%d%m%y')}.xlsx"
    )

    copy_col, download_col, _ = st.columns(
        [0.2, 0.25, 0.55]
    )

    with copy_col:
        copy_all_button(
            df,
            button_id
        )

    with download_col:
        st.download_button(
            label="Download Excel",
            data=output.getvalue(),
            file_name=file_name,
            mime=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )


# ==========================================
# 07. SKU EXPANSION PREVIEW
# ==========================================

input_values = parse_sku_list(sku_input)

expanded_df = pd.DataFrame(
    columns=[
        "Input",
        "Input Type",
        "Style Code",
        "VG SKU",
        "SKU",
    ]
)

input_status_df = pd.DataFrame(
    columns=[
        "Input",
        "Input Type",
        "Mapping Status",
        "VP SKU Count",
    ]
)

with sku_preview_col:

    if input_values and selected_master:

        expanded_df, input_status_df = expand_skus(
            input_values,
            sku_mode,
            selected_master["df"],
        )

        st.subheader("SKU Expansion Preview")

        with st.expander(
            "Input Mapping Status",
            expanded=True
        ):

            st.dataframe(
                input_status_df,
                use_container_width=True,
                hide_index=True,
                height=420,
            )


# ==========================================
# 08. RUN PROCESS
# ==========================================

run_button_col = st.columns([1, 2, 1])[1]

with run_button_col:

    run_verification = st.button(
        "🚀 RUN VERIFICATION",
        type="primary",
        use_container_width=True,
    )


if run_verification:

    if not input_values:

        st.error(
            "Please enter at least one Style Code or VG SKU."
        )

    elif not selected_master:

        st.error(
            f"The {brand} Master File is not available."
        )

    elif expanded_df.empty:

        st.error(
            "No online VP SKUs were found. "
            "Please check the input and SKU type."
        )

    elif (
        environment == "Staging"
        and not (site_date or "").strip()
    ):

        st.error("Please enter Site Date.")

    else:

        try:

            sku_list = expanded_df["SKU"].tolist()

            progress = st.progress(0)
            status_text = st.empty()

            scraped_df = scrape_skus(
                sku_list=sku_list,
                selected_environment=environment,
                selected_site_date=site_date,
                selected_brand=brand,
                progress=progress,
                status_text=status_text,
                batch_size=100,
                max_workers=10,
            )

            # Keep the expansion source fields in the result mapping.
            sku_mapping = expanded_df[
                ["SKU", "Style Code", "VG SKU", "Input"]
            ].copy()

            # ----------------------------------
            # SCRAPE ONLY
            # ----------------------------------

            if price_file is None:

                result_df = sku_mapping.merge(
                    scraped_df,
                    on="SKU",
                    how="left"
                )

                result_df[SPECIAL_PRICE_COLUMN] = (
                    result_df.apply(
                        lambda row: special_price_for_display(
                            row[FULL_PRICE_COLUMN],
                            row[CURRENT_PRICE_COLUMN],
                        ),
                        axis=1,
                    )
                )

                result_df = result_df[[
                    "Style Code",
                    "SKU",
                    FULL_PRICE_COLUMN,
                    SPECIAL_PRICE_COLUMN,
                    "Discount (%)",
                    "Retrieval Error",
                ]].copy()

                st.session_state["process_mode"] = "Scrape Only"
                st.session_state["scrape_result"] = result_df
                st.session_state["environment"] = environment
                st.session_state["brand_label"] = brand_label

                status_text.success(
                    f"{environment} scraping completed!"
                )

            # ----------------------------------
            # FULL PRICE VERIFICATION
            # ----------------------------------

            else:

                status_text.write(
                    "Loading Price File and mapping Style Codes..."
                )

                price_df = load_price_file(price_file)

                price_df = price_df.drop_duplicates(
                    subset="Article",
                    keep="first"
                )

                merged_df = sku_mapping.merge(
                    price_df,
                    left_on="Style Code",
                    right_on="Article",
                    how="left"
                )

                merged_df["Mapping Status"] = (
                    merged_df["Article"]
                    .notna()
                    .map({
                        True: "Mapped",
                        False: "Not Found",
                    })
                )

                final_df = merged_df.merge(
                    scraped_df,
                    on="SKU",
                    how="left"
                )

                final_df["Retrieval Error"] = (
                    final_df["Retrieval Error"].fillna("")
                )

                if site_date:

                    reference_dt = datetime.strptime(
                        site_date,
                        "%Y%m%d%H%M"
                    )

                else:

                    reference_dt = datetime.now(
                        ZoneInfo("Asia/Ho_Chi_Minh")
                    ).replace(tzinfo=None)

                verification_df = verify_prices(
                    final_df,
                    reference_dt,
                    environment
                )

                mapped = int(
                    (
                        final_df["Mapping Status"] == "Mapped"
                    ).sum()
                )

                retrieval_errors = int(
                    (
                        final_df["Retrieval Error"] != ""
                    ).sum()
                )

                passed = int(
                    (
                        verification_df["Verification Status"]
                        == STATUS_PASS
                    ).sum()
                )

                failed = int(
                    (
                        verification_df["Verification Status"]
                        == STATUS_FAIL
                    ).sum()
                )

                errors = int(
                    (
                        verification_df["Verification Status"]
                        == STATUS_ERROR
                    ).sum()
                )

                not_effective = int(
                    (
                        verification_df["Verification Status"]
                        == STATUS_NOT_EFFECTIVE
                    ).sum()
                )

                display_df = verification_df.copy()

                display_df["Style Code"] = (
                    final_df["Style Code"].to_numpy()
                )

                display_df[SPECIAL_PRICE_COLUMN] = [
                    special_price_for_display(
                        full_price,
                        current_price
                    )
                    for full_price, current_price in zip(
                        final_df[FULL_PRICE_COLUMN],
                        final_df[CURRENT_PRICE_COLUMN],
                    )
                ]

                display_columns = [
                    "Verification Status",
                    "Style Code",
                    "SKU",
                    "Reference Date",
                    FULL_PRICE_COLUMN,
                    SPECIAL_PRICE_COLUMN,
                    "Note / Detail",
                ]

                if (
                    display_df["Verification Status"] != STATUS_PASS
                ).any():

                    for difference_column in [
                        "Full Price Difference",
                        "Price Difference",
                    ]:

                        display_df.loc[
                            display_df["Verification Status"]
                            == STATUS_PASS,
                            difference_column,
                        ] = None

                    display_columns.extend([
                        "Full Price Difference",
                        "Price Difference",
                    ])

                result_df = display_df[
                    display_columns
                ].copy()

                st.session_state["process_mode"] = "Full Verification"
                st.session_state["verification_result"] = result_df
                st.session_state["final_df"] = final_df

                st.session_state["summary"] = {
                    "Total SKU": len(result_df),
                    "Successfully Mapped": mapped,
                    "Price Mismatch": failed,
                    "Retrieval Errors": retrieval_errors,
                    "PASS": passed,
                    "ERROR": errors,
                    "NOT EFFECTIVE": not_effective,
                }

                st.session_state["environment"] = environment
                st.session_state["brand_label"] = brand_label

                status_text.success(
                    f"{environment} price verification completed!"
                )

            st.rerun()

        except Exception as exc:

            st.error(
                f"Process failed: {str(exc)}"
            )


# ==========================================
# 09. DISPLAY RESULTS
# ==========================================

if "process_mode" in st.session_state:

    mode = st.session_state["process_mode"]

    result_environment = st.session_state.get(
        "environment",
        "Staging"
    )

    result_brand = st.session_state.get(
        "brand_label",
        "Selected Brand"
    )

    st.divider()

    # ----------------------------------
    # SCRAPE ONLY RESULTS
    # ----------------------------------

    if mode == "Scrape Only":

        result_df = st.session_state["scrape_result"]

        st.header(
            f"{result_brand} · {result_environment} Price Results"
        )

        brand_code = BRANDS.get(
            result_brand,
            {}
        ).get("code", "CK")

        render_result_actions(
            result_df,
            "copy-scraped-prices",
            result_environment,
            brand_code,
        )

        st.dataframe(
            result_df,
            use_container_width=True,
            hide_index=True
        )

    # ----------------------------------
    # FULL VERIFICATION RESULTS
    # ----------------------------------

    elif mode == "Full Verification":

        result_df = st.session_state["verification_result"]
        summary = st.session_state["summary"]

        st.header(
            f"{result_brand} · {result_environment} Verification Dashboard"
        )

        if (
            "Reference Date" in result_df.columns
            and not result_df.empty
        ):

            st.caption(
                f"Reference date: "
                f"{result_df['Reference Date'].iloc[0]}"
            )

        col1, col2, col3, col4 = st.columns(4)

        col1.metric(
            "Total SKU",
            summary["Total SKU"]
        )

        col2.metric(
            "Successfully Mapped",
            (
                f'{summary["Successfully Mapped"]}'
                f'/{summary["Total SKU"]}'
            ),
        )

        col3.metric(
            "Price Mismatch",
            summary["Price Mismatch"]
        )

        col4.metric(
            "Retrieval Errors",
            summary["Retrieval Errors"]
        )

        col1, col2, col3, col4 = st.columns(4)

        col1.metric(
            "PASS",
            summary["PASS"]
        )

        col2.metric(
            "FAIL",
            summary["Price Mismatch"]
        )

        col3.metric(
            "ERROR",
            summary["ERROR"]
        )

        col4.metric(
            "NOT EFFECTIVE",
            summary.get("NOT EFFECTIVE", 0)
        )

        st.subheader("Verification Results")

        brand_code = BRANDS.get(
            result_brand,
            {}
        ).get("code", "CK")

        render_result_actions(
            result_df,
            "copy-verification-results",
            result_environment,
            brand_code,
        )

        st.dataframe(
            result_df,
            use_container_width=True,
            hide_index=True
        )
