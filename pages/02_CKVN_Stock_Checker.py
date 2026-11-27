from modules.ui import apply_dashboard_style
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import streamlit as st
from modules.ui import apply_global_styles

from modules.stock_checker import (
    create_session,
    get_ats,
    get_product_info,
)


# =========================================================
# 1. PAGE CONFIGURATION
# =========================================================

st.set_page_config(page_title="CKVN Stock Checker", page_icon="📦", layout="wide")
apply_dashboard_style()
apply_global_styles()

st.title("CKVN Stock Checker")

st.caption(
    "Check available-to-sell (ATS) by SKU and size "
    "for Charles & Keith Vietnam."
)


# =========================================================
# 2. INPUT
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
    help="Higher values may be faster but send more simultaneous requests to the website.",
)


# =========================================================
# 3. HELPER FUNCTIONS
# =========================================================

def parse_sku_list(text):
    raw_skus = re.split(r"[\n,;]+", text)

    cleaned = [
        sku.strip().rstrip("\\").strip()
        for sku in raw_skus
    ]

    return list(dict.fromkeys(
        sku for sku in cleaned if sku
    ))


def check_one_size(product_info, size):
    session = create_session()

    try:
        return get_ats(
            session,
            product_info,
            size,
        )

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


# =========================================================
# 4. CHECK STOCK
# =========================================================

if st.button(
    "Check Stock",
    type="primary",
    use_container_width=True,
):

    sku_list = parse_sku_list(sku_input)

    if not sku_list:
        st.warning("Please enter at least one SKU.")

    else:
        all_results = []
        product_images = {}

        progress = st.progress(0)
        status_text = st.empty()

        total_skus = len(sku_list)

        for index, sku in enumerate(
            sku_list,
            start=1,
        ):

            status_text.write(
                f"[{index}/{total_skus}] "
                f"Getting product information: {sku}"
            )

            product_session = create_session()

            try:
                # Get product information and image URL
                product_info = get_product_info(
                    product_session,
                    sku,
                )

                product_images[sku] = product_info.get(
                    "image_url",
                    "",
                )

                sizes = product_info["sizes"]

                status_text.write(
                    f"[{index}/{total_skus}] "
                    f"Checking {sku} ({len(sizes)} sizes)..."
                )

                # Check ATS for all sizes
                with ThreadPoolExecutor(
                    max_workers=max_workers
                ) as executor:

                    size_results = list(
                        executor.map(
                            lambda size: check_one_size(
                                product_info,
                                size,
                            ),
                            sizes,
                        )
                    )

                all_results.extend(size_results)

            except Exception as exc:

                product_images[sku] = ""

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

            progress.progress(
                index / total_skus
            )

        # Save results
        result_df = pd.DataFrame(all_results)

        expected_columns = [
            "Product ID",
            "SKU",
            "Size",
            "ATS",
            "Status",
            "Error",
        ]

        result_df = result_df.reindex(
            columns=expected_columns
        )

        st.session_state["ckvn_stock_result"] = result_df
        st.session_state["ckvn_stock_images"] = product_images
        st.session_state["ckvn_stock_sku_count"] = total_skus

        status_text.success(
            "Stock check completed."
        )


# =========================================================
# 5. PRODUCT INVENTORY
# =========================================================

if "ckvn_stock_result" in st.session_state:

    result_df = st.session_state[
        "ckvn_stock_result"
    ].copy()

    product_images = st.session_state.get(
        "ckvn_stock_images",
        {},
    )

    st.divider()
    st.subheader("Product Inventory")

    # -----------------------------------------------------
    # 5.1 Build product summary
    # -----------------------------------------------------

    product_rows = []

    for sku, group in result_df.groupby(
        "SKU",
        sort=False,
        dropna=False,
    ):

        valid_sizes = group[
            group["Size"].astype(str) != ""
        ].copy()

        valid_sizes["ATS_numeric"] = pd.to_numeric(
            valid_sizes["ATS"],
            errors="coerce",
        ).fillna(0)

        available_count = int(
            (valid_sizes["Status"] == "IN_STOCK").sum()
        )

        sold_count = int(
            (valid_sizes["Status"] == "NOT_AVAILABLE").sum()
        )

        product_errors = group[
            group["Status"].isin([
                "ERROR",
                "PRODUCT_ERROR",
            ])
        ]

        product_rows.append({
            "SKU": sku,
            "Total ATS": int(
                valid_sizes["ATS_numeric"].sum()
            ),
            "Available sizes": available_count,
            "Sold sizes": sold_count,
            "Size count": len(valid_sizes),
            "Has error": not product_errors.empty,
            "Rows": group,
        })

    # -----------------------------------------------------
    # 5.2 Search, filter and sort
    # -----------------------------------------------------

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

    # Search
    if search_text.strip():

        visible_products = [
            item
            for item in visible_products
            if search_text.strip().lower()
            in str(item["SKU"]).lower()
        ]

    # Filter
    if status_filter == "In stock":

        visible_products = [
            item
            for item in visible_products
            if item["Available sizes"] == item["Size count"]
            and item["Size count"] > 0
            and not item["Has error"]
        ]

    elif status_filter == "Partially in stock":

        visible_products = [
            item
            for item in visible_products
            if item["Available sizes"] > 0
            and item["Sold sizes"] > 0
        ]

    elif status_filter == "Sold out":

        visible_products = [
            item
            for item in visible_products
            if item["Size count"] > 0
            and item["Available sizes"] == 0
            and not item["Has error"]
        ]

    elif status_filter == "Has errors":

        visible_products = [
            item
            for item in visible_products
            if item["Has error"]
        ]

    # Sort
    if sort_option == "Highest ATS":

        visible_products.sort(
            key=lambda item: item["Total ATS"],
            reverse=True,
        )

    elif sort_option == "Lowest ATS":

        visible_products.sort(
            key=lambda item: item["Total ATS"]
        )

    elif sort_option == "Most sold sizes":

        visible_products.sort(
            key=lambda item: item["Sold sizes"],
            reverse=True,
        )

    st.caption(
        f"Showing {len(visible_products)} "
        f"of {len(product_rows)} products"
    )

    if not visible_products:

        st.info(
            "No products match the selected search and filters."
        )

    # -----------------------------------------------------
    # 5.3 Render product cards with images
    # -----------------------------------------------------

    for item in visible_products:

        group = item["Rows"].copy()

        size_rows = group[
            group["Size"].astype(str) != ""
        ].copy()

        size_rows["ATS_numeric"] = pd.to_numeric(
            size_rows["ATS"],
            errors="coerce",
        ).fillna(0)

        sku = str(item["SKU"])

        # Determine availability
        if item["Has error"]:

            availability = "Check error"

        elif item["Available sizes"] == 0:

            availability = "Sold out"

        elif item["Sold sizes"] == 0:

            availability = "In stock"

        else:

            availability = "Partially in stock"

        # Product card
        with st.container(border=True):

            image_col, info_col = st.columns(
                [1, 4],
                gap="large",
            )

            # ---------------------------------------------
            # Product image
            # ---------------------------------------------

            with image_col:

                image_url = product_images.get(
                    sku,
                    "",
                )

                if image_url:

                    st.image(
                        image_url,
                        use_container_width=True,
                    )

                else:

                    st.markdown(
                        """
                        <div style="
                            height:170px;
                            display:flex;
                            align-items:center;
                            justify-content:center;
                            background:#f5f5f5;
                            border-radius:8px;
                            color:#888;
                            font-size:13px;
                        ">
                            Image unavailable
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

            # ---------------------------------------------
            # Product summary and size ATS
            # ---------------------------------------------

            with info_col:

                summary_cols = st.columns([2, 1])

                summary_cols[0].markdown(
                    f"**{sku}**"
                )

                summary_cols[0].caption(
                    "Availability"
                )

                summary_cols[0].write(
                    availability
                )

                summary_cols[1].caption(
                    "Total ATS"
                )

                summary_cols[1].markdown(
                    f"### {item['Total ATS']}"
                )

                st.caption(
                    f"{item['Available sizes']} of "
                    f"{item['Size count']} sizes in stock"
                )

                # Size ATS tiles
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

                        ats_value = size_row["ATS_numeric"]

                        if (
                            size_row["Status"] == "IN_STOCK"
                            and ats_value > 0
                        ):

                            col.success(
                                f"**{size_row['Size']}**\n\n"
                                f"{int(ats_value)} ATS"
                            )

                        elif size_row["Status"] == "NOT_AVAILABLE":

                            col.error(
                                f"**{size_row['Size']}**\n\n"
                                "Sold"
                            )

                        else:

                            col.warning(
                                f"**{size_row['Size']}**\n\n"
                                "Check"
                            )

            # Product IDs
            with st.expander("View Product IDs"):

                st.dataframe(
                    group[
                        ["Product ID", "Size"]
                    ].copy(),
                    use_container_width=True,
                    hide_index=True,
                )


    # =====================================================
    # 6. ERROR LOG
    # =====================================================

    error_df = result_df[
        result_df["Status"].isin([
            "ERROR",
            "PRODUCT_ERROR",
        ])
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
    # 7. EXCEL EXPORT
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
        f"CKVN_Stock_"
        f"{datetime.now().strftime('%d%m%y_%H%M')}.xlsx"
    )

    st.download_button(
        "Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        use_container_width=True,
    )
