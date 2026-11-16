import streamlit as st
import pandas as pd
import io
import re

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from modules.staging_scraper import get_staging_price


st.set_page_config(
    page_title="Verify Price Staging",
    page_icon="🛍️",
    layout="wide"
)

st.title("Verify Price - Staging")
st.caption("Upload price file, enter SKUs and run price verification.")


# ==========================================
# 01. INPUT
# ==========================================

price_file = st.file_uploader(
    "Upload Price File",
    type=["xlsx", "xls", "txt"]
)

sku_input = st.text_area(
    "Enter Staging SKUs",
    height=180,
    placeholder="Paste SKUs here, one SKU per line."
)

site_date = st.text_input(
    "Site Date",
    value="202611180909"
)


# ==========================================
# 02. HELPER FUNCTIONS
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


def load_price_file(file):

    if file.name.endswith((".xlsx", ".xls")):
        df = pd.read_excel(file)

    else:
        df = pd.read_csv(
            file,
            sep=None,
            engine="python"
        )

    df.columns = df.columns.astype(str).str.strip()

    missing_columns = [
        col for col in REQUIRED_COLUMNS
        if col not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            "Missing columns: " + ", ".join(missing_columns)
        )

    df["Article"] = (
        df["Article"]
        .astype(str)
        .str.strip()
    )

    for col in ["Price", "Special_price"]:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    return df


def parse_sku_list(text):

    skus = re.split(r"[\n,;]+", text)

    return list(dict.fromkeys(
        sku.strip()
        for sku in skus
        if sku.strip()
    ))


def verify_prices(df):

    results = []

    for _, row in df.iterrows():

        sku = row["SKU"]
        expected = row["Expected Price"]
        actual = row["Staging Current Price"]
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

        elif pd.isna(actual):

            status = "🟠 ERROR"
            difference = None
            note = "Staging current price not found."

        elif pd.isna(expected):

            status = "🟠 ERROR"
            difference = None
            note = "Reference price not found."

        else:

            difference = actual - expected

            if difference == 0:

                status = "🟢 PASS"
                note = "Price matched."

            else:

                status = "🔴 FAIL"
                note = (
                    f"Expected: {expected:,.0f} / "
                    f"Actual: {actual:,.0f}"
                )

        results.append({
            "SKU": sku,
            "Style Code": row["Style Code"],
            "Input Full Price": row["Price"],
            "Input Special Price": row["Special_price"],
            "Staging Full Price": row["Staging Full Price"],
            "Staging Current Price": actual,
            "Price Difference": difference,
            "Verification Status": status,
            "Note / Detail": note
        })

    return pd.DataFrame(results)


# ==========================================
# 03. RUN VERIFICATION
# ==========================================

if st.button(
    "🚀 RUN VERIFICATION",
    type="primary",
    use_container_width=True
):

    if price_file is None:
        st.error("Please upload a Price File.")

    elif not sku_input.strip():
        st.error("Please enter at least one SKU.")

    elif not site_date.strip():
        st.error("Please enter Site Date.")

    else:

        try:

            username = st.secrets["STAGING_USERNAME"]
            password = st.secrets["STAGING_PASSWORD"]

            progress = st.progress(0)
            status_text = st.empty()

            # 1. Load Price File
            status_text.write("1/5 - Loading Price File...")

            price_df = load_price_file(price_file)

            progress.progress(10)

            # 2. SKU Mapping
            status_text.write("2/5 - Mapping SKUs...")

            sku_list = parse_sku_list(sku_input)

            sku_mapping = pd.DataFrame({
                "SKU": sku_list
            })

            sku_mapping["Style Code"] = (
                sku_mapping["SKU"]
                .str.split("_")
                .str[0]
            )

            duplicate_articles = price_df[
                price_df["Article"].duplicated(keep=False)
            ]["Article"].unique()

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

            merged_df["Mapping Status"] = merged_df[
                "Article"
            ].notna().map({
                True: "Mapped",
                False: "Not Found"
            })

            merged_df["Expected Price"] = (
                merged_df["Special_price"]
                .combine_first(merged_df["Price"])
            )

            progress.progress(20)

            # 3. Staging Scraper
            status_text.write(
                f"3/5 - Scraping Staging Prices "
                f"({len(sku_list)} SKUs)..."
            )

            scraper_results = []

            with ThreadPoolExecutor(max_workers=10) as executor:

                futures = {
                    executor.submit(
                        get_staging_price,
                        sku,
                        site_date,
                        username,
                        password
                    ): sku
                    for sku in sku_list
                }

                for i, future in enumerate(as_completed(futures)):

                    try:
                        scraper_results.append(future.result())

                    except Exception as e:
                        scraper_results.append({
                            "SKU": futures[future],
                            "Staging Full Price": None,
                            "Staging Current Price": None,
                            "Discount (%)": None,
                            "Retrieval Error": str(e)
                        })

                    progress.progress(
                        20 + int(55 * (i + 1) / len(sku_list))
                    )

            staging_df = pd.DataFrame(scraper_results)

            # 4. Merge Scraping Results
            status_text.write("4/5 - Verifying Prices...")

            final_df = merged_df.merge(
                staging_df,
                on="SKU",
                how="left"
            )

            final_df["Retrieval Error"] = (
                final_df["Retrieval Error"].fillna("")
            )

            result_df = verify_prices(final_df)

            progress.progress(90)

            # 5. Dashboard
            status_text.write("5/5 - Preparing Dashboard...")

            total_sku = len(result_df)

            mapped = (
                final_df["Mapping Status"] == "Mapped"
            ).sum()

            retrieval_errors = (
                final_df["Retrieval Error"] != ""
            ).sum()

            passed = (
                result_df["Verification Status"] == "🟢 PASS"
            ).sum()

            failed = (
                result_df["Verification Status"] == "🔴 FAIL"
            ).sum()

            errors = (
                result_df["Verification Status"] == "🟠 ERROR"
            ).sum()

            progress.progress(100)
            status_text.success("Verification completed!")

            # Save results
            st.session_state["verification_result"] = result_df
            st.session_state["final_df"] = final_df

            st.session_state["summary"] = {
                "Total SKU": total_sku,
                "Successfully Mapped": mapped,
                "Price Mismatch": failed,
                "Retrieval Errors": retrieval_errors,
                "PASS": passed,
                "ERROR": errors
            }

            st.session_state["duplicate_articles"] = list(
                duplicate_articles
            )

        except Exception as e:

            st.error(f"Verification failed: {str(e)}")


# ==========================================
# 04. DASHBOARD
# ==========================================

if "verification_result" in st.session_state:

    result_df = st.session_state["verification_result"]
    summary = st.session_state["summary"]
    final_df = st.session_state["final_df"]

    st.divider()
    st.header("Verification Dashboard")

    col1, col2, col3, col4 = st.columns(4)

    col1.metric(
        "Total SKU",
        summary["Total SKU"]
    )

    col2.metric(
        "Successfully Mapped",
        f'{summary["Successfully Mapped"]}/{summary["Total SKU"]}'
    )

    col3.metric(
        "Price Mismatch",
        summary["Price Mismatch"]
    )

    col4.metric(
        "Retrieval Errors",
        summary["Retrieval Errors"]
    )

    st.subheader("Verification Results")

    col1, col2, col3 = st.columns(3)

    col1.metric("PASS", summary["PASS"])
    col2.metric("FAIL", summary["Price Mismatch"])
    col3.metric("ERROR", summary["ERROR"])

    st.dataframe(
        result_df,
        use_container_width=True,
        hide_index=True
    )

    # Mismatch list
    mismatch_df = result_df[
        result_df["Verification Status"] == "🔴 FAIL"
    ]

    if not mismatch_df.empty:

        st.subheader("Price Mismatch")

        st.dataframe(
            mismatch_df,
            use_container_width=True,
            hide_index=True
        )

    # Retrieval errors
    error_df = final_df[
        final_df["Retrieval Error"] != ""
    ]

    if not error_df.empty:

        st.subheader("Retrieval Errors")

        st.dataframe(
            error_df[[
                "SKU",
                "Retrieval Error"
            ]],
            use_container_width=True,
            hide_index=True
        )

    # Mapping errors
    mapping_error_df = final_df[
        final_df["Mapping Status"] != "Mapped"
    ]

    if not mapping_error_df.empty:

        st.subheader("SKU Mapping Errors")

        st.dataframe(
            mapping_error_df[[
                "SKU",
                "Style Code"
            ]],
            use_container_width=True,
            hide_index=True
        )

    # Duplicate Articles
    duplicate_articles = st.session_state.get(
        "duplicate_articles",
        []
    )

    if duplicate_articles:

        st.warning(
            "Duplicate Articles found: "
            + ", ".join(duplicate_articles)
        )

    # ==========================================
    # 05. OPTIONAL EXCEL EXPORT
    # ==========================================

    st.divider()
    st.subheader("Export Results")

    output = io.BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl"
    ) as writer:

        result_df.to_excel(
            writer,
            sheet_name="SKU Details",
            index=False
        )

    file_name = (
        f"Pricing_Stag_{datetime.now().strftime('%d%m%y')}.xlsx"
    )

    st.download_button(
        label="⬇️ Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        use_container_width=True
    )
