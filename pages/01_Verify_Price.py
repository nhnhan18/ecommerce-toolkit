from modules.ui import apply_dashboard_style
import json
import streamlit.components.v1 as components
import io
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import streamlit as st
from modules.ui import apply_global_styles

from modules.production_scraper import get_production_price
from modules.staging_scraper import get_staging_price

from datetime import datetime, date, time
from zoneinfo import ZoneInfo

st.set_page_config(
    page_title="Verify Price - SF2",
    page_icon="🛍️",
    layout="wide"
)
apply_dashboard_style()
apply_global_styles()

st.title("Verify Price")
st.caption("Scrape and verify Charles & Keith Vietnam product prices.")


# ==========================================
# 01. INPUT
# ==========================================

col1, col2 = st.columns(2)
with col1:
    brand = st.selectbox("Brand", ["CK", "PD"], index=0)
with col2:
    environment = st.selectbox(
        "Environment",
        ["Staging", "Production"],
        index=0
    )


if environment == "Staging":
    st.markdown("**Site Date**")

    date_col, time_col = st.columns([1, 0.8])

    today_vn = datetime.now(
        ZoneInfo("Asia/Ho_Chi_Minh")
    ).date()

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

price_file = st.file_uploader(
    "Upload Price File (Optional)",
    type=["xlsx", "xls", "txt", "csv"]
)

sku_input = st.text_area(
    "Enter SKUs",
    height=180,
    placeholder="Paste SKUs here, one SKU per line."
)


# ==========================================
# 02. CONSTANTS
# ==========================================

REQUIRED_COLUMNS = [
    "Article",
    "Price",
    "Price_from_date",
    "Price_to_date",
    "Special_price",
    "Special_from_date",
    "Special_to_date"
]

PRICE_PREFIX = environment
FULL_PRICE_COLUMN = f"{PRICE_PREFIX} Full Price"
CURRENT_PRICE_COLUMN = f"{PRICE_PREFIX} Current Price"


# ==========================================
# 03. HELPER FUNCTIONS
# ==========================================

def load_price_file(file):
    file.seek(0)
    if file.name.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(file)
    else:
        df = pd.read_csv(file, sep=None, engine="python")

    df.columns = df.columns.astype(str).str.strip()
    missing_columns = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing_columns:
        raise ValueError("Missing columns: " + ", ".join(missing_columns))

    df["Article"] = df["Article"].astype(str).str.strip()
    for col in ["Price", "Special_price"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def parse_sku_list(text):
    skus = re.split(r"[\n,;]+", text)
    return list(dict.fromkeys(sku.strip() for sku in skus if sku.strip()))


def scrape_skus(sku_list, selected_environment, selected_site_date, progress):
    results = []

    if selected_environment == "Staging":
        username = st.secrets.get("STAGING_USERNAME", "")
        password = st.secrets.get("STAGING_PASSWORD", "")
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
                brand
            )
            return {
                "SKU": sku,
                FULL_PRICE_COLUMN: raw.get("Staging Full Price"),
                CURRENT_PRICE_COLUMN: raw.get("Staging Current Price"),
                "Discount (%)": raw.get("Discount (%)"),
                "Retrieval Error": raw.get("Retrieval Error", "") or "",
                "URL": (
                    f"https://stag.charleskeith.com/vn/{sku}.html"
                    f"?__siteDate={selected_site_date}"
                )
            }

    else:
        def scrape_one(sku):
            raw = get_production_price(sku, brand)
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
            except Exception as e:
                results.append({
                    "SKU": sku,
                    FULL_PRICE_COLUMN: None,
                    CURRENT_PRICE_COLUMN: None,
                    "Discount (%)": None,
                    "Retrieval Error": str(e),
                    "URL": ""
                })
            progress.progress(int(100 * (i + 1) / len(sku_list)))

    return (
        pd.DataFrame(results)
        .set_index("SKU")
        .reindex(sku_list)
        .reset_index()
    )


def verify_prices(final_df):
    results = []

    for _, row in final_df.iterrows():
        sku = row["SKU"]
        expected = row["Expected Price"]
        actual = row[CURRENT_PRICE_COLUMN]
        retrieval_error = row["Retrieval Error"]
        mapping_status = row["Mapping Status"]

        if mapping_status != "Mapped":
            status = "🟠 ERROR"
            difference = None
            note = "Style code not found in price file."
        elif retrieval_error:
            status = "🟠 ERROR"
            difference = None
            note = retrieval_error
        elif pd.isna(actual) or actual == "":
            status = "🟠 ERROR"
            difference = None
            note = f"{environment} current price not found."
        elif pd.isna(expected):
            status = "🟠 ERROR"
            difference = None
            note = "Reference price not found."
        else:
            actual = float(actual)
            difference = actual - expected
            if difference == 0:
                status = "🟢 PASS"
                note = "Price matched."
            else:
                status = "🔴 FAIL"
                note = f"Expected: {expected:,.0f} / Actual: {actual:,.0f}"

        results.append({
            "SKU": sku,
            "Style Code": row["Style Code"],
            "Input Full Price": row["Price"],
            "Input Special Price": row["Special_price"],
            FULL_PRICE_COLUMN: row[FULL_PRICE_COLUMN],
            CURRENT_PRICE_COLUMN: actual if not (isinstance(actual, str)) else actual,
            "Price Difference": difference,
            "Verification Status": status,
            "Note / Detail": note
        })

    return pd.DataFrame(results)
    
def copy_all_button(df, button_id="copy-all"):
    """Tạo nút copy toàn bộ DataFrame để paste vào Excel hoặc Google Sheets."""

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
# 04. RUN PROCESS
# ==========================================

if st.button("🚀 RUN VERIFICATION", type="primary", use_container_width=True):
    sku_list = parse_sku_list(sku_input)

    if not sku_list:
        st.error("Please enter at least one SKU.")
    elif environment == "Staging" and not (site_date or "").strip():
        st.error("Please enter Site Date.")
    else:
        try:
            progress = st.progress(0)
            status_text = st.empty()
            status_text.write(f"Scraping {environment} prices for {len(sku_list)} SKUs...")

            scraped_df = scrape_skus(sku_list, environment, site_date, progress)

            if price_file is None:
                result_df = scraped_df[[
                    "SKU", FULL_PRICE_COLUMN, CURRENT_PRICE_COLUMN,
                    "Discount (%)", "Retrieval Error", "URL"
                ]].copy()
                st.session_state["process_mode"] = "Scrape Only"
                st.session_state["scrape_result"] = result_df
                st.session_state["environment"] = environment
                status_text.success(f"{environment} scraping completed!")

            else:
                status_text.write("Loading Price File and mapping SKUs...")
                price_df = load_price_file(price_file)
                sku_mapping = pd.DataFrame({"SKU": sku_list})
                sku_mapping["Style Code"] = sku_mapping["SKU"].str.split("_").str[0]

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
                merged_df["Expected Price"] = merged_df["Special_price"].combine_first(
                    merged_df["Price"]
                )

                final_df = merged_df.merge(scraped_df, on="SKU", how="left")
                final_df["Retrieval Error"] = final_df["Retrieval Error"].fillna("")
                result_df = verify_prices(final_df)

                mapped = int((final_df["Mapping Status"] == "Mapped").sum())
                retrieval_errors = int((final_df["Retrieval Error"] != "").sum())
                passed = int((result_df["Verification Status"] == "🟢 PASS").sum())
                failed = int((result_df["Verification Status"] == "🔴 FAIL").sum())
                errors = int((result_df["Verification Status"] == "🟠 ERROR").sum())

                st.session_state["process_mode"] = "Full Verification"
                st.session_state["verification_result"] = result_df
                st.session_state["final_df"] = final_df
                st.session_state["summary"] = {
                    "Total SKU": len(result_df),
                    "Successfully Mapped": mapped,
                    "Price Mismatch": failed,
                    "Retrieval Errors": retrieval_errors,
                    "PASS": passed,
                    "ERROR": errors
                }
                st.session_state["duplicate_articles"] = list(duplicate_articles)
                st.session_state["environment"] = environment
                status_text.success(f"{environment} price verification completed!")

            st.session_state["export_result"] = result_df
            st.session_state["export_environment"] = environment
            st.rerun()

        except Exception as e:
            st.error(f"Process failed: {str(e)}")


# ==========================================
# 05. DISPLAY RESULTS
# ==========================================

if "process_mode" in st.session_state:
    mode = st.session_state["process_mode"]
    result_environment = st.session_state.get("environment", "Staging")
    st.divider()

    if mode == "Scrape Only":
        result_df = st.session_state["scrape_result"]
        st.header(f"{result_environment} Price Results")

        total_sku = len(result_df)
        successful = int((result_df["Retrieval Error"] == "").sum())
        retrieval_errors = total_sku - successful
        col1, col2, col3 = st.columns(3)
        col1.metric("Total SKU", total_sku)
        col2.metric("Successfully Retrieved", successful)
        col3.metric("Retrieval Errors", retrieval_errors)

        st.subheader("Scraped Prices")
        copy_all_button(result_df, "copy-scraped-prices")
        
        st.dataframe(
            result_df,
            use_container_width=True,
            hide_index=True,
        )

        error_df = result_df[result_df["Retrieval Error"] != ""]
        if not error_df.empty:
            st.subheader("Retrieval Errors")
            st.dataframe(error_df[["SKU", "Retrieval Error"]], use_container_width=True, hide_index=True)

    elif mode == "Full Verification":
        result_df = st.session_state["verification_result"]
        final_df = st.session_state["final_df"]
        summary = st.session_state["summary"]
        st.header(f"{result_environment} Verification Dashboard")

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Total SKU", summary["Total SKU"])
        col2.metric("Successfully Mapped", f'{summary["Successfully Mapped"]}/{summary["Total SKU"]}')
        col3.metric("Price Mismatch", summary["Price Mismatch"])
        col4.metric("Retrieval Errors", summary["Retrieval Errors"])

        col1, col2, col3 = st.columns(3)
        col1.metric("PASS", summary["PASS"])
        col2.metric("FAIL", summary["Price Mismatch"])
        col3.metric("ERROR", summary["ERROR"])

        st.subheader("Verification Results")
        copy_all_button(result_df, "copy-verification-results")
        
        st.dataframe(
            result_df,
            use_container_width=True,
            hide_index=True,
        )

        mismatch_df = result_df[result_df["Verification Status"] == "🔴 FAIL"]
        if not mismatch_df.empty:
            st.subheader("Price Mismatch")
            st.dataframe(mismatch_df, use_container_width=True, hide_index=True)

        error_df = final_df[final_df["Retrieval Error"] != ""]
        if not error_df.empty:
            st.subheader("Retrieval Errors")
            st.dataframe(error_df[["SKU", "Retrieval Error"]], use_container_width=True, hide_index=True)

        mapping_error_df = final_df[final_df["Mapping Status"] != "Mapped"]
        if not mapping_error_df.empty:
            st.subheader("SKU Mapping Errors")
            st.dataframe(mapping_error_df[["SKU", "Style Code"]], use_container_width=True, hide_index=True)

        duplicate_articles = st.session_state.get("duplicate_articles", [])
        if duplicate_articles:
            st.warning("Duplicate Articles found: " + ", ".join(duplicate_articles))


# ==========================================
# 06. OPTIONAL EXCEL EXPORT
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
    env_prefix = "Stag" if export_environment == "Staging" else "Prod"
    file_name = f"Pricing_{env_prefix}_{datetime.now().strftime('%d%m%y')}.xlsx"

    st.download_button(
        label="⬇️ Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True
    )
