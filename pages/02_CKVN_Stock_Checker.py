
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import streamlit as st

from modules.stock_checker import create_session, get_ats, get_product_info


st.title("CKVN Stock Checker")
st.caption(
    "Check available-to-sell (ATS) by SKU and size for Charles & Keith Vietnam."
)


# =========================================================
# 1. INPUT
# =========================================================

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
)


# =========================================================
# 2. HELPER FUNCTIONS
# =========================================================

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


def get_ats_value(value):
    return pd.to_numeric(
        pd.Series([value]), errors="coerce"
    ).fillna(0).iloc[0]


def get_product_status(item):
    if item["Has error"]:
        return "Check error"

    if item["Available sizes"] == 0:
        return "Sold out"

    if item["Sold sizes"] == 0:
        return "In stock"

    return "Partially in stock"


# =========================================================
# 3. CHECK STOCK
# =========================================================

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

            status_text.write(
                f"[{index}/{total_skus}] Getting product information: {sku}"
            )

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

        expected_columns = [
            "Product ID",
            "SKU",
            "Size",
            "ATS",
            "Status",
            "Error",
        ]

        result_df = result_df.reindex(columns=expected_columns)

        st.session_state["ckvn_stock_result"] = result_df
        st.session_state["ckvn_stock_sku_count"] = total_skus

        status_text.success("Stock check completed.")


# =========================================================
# 4. ATS SUMMARY & PRODUCT INVENTORY
# =========================================================

if "ckvn_stock_result" in st.session_state:

    result_df = st.session_state["ckvn_stock_result"].copy()

    st.divider()
    st.subheader("ATS Summary")

    # Prepare product groups
    product_rows = []

    for sku, group in result_df.groupby(
        "SKU", sort=False, dropna=False
    ):

        valid_sizes = group[
            group["Size"].astype(str) != ""
        ].copy()

        valid_sizes["ATS_numeric"] = pd.to_numeric(
            valid_sizes["ATS"], errors="coerce"
        ).fillna(0)

        available_count = int(
            (valid_sizes["Status"] == "IN_STOCK").sum()
        )

        sold_count = int(
            (valid_sizes["Status"] == "NOT_AVAILABLE").sum()
        )

        product_errors = group[
            group["Status"].isin(["ERROR", "PRODUCT_ERROR"])
        ]

        product_rows.append({
            "SKU": sku,
            "Total ATS": int(valid_sizes["ATS_numeric"].sum()),
            "Available sizes": available_count,
            "Sold sizes": sold_count,
            "Size count": len(valid_sizes),
            "Has error": not product_errors.empty,
            "Rows": group,
        })


    # =====================================================
    # 5. SEARCH, FILTER & SORT
    # =====================================================

    st.subheader("Product Inventory")

    controls = st.columns([2, 1, 1])

    search_text = controls[0].text_input(
        "Search SKU",
        placeholder="Type a SKU to find a product...",
    )

    status_filter = controls[1].selectbox(
        "Stock status",
        [
            "All products",
            "In stock",
            "Partially in stock",
            "Sold out",
            "Has errors",
        ],
    )

    sort_option = controls[2].selectbox(
        "Sort by",
        [
            "Input order",
            "Highest ATS",
            "Lowest ATS",
            "Most sold sizes",
        ],
    )


    visible_products = product_rows.copy()

    if search_text.strip():

        visible_products = [
            item for item in visible_products
            if search_text.strip().lower()
            in str(item["SKU"]).lower()
        ]


    if status_filter == "In stock":

        visible_products = [
            item for item in visible_products
            if item["Available sizes"] == item["Size count"]
            and item["Size count"] > 0
            and not item["Has error"]
        ]

    elif status_filter == "Partially in stock":

        visible_products = [
            item for item in visible_products
            if item["Available sizes"] > 0
            and item["Sold sizes"] > 0
        ]

    elif status_filter == "Sold out":

        visible_products = [
            item for item in visible_products
            if item["Size count"] > 0
            and item["Available sizes"] == 0
            and not item["Has error"]
        ]

    elif status_filter == "Has errors":

        visible_products = [
            item for item in visible_products
            if item["Has error"]
        ]


    if sort_option == "Highest ATS":

        visible_products.sort(
            key=lambda item: item["Total ATS"],
            reverse=True,
        )

    elif sort_option == "Lowest ATS":

        visible_products.sort(
            key=lambda item: item["Total ATS"],
        )

    elif sort_option == "Most sold sizes":

        visible_products.sort(
            key=lambda item: item["Sold sizes"],
            reverse=True,
        )


    st.caption(
        f"Showing {len(visible_products)} of {len(product_rows)} products"
    )


    # =====================================================
    # 6. PRODUCT CARDS
    # =====================================================

    if not visible_products:

        st.info("No products match the selected search and filters.")

    for item in visible_products:

        group = item["Rows"].copy()

        size_rows = group[
            group["Size"].astype(str) != ""
        ].copy()

        size_rows["ATS_numeric"] = pd.to_numeric(
            size_rows["ATS"], errors="coerce"
        ).fillna(0)

        sku = str(item["SKU"])

        availability = get_product_status(item)

        with st.container(border=True):

            # ---------------------------------------------
            # ATS SUMMARY
            # ---------------------------------------------

            heading_cols = st.columns([3, 1.2, 1])

            heading_cols[0].markdown(
                f"**{sku}**"
            )

            heading_cols[1].caption("Availability")
            heading_cols[1].write(availability)

            heading_cols[2].caption("Total ATS")
            heading_cols[2].markdown(
                f"### {item['Total ATS']}"
            )

            st.caption(
                f"{item['Available sizes']} of "
                f"{item['Size count']} sizes in stock"
            )


            # ---------------------------------------------
            # PRODUCT DETAILS - VISUAL SIZE CARDS
            # ---------------------------------------------

            with st.expander("Product Details", expanded=True):

                if not size_rows.empty:

                    sorted_sizes = size_rows.sort_values(
                        "Size",
                        key=lambda col: col.astype(str),
                    )

                    size_cols = st.columns(
                        min(len(sorted_sizes), 8)
                    )

                    for size_index, (_, size_row) in enumerate(
                        sorted_sizes.iterrows()
                    ):

                        col = size_cols[
                            size_index % len(size_cols)
                        ]

                        size = size_row["Size"]
                        ats = size_row["ATS_numeric"]
                        status = size_row["Status"]

                        if status == "IN_STOCK" and ats > 0:

                            col.success(
                                f"**{size}**\n\n{int(ats)} ATS"
                            )

                        elif status == "NOT_AVAILABLE":

                            col.error(
                                f"**{size}**\n\nSold"
                            )

                        else:

                            col.warning(
                                f"**{size}**\n\nCheck"
                            )

                else:

                    st.warning(
                        "No size information available."
                    )


    # =====================================================
    # 7. ERROR LOG
    # =====================================================

    error_df = result_df[
        result_df["Status"].isin(["ERROR", "PRODUCT_ERROR"])
    ]

    if not error_df.empty:

        with st.expander(
            f"View errors ({len(error_df)})"
        ):

            st.dataframe(
                error_df,
                use_container_width=True,
                hide_index=True,
            )


    # =====================================================
    # 8. EXPORT EXCEL - KEEP RAW DATA
    # =====================================================

    output = io.BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl",
    ) as writer:

        result_df.to_excel(
            writer,
            sheet_name="ATS Details",
            index=False,
        )

    file_name = (
        f"CKVN_Stock_{datetime.now().strftime('%d%m%y_%H%M')}.xlsx"
    )

    st.download_button(
        "Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
