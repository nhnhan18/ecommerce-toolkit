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
    encoded_path = "/".join(requests.utils.quote(part, safe="") for part in path.split("/"))
    return f"https://api.github.com/repos/{repo}/contents/{encoded_path}"


def validate_master_dataframe(df):
    """Validate the shared fields while allowing brand-specific extra columns."""
    df = df.copy()
    df.columns = df.columns.astype(str).str.strip()

    missing = [col for col in MASTER_REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(
            "Missing required Master File columns: " + ", ".join(missing)
        )

    # Keep all original columns, including PD-specific fields.
    for col in ["SKU", "SKU_VG", "isOnlineProduct"]:
        df[col] = df[col].fillna("").astype(str).str.strip()

    if df["SKU"].eq("").all():
        raise ValueError("The Master File does not contain any usable SKU values.")

    online_values = set(df["isOnlineProduct"].str.lower().unique())
    if "online" not in online_values:
        raise ValueError(
            "No rows with isOnlineProduct = 'online' were found in this Master File."
        )

    return df


def parse_master_bytes(file_bytes, filename):
    """Read CSV independently of column order and tolerate UTF-8 BOM."""
    try:
        df = pd.read_csv(io.BytesIO(file_bytes), low_memory=False, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(io.BytesIO(file_bytes), low_memory=False, encoding="latin-1")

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
        raise ValueError(f"{path} is not a file in the configured GitHub repository.")

    # Master Files are several MB, so request raw content instead of relying
    # on the Contents API's embedded base64 field (which is not returned for
    # larger files in every API response mode).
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
    display_name = payload.get("name", path.split("/")[-1])
    commits_url = f"https://api.github.com/repos/{repo}/commits"
    commit_response = requests.get(
        commits_url,
        headers=headers,
        params={"path": path, "sha": branch, "per_page": 1},
        timeout=30,
    )
    if commit_response.ok:
        commits = commit_response.json()
        if commits:
            latest_commit = commits[0].get("commit", {})
            updated_at = latest_commit.get("committer", {}).get("date", "Unknown")
            commit_message = latest_commit.get("message", "")
            if " from " in commit_message:
                display_name = commit_message.split(" from ", 1)[1].splitlines()[0].strip()

    return df, updated_at, display_name


def save_master_to_github(file_bytes, filename, brand_code, settings):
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

    response = requests.put(url, headers=headers, json=payload, timeout=60)
    if response.status_code not in (200, 201):
        try:
            detail = response.json().get("message", response.text)
        except Exception:
            detail = response.text
        raise RuntimeError(f"GitHub could not save the file: {detail}")

    st.cache_data.clear()
    return path




def render_master_management(settings, brand_label):
    """Render Master File Management only for the currently selected brand."""
    config = BRANDS[brand_label]
    brand_code = config["code"]

    st.subheader(f"Master File Management · {brand_label}")

    if settings is None:
        st.error(
            "GitHub storage is not configured. Add GITHUB_TOKEN and GITHUB_REPO "
            "to Streamlit Secrets before using Master File Management."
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
            st.warning(f"{brand_code} Master File is missing.")
            st.caption(f"Expected GitHub path: `{path}`")
        else:
            loaded[brand_code] = {
                "df": df,
                "updated_at": updated_at,
                "filename": display_name,
                "path": path,
            }

        st.success(f"{brand_code} Master File connected")
        st.markdown(f"**{display_name}**")
        st.caption(f"GitHub path: `{path}`")
        st.caption(f"Last updated: {updated_at}")

    except Exception as exc:
        st.error(f"Unable to load {brand_code} Master File: {exc}")

    upload = st.file_uploader(
        f"Upload / Replace {brand_code} Master File",
        type=["csv"],
        key=f"master_upload_{brand_code}",
        help=(
            "The file is validated before replacing the existing Master File. "
            "Only the selected brand's file will be updated."
        ),
    )

    if upload is not None:
        if st.button(
            f"Save {brand_code} Master File to GitHub",
            key=f"save_master_{brand_code}",
            use_container_width=True,
        ):
            try:
                file_bytes = upload.getvalue()
                parse_master_bytes(file_bytes, upload.name)

                with st.spinner(f"Saving {brand_code} Master File..."):
                    saved_path = save_master_to_github(
                        file_bytes,
                        upload.name,
                        brand_code,
                        settings,
                    )

                st.success(f"{brand_code} Master File saved to `{saved_path}`.")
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

top_brand_col, top_environment_col, top_date_col = st.columns([1, 1, 1.8])
with top_brand_col:
    brand_label = st.selectbox("Brand", list(BRANDS.keys()), index=0)
    brand = BRANDS[brand_label]["code"]
with top_environment_col:
    environment = st.selectbox(
        "Environment",
        ["Staging", "Production"],
        index=0
    )

if environment == "Staging":
    with top_date_col:
        st.markdown("**Site Date**")
        date_col, time_col = st.columns([1, 0.8])
        today_vn = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()

        with date_col:
            selected_date = st.date_input(
                "Date",
                value=today_vn,
                format="YYYY-MM-DD",
                label_visibility="collapsed",
            )

        with time_col:
            selected_time = st.time_input(
                "Time",
                value=time(0, 0),
                label_visibility="collapsed",
            )

    site_date = datetime.combine(
        selected_date,
        selected_time,
    ).strftime("%Y%m%d%H%M")
else:
    site_date = None

price_file_col, master_file_col = st.columns(2)
with price_file_col:
    price_file = st.file_uploader(
        "Upload Price File (Optional)",
        type=["xlsx", "xls", "txt", "csv"]
    )
with master_file_col:
    master_files = render_master_management(github_settings, brand_label)

selected_master = master_files.get(brand)
if selected_master:
    st.caption(
        f"Using {brand} Master File: **{selected_master['filename']}** "
        f"· Updated: {selected_master['updated_at']}"
    )
else:
    st.warning(
        f"No available Master File for {brand}. Upload or connect the {brand} "
        "Master File before expanding SKUs or running verification."
    )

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
        height=150,
        placeholder=(
            "Paste one entry per line.\n"
            "Style Code example: CK-FSCCARRIERM\n"
            "VG SKU example: CK-FSCCARRIERM_GREY-VN"
        ),
    )

run_button_col = st.columns([1, 2, 1])[1]


# ==========================================
# 03. CONSTANTS & HELPER FUNCTIONS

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
        df = pd.read_csv(file, sep=None, engine="python")

    df.columns = df.columns.astype(str).str.strip()
    missing_columns = [col for col in PRICE_REQUIRED_COLUMNS if col not in df.columns]
    if missing_columns:
        raise ValueError("Missing columns: " + ", ".join(missing_columns))

    df["Article"] = df["Article"].astype(str).str.strip()
    for col in ["Price", "Special_price"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def parse_sku_list(text):
    skus = re.split(r"[\n,;]+", text or "")
    return list(dict.fromkeys(sku.strip() for sku in skus if sku.strip()))


def expand_skus(input_values, mode, master_df):
    """Expand Style Code or VG SKU to online VP SKUs for the selected brand."""
    master = master_df.copy()
    master["SKU"] = master["SKU"].fillna("").astype(str).str.strip()
    master["SKU_VG"] = master["SKU_VG"].fillna("").astype(str).str.strip()
    master["isOnlineProduct"] = (
        master["isOnlineProduct"].fillna("").astype(str).str.strip().str.lower()
    )

    online = master[master["isOnlineProduct"].eq("online")].copy()
    online = online[online["SKU"].ne("")]

    # Style Code is the first segment before the colour separator.
    online["_Style Code"] = online["SKU_VG"].where(
        online["SKU_VG"].ne(""),
        online["SKU"],
    ).str.split("_", n=1).str[0]

    expanded_rows = []
    input_status_rows = []

    for entered in input_values:
        value = entered.strip()

        if mode == "Style Code":
            matched = online[online["_Style Code"].str.casefold() == value.casefold()]
        else:
            matched = online[online["SKU_VG"].str.casefold() == value.casefold()]

        if matched.empty:
            input_status_rows.append({
                "Input": value,
                "Input Type": mode,
                "Mapping Status": "Not Found",
                "VP SKU Count": 0,
            })
            continue

        input_status_rows.append({
            "Input": value,
            "Input Type": mode,
            "Mapping Status": "Mapped",
            "VP SKU Count": int(matched["SKU"].nunique()),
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
        # A VP SKU should only be scraped once, even if inputs overlap.
        expanded_df = expanded_df.drop_duplicates(subset=["SKU"], keep="first")
        expanded_df = expanded_df.reset_index(drop=True)

    status_df = pd.DataFrame(
        input_status_rows,
        columns=["Input", "Input Type", "Mapping Status", "VP SKU Count"],
    )
    return expanded_df, status_df


def scrape_skus(sku_list, selected_environment, selected_site_date, selected_brand, progress):
    results = []

    if selected_environment == "Staging":
        username = st.secrets.get(f"STAGING_USERNAME_{selected_brand}", "")
        password = st.secrets.get(f"STAGING_PASSWORD_{selected_brand}", "")
        if not username or not password:
            raise ValueError(
                "Missing STAGING_USERNAME or STAGING_PASSWORD in Streamlit Secrets."
            )

        def scrape_one(sku):
            raw = get_staging_price(
                sku,
                selected_site_date,
                username,
                password,
                selected_brand
            )
            return {
                "SKU": sku,
                FULL_PRICE_COLUMN: raw.get("Staging Full Price"),
                CURRENT_PRICE_COLUMN: raw.get("Staging Current Price"),
                "Discount (%)": raw.get("Discount (%)"),
                "Retrieval Error": raw.get("Retrieval Error", "") or "",
                "URL": raw.get("URL", "")
            }
    else:
        def scrape_one(sku):
            raw = get_production_price(sku, selected_brand)
            return {
                "SKU": sku,
                FULL_PRICE_COLUMN: raw.get("Full Price"),
                CURRENT_PRICE_COLUMN: raw.get("Current Price/Markdown"),
                "Discount (%)": raw.get("Discount (%)"),
                "Retrieval Error": raw.get("Error", "") or "",
                "URL": raw.get("URL", "")
            }

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(scrape_one, sku): sku for sku in sku_list}
        for i, future in enumerate(as_completed(futures)):
            sku = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append({
                    "SKU": sku,
                    FULL_PRICE_COLUMN: None,
                    CURRENT_PRICE_COLUMN: None,
                    "Discount (%)": None,
                    "Retrieval Error": str(exc),
                    "URL": ""
                })
            progress.progress(int(100 * (i + 1) / len(sku_list)))

    return (
        pd.DataFrame(results)
        .set_index("SKU")
        .reindex(sku_list)
        .reset_index()
    )


def verify_prices(final_df, reference_dt, selected_environment):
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


def copy_all_button(df, button_id="copy-all"):
    """Copy a DataFrame to Excel or Google Sheets."""
    copy_text = df.fillna("").to_csv(
        sep="\t",
        index=False,
        lineterminator="\n",
    )
    copy_text_js = json.dumps(copy_text).replace("</", "<\\/")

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
                    button.innerText = success ? "Copied!" : "Copy failed";
                }}
            }});
        </script>
        """,
        height=45,
    )


# ==========================================
# 04. SKU EXPANSION PREVIEW
# ==========================================

input_values = parse_sku_list(sku_input)
expanded_df = pd.DataFrame(columns=["Input", "Input Type", "Style Code", "VG SKU", "SKU"])
input_status_df = pd.DataFrame(
    columns=["Input", "Input Type", "Mapping Status", "VP SKU Count"]
)

with sku_preview_col:
    if input_values:
        if selected_master:
            expanded_df, input_status_df = expand_skus(
                input_values,
                sku_mode,
                selected_master["df"],
            )

            st.subheader("SKU Expansion Preview")
            status_col1, status_col2, status_col3 = st.columns(3)
            status_col1.metric("Input Entries", len(input_values))
            status_col2.metric("Mapped Entries", int(
                (input_status_df["Mapping Status"] == "Mapped").sum()
            ))
            status_col3.metric("Expanded VP SKUs", len(expanded_df))

            with st.expander("Input Mapping Status", expanded=True):
                st.dataframe(input_status_df, use_container_width=True, hide_index=True)

            if not expanded_df.empty:
                st.dataframe(
                    expanded_df,
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.warning("No online VP SKUs were found for the entered values.")
        else:
            st.info("Upload or connect the selected brand's Master File to preview SKU expansion.")


# ==========================================
# 05. RUN PROCESS
# ==========================================

with run_button_col:
    run_verification = st.button(
        "🚀 RUN VERIFICATION",
        type="primary",
        use_container_width=True,
    )

if run_verification:
    if not input_values:
        st.error("Please enter at least one Style Code or VG SKU.")
    elif not selected_master:
        st.error(f"The {brand} Master File is not available.")
    elif expanded_df.empty:
        st.error("No online VP SKUs were found. Please check the input and SKU type.")
    elif environment == "Staging" and not (site_date or "").strip():
        st.error("Please enter Site Date.")
    else:
        try:
            sku_list = expanded_df["SKU"].tolist()
            progress = st.progress(0)
            status_text = st.empty()
            status_text.write(
                f"Scraping {environment} prices for {len(sku_list)} expanded VP SKUs..."
            )

            scraped_df = scrape_skus(
                sku_list,
                environment,
                site_date,
                brand,
                progress,
            )

            # Keep the expansion source fields in the result mapping.
            sku_mapping = expanded_df[["SKU", "Style Code", "VG SKU", "Input"]].copy()

            if price_file is None:
                result_df = sku_mapping.merge(scraped_df, on="SKU", how="left")
                result_df[SPECIAL_PRICE_COLUMN] = result_df.apply(
                    lambda row: special_price_for_display(
                        row[FULL_PRICE_COLUMN],
                        row[CURRENT_PRICE_COLUMN],
                    ),
                    axis=1,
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
                status_text.success(f"{environment} scraping completed!")

            else:
                status_text.write("Loading Price File and mapping Style Codes...")
                price_df = load_price_file(price_file)

                duplicate_articles = price_df[
                    price_df["Article"].duplicated(keep=False)
                ]["Article"].unique()
                price_df = price_df.drop_duplicates(subset="Article", keep="first")

                merged_df = sku_mapping.merge(
                    price_df,
                    left_on="Style Code",
                    right_on="Article",
                    how="left"
                )
                merged_df["Mapping Status"] = merged_df["Article"].notna().map({
                    True: "Mapped", False: "Not Found"
                })

                final_df = merged_df.merge(scraped_df, on="SKU", how="left")
                final_df["Retrieval Error"] = final_df["Retrieval Error"].fillna("")

                if site_date:
                    reference_dt = datetime.strptime(site_date, "%Y%m%d%H%M")
                else:
                    reference_dt = datetime.now(
                        ZoneInfo("Asia/Ho_Chi_Minh")
                    ).replace(tzinfo=None)

                verification_df = verify_prices(final_df, reference_dt, environment)

                mapped = int((final_df["Mapping Status"] == "Mapped").sum())
                retrieval_errors = int((final_df["Retrieval Error"] != "").sum())
                passed = int((verification_df["Verification Status"] == STATUS_PASS).sum())
                failed = int((verification_df["Verification Status"] == STATUS_FAIL).sum())
                errors = int((verification_df["Verification Status"] == STATUS_ERROR).sum())
                not_effective = int(
                    (verification_df["Verification Status"] == STATUS_NOT_EFFECTIVE).sum()
                )

                display_df = verification_df.copy()
                display_df["Style Code"] = final_df["Style Code"].to_numpy()
                display_df[SPECIAL_PRICE_COLUMN] = [
                    special_price_for_display(full_price, current_price)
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
                if (display_df["Verification Status"] != STATUS_PASS).any():
                    for difference_column in [
                        "Full Price Difference",
                        "Price Difference",
                    ]:
                        display_df.loc[
                            display_df["Verification Status"] == STATUS_PASS,
                            difference_column,
                        ] = None
                    display_columns.extend([
                        "Full Price Difference",
                        "Price Difference",
                    ])
                result_df = display_df[display_columns].copy()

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
                    "NOT EFFECTIVE": not_effective
                }
                st.session_state["duplicate_articles"] = list(duplicate_articles)
                st.session_state["environment"] = environment
                st.session_state["brand_label"] = brand_label
                status_text.success(f"{environment} price verification completed!")

            st.session_state["export_result"] = result_df
            st.session_state["export_environment"] = environment
            st.session_state["export_brand"] = brand
            st.rerun()

        except Exception as exc:
            st.error(f"Process failed: {str(exc)}")


# ==========================================
# 06. DISPLAY RESULTS
# ==========================================

if "process_mode" in st.session_state:
    mode = st.session_state["process_mode"]
    result_environment = st.session_state.get("environment", "Staging")
    result_brand = st.session_state.get("brand_label", "Selected Brand")
    st.divider()

    if mode == "Scrape Only":
        result_df = st.session_state["scrape_result"]
        st.header(f"{result_brand} · {result_environment} Price Results")

        total_sku = len(result_df)
        successful = int((result_df["Retrieval Error"] == "").sum())
        retrieval_errors = total_sku - successful
        col1, col2, col3 = st.columns(3)
        col1.metric("Total SKU", total_sku)
        col2.metric("Successfully Retrieved", successful)
        col3.metric("Retrieval Errors", retrieval_errors)

        st.subheader("Scraped Prices")
        copy_all_button(result_df, "copy-scraped-prices")
        st.dataframe(result_df, use_container_width=True, hide_index=True)

    elif mode == "Full Verification":
        result_df = st.session_state["verification_result"]
        summary = st.session_state["summary"]
        st.header(f"{result_brand} · {result_environment} Verification Dashboard")
        if "Reference Date" in result_df.columns and not result_df.empty:
            st.caption(f"Reference date: {result_df['Reference Date'].iloc[0]}")

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Total SKU", summary["Total SKU"])
        col2.metric(
            "Successfully Mapped",
            f'{summary["Successfully Mapped"]}/{summary["Total SKU"]}',
        )
        col3.metric("Price Mismatch", summary["Price Mismatch"])
        col4.metric("Retrieval Errors", summary["Retrieval Errors"])

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("PASS", summary["PASS"])
        col2.metric("FAIL", summary["Price Mismatch"])
        col3.metric("ERROR", summary["ERROR"])
        col4.metric("NOT EFFECTIVE", summary.get("NOT EFFECTIVE", 0))

        st.subheader("Verification Results")
        copy_all_button(result_df, "copy-verification-results")
        st.dataframe(result_df, use_container_width=True, hide_index=True)

        duplicate_articles = st.session_state.get("duplicate_articles", [])
        if duplicate_articles:
            st.warning("Duplicate Articles found: " + ", ".join(duplicate_articles))


# ==========================================
# 07. EXCEL EXPORT
# ==========================================

if "export_result" in st.session_state:
    st.divider()
    st.subheader("Export Results")
    output = io.BytesIO()

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        st.session_state["export_result"].to_excel(
            writer,
            sheet_name="SKU Details",
            index=False
        )

    export_environment = st.session_state.get("export_environment", "Staging")
    export_brand = st.session_state.get("export_brand", "CK")
    env_prefix = "Stag" if export_environment == "Staging" else "Prod"
    file_name = (
        f"Pricing_{export_brand}_{env_prefix}_"
        f"{datetime.now().strftime('%d%m%y')}.xlsx"
    )

    st.download_button(
        label="⬇️ Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True
    )
