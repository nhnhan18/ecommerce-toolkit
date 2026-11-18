import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import local

import pandas as pd
import streamlit as st

from modules.stock_checker import create_session, get_ats, get_product_info

st.title("CKVN Stock Checker")
st.caption("Check available-to-sell (ATS) by SKU and size for Charles & Keith Vietnam.")

sku_input = st.text_area(
    "Enter SKUs",
    height=220,
    placeholder="Paste SKUs here, one SKU per line.",
    help="You can paste multiple SKUs separated by new lines, commas, or semicolons.",
)
max_workers = st.select_slider(
    "Parallel requests per product",
    options=[1, 2, 3, 5, 8],
    value=5,
    help="Higher values may be faster but send more simultaneous requests to the website.",
)


def parse_sku_list(text):
    raw_skus = re.split(r"[\n,;]+", text)
    cleaned = [sku.strip().rstrip("\\").strip() for sku in raw_skus]
    return list(dict.fromkeys(sku for sku in cleaned if sku))


def check_one_size(product_info, size):
    # Use an independent session per worker to avoid sharing Session across threads.
    session = create_session()
    try:
        return get_ats(session, product_info, size)
    except Exception as exc:
        return {
            "Product ID": "",
            "SKU": product_info["sku"],
            "Size": size["label"],
            "ATS": None,
            "Status": "ERROR",
            "Error": str(exc),
        }
    finally:
        session.close()


if st.button("Check Stock", type="primary", use_container_width=True):
    sku_list = parse_sku_list(sku_input)

    if not sku_list:
        st.warning("Please enter at least one SKU.")
    else:
        all_results = []
        progress = st.progress(0)
        status_text = st.empty()
        total_skus = len(sku_list)

        for index, sku in enumerate(sku_list, start=1):
            status_text.write(f"[{index}/{total_skus}] Getting product information: {sku}")
            product_session = create_session()
            try:
                product_info = get_product_info(product_session, sku)
                sizes = product_info["sizes"]
                status_text.write(
                    f"[{index}/{total_skus}] Checking {sku} ({len(sizes)} sizes)..."
                )

                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    size_results = list(
                        executor.map(
                            lambda size: check_one_size(product_info, size),
                            sizes,
                        )
                    )
                all_results.extend(size_results)

            except Exception as exc:
                all_results.append({
                    "Product ID": "",
                    "SKU": sku,
                    "Size": "",
                    "ATS": None,
                    "Status": "PRODUCT_ERROR",
                    "Error": str(exc),
                })
            finally:
                product_session.close()

            progress.progress(index / total_skus)

        result_df = pd.DataFrame(all_results)
        expected_columns = ["Product ID", "SKU", "Size", "ATS", "Status", "Error"]
        result_df = result_df.reindex(columns=expected_columns)

        st.session_state["ckvn_stock_result"] = result_df
        st.session_state["ckvn_stock_sku_count"] = total_skus
        status_text.success("Stock check completed.")


if "ckvn_stock_result" in st.session_state:
    result_df = st.session_state["ckvn_stock_result"]
    st.divider()
    st.subheader("ATS Summary")

    total_skus = st.session_state.get("ckvn_stock_sku_count", result_df["SKU"].nunique())
    total_size_rows = len(result_df[result_df["Size"].astype(str) != ""])
    in_stock = int((result_df["Status"] == "IN_STOCK").sum())
    out_of_stock = int((result_df["Status"] == "NOT_AVAILABLE").sum())
    errors = int(result_df["Status"].isin(["ERROR", "PRODUCT_ERROR"]).sum())
    total_ats = pd.to_numeric(result_df["ATS"], errors="coerce").fillna(0).sum()

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Total SKUs", total_skus)
    col2.metric("Size records", total_size_rows)
    col3.metric("In-stock sizes", in_stock)
    col4.metric("Out-of-stock sizes", out_of_stock)
    col5.metric("Total ATS", int(total_ats))

    st.dataframe(result_df, use_container_width=True, hide_index=True)

    error_df = result_df[result_df["Status"].isin(["ERROR", "PRODUCT_ERROR"])]
    if not error_df.empty:
        st.warning("Some products or sizes could not be checked. Review the errors below.")
        st.dataframe(error_df, use_container_width=True, hide_index=True)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        result_df.to_excel(writer, sheet_name="ATS Details", index=False)

    file_name = f"CKVN_Stock_{datetime.now().strftime('%d%m%y_%H%M')}.xlsx"
    st.download_button(
        "Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
