import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import streamlit as st

from modules.stock_checker import create_session, get_ats, get_product_info

st.title("CKVN Stock Checker")
st.caption("Check available-to-sell (ATS) by SKU and size for Charles & Keith Vietnam.")

sku_input = st.text_area(
    "Enter SKUs",
    height=180,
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
    result_df = st.session_state["ckvn_stock_result"].copy()
    st.divider()
    st.subheader("ATS Summary")

    total_skus = st.session_state.get("ckvn_stock_sku_count", result_df["SKU"].nunique())
    size_df = result_df[result_df["Size"].astype(str) != ""].copy()
    size_df["ATS_numeric"] = pd.to_numeric(size_df["ATS"], errors="coerce").fillna(0)

    in_stock = int((size_df["Status"] == "IN_STOCK").sum())
    sold = int((size_df["Status"] == "NOT_AVAILABLE").sum())
    errors = int(result_df["Status"].isin(["ERROR", "PRODUCT_ERROR"]).sum())
    total_ats = int(size_df["ATS_numeric"].sum())

    metric_cols = st.columns(5)
    metric_cols[0].metric("Total SKUs", total_skus)
    metric_cols[1].metric("Size records", len(size_df))
    metric_cols[2].metric("In-stock sizes", in_stock)
    metric_cols[3].metric("Sold sizes", sold)
    metric_cols[4].metric("Total ATS", total_ats)

    # Prepare one inventory summary row per SKU.
    product_rows = []
    for sku, group in result_df.groupby("SKU", sort=False, dropna=False):
        valid_sizes = group[group["Size"].astype(str) != ""].copy()
        valid_sizes["ATS_numeric"] = pd.to_numeric(
            valid_sizes["ATS"], errors="coerce"
        ).fillna(0)
        available_count = int((valid_sizes["Status"] == "IN_STOCK").sum())
        sold_count = int((valid_sizes["Status"] == "NOT_AVAILABLE").sum())
        product_errors = group[group["Status"].isin(["ERROR", "PRODUCT_ERROR"])]
        product_rows.append({
            "SKU": sku,
            "Total ATS": int(valid_sizes["ATS_numeric"].sum()),
            "Available sizes": available_count,
            "Sold sizes": sold_count,
            "Size count": len(valid_sizes),
            "Has error": not product_errors.empty,
            "Rows": group,
        })

    inventory_df = pd.DataFrame([
        {key: value for key, value in item.items() if key != "Rows"}
        for item in product_rows
    ])

    st.subheader("Product Inventory")
    controls = st.columns([2, 1, 1])
    search_text = controls[0].text_input(
        "Search SKU", placeholder="Type a SKU to find a product..."
    )
    status_filter = controls[1].selectbox(
        "Stock status",
        ["All products", "In stock", "Partially in stock", "Sold out", "Has errors"],
    )
    sort_option = controls[2].selectbox(
        "Sort by",
        ["Input order", "Highest ATS", "Lowest ATS", "Most sold sizes"],
    )

    visible_products = product_rows.copy()
    if search_text.strip():
        visible_products = [
            item for item in visible_products
            if search_text.strip().lower() in str(item["SKU"]).lower()
        ]

    if status_filter == "In stock":
        visible_products = [item for item in visible_products if item["Available sizes"] == item["Size count"] and item["Size count"] > 0]
    elif status_filter == "Partially in stock":
        visible_products = [item for item in visible_products if item["Available sizes"] > 0 and item["Sold sizes"] > 0]
    elif status_filter == "Sold out":
        visible_products = [item for item in visible_products if item["Size count"] > 0 and item["Available sizes"] == 0]
    elif status_filter == "Has errors":
        visible_products = [item for item in visible_products if item["Has error"]]

    if sort_option == "Highest ATS":
        visible_products.sort(key=lambda item: item["Total ATS"], reverse=True)
    elif sort_option == "Lowest ATS":
        visible_products.sort(key=lambda item: item["Total ATS"])
    elif sort_option == "Most sold sizes":
        visible_products.sort(key=lambda item: item["Sold sizes"], reverse=True)

    st.caption(f"Showing {len(visible_products)} of {len(product_rows)} products")

    if not visible_products:
        st.info("No products match the selected search and filters.")

    for item in visible_products:
        group = item["Rows"].copy()
        size_rows = group[group["Size"].astype(str) != ""].copy()
        size_rows["ATS_numeric"] = pd.to_numeric(size_rows["ATS"], errors="coerce").fillna(0)
        sku = str(item["SKU"])

        if item["Has error"]:
            product_badge = "Check error"
        elif item["Available sizes"] == 0:
            product_badge = "Sold out"
        elif item["Sold sizes"] == 0:
            product_badge = "All sizes in stock"
        else:
            product_badge = "Partially in stock"

        with st.container(border=True):
            heading_cols = st.columns([3, 1, 1])
            heading_cols[0].markdown(f"**{sku}**")
            heading_cols[1].caption("Availability")
            heading_cols[1].write(product_badge)
            heading_cols[2].caption("Total ATS")
            heading_cols[2].markdown(f"### {item['Total ATS']}")

            if not size_rows.empty:
                st.caption(
                    f"{item['Available sizes']} of {item['Size count']} sizes in stock"
                )
                size_cols = st.columns(min(len(size_rows), 8))
                for size_index, (_, size_row) in enumerate(
                    size_rows.sort_values("Size", key=lambda col: col.astype(str)).iterrows()
                ):
                    col = size_cols[size_index % len(size_cols)]
                    ats_value = size_row["ATS_numeric"]
                    if size_row["Status"] == "IN_STOCK" and ats_value > 0:
                        col.success(f"**{size_row['Size']}**\n\n{int(ats_value)} ATS")
                    elif size_row["Status"] == "NOT_AVAILABLE":
                        col.error(f"**{size_row['Size']}**\n\nSold")
                    else:
                        col.warning(f"**{size_row['Size']}**\n\nCheck")

            with st.expander("View product details and Product IDs"):
                detail_columns = ["Product ID", "Size", "ATS", "Status", "Error"]
                st.dataframe(
                    group.reindex(columns=detail_columns),
                    use_container_width=True,
                    hide_index=True,
                )

    error_df = result_df[result_df["Status"].isin(["ERROR", "PRODUCT_ERROR"])]
    if not error_df.empty:
        with st.expander(f"View errors ({len(error_df)})"):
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
