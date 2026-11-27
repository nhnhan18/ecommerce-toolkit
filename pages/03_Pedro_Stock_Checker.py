from modules.ui import apply_dashboard_style
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import streamlit as st
from modules.ui import apply_global_styles

from modules.pedro_stock_checker import (
    create_session,
    get_ats,
    get_product_info,
)


st.set_page_config(page_title="Pedro Stock Checker", page_icon="🧸", layout="wide")
apply_dashboard_style()
apply_global_styles()

st.title("Pedro Stock Checker")
st.caption(
    "Check available-to-sell (ATS) by SKU or product URL and size "
    "for Pedro Vietnam."
)

product_input = st.text_area(
    "Enter product SKUs or URLs",
    height=180,
    placeholder="Paste one Pedro SKU or product URL per line.",
    help="Accepts product SKUs or full Pedro product URLs, separated by new lines, commas, or semicolons.",
)
max_workers = st.select_slider(
    "Parallel requests per product",
    options=[1, 2, 3, 5, 8],
    value=3,
    help="Higher values send more simultaneous requests to Pedro.",
)


def parse_product_list(text):
    raw_items = re.split(r"[\n,;]+", text)
    cleaned = [item.strip().rstrip("\\").strip() for item in raw_items]
    return list(dict.fromkeys(item for item in cleaned if item))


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
    products = parse_product_list(product_input)
    if not products:
        st.warning("Please enter at least one Pedro SKU or product URL.")
    else:
        all_results = []
        product_images = {}
        progress = st.progress(0)
        status_text = st.empty()
        total_products = len(products)

        for index, item in enumerate(products, start=1):
            status_text.write(f"[{index}/{total_products}] Getting product information: {item}")
            product_session = create_session()
            try:
                product_info = get_product_info(product_session, item)
                sku = product_info["sku"]
                product_images[sku] = product_info.get("image_url", "")
                status_text.write(
                    f"[{index}/{total_products}] Checking {sku} "
                    f"({len(product_info['sizes'])} sizes)..."
                )
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    size_results = list(executor.map(
                        lambda size: check_one_size(product_info, size),
                        product_info["sizes"],
                    ))
                all_results.extend(size_results)
            except Exception as exc:
                product_images[item] = ""
                all_results.append({
                    "Product ID": "",
                    "SKU": item,
                    "Size": "",
                    "ATS": None,
                    "Status": "PRODUCT_ERROR",
                    "Error": str(exc),
                })
            finally:
                product_session.close()
            progress.progress(index / total_products)

        result_df = pd.DataFrame(all_results).reindex(columns=[
            "Product ID", "SKU", "Size", "ATS", "Status", "Error"
        ])
        st.session_state["pedro_stock_result"] = result_df
        st.session_state["pedro_stock_images"] = product_images
        status_text.success("Pedro stock check completed.")


if "pedro_stock_result" in st.session_state:
    result_df = st.session_state["pedro_stock_result"].copy()
    product_images = st.session_state.get("pedro_stock_images", {})
    st.divider()
    st.subheader("Product Inventory")

    product_rows = []
    for sku, group in result_df.groupby("SKU", sort=False, dropna=False):
        valid_sizes = group[group["Size"].astype(str) != ""].copy()
        valid_sizes["ATS_numeric"] = pd.to_numeric(valid_sizes["ATS"], errors="coerce")
        available_count = int((valid_sizes["ATS_numeric"] > 0).sum())
        sold_count = int((valid_sizes["ATS_numeric"] == 0).sum())
        has_error = group["Status"].isin(["ERROR", "PRODUCT_ERROR"]).any()
        product_rows.append({
            "SKU": sku,
            "Total ATS": int(valid_sizes["ATS_numeric"].fillna(0).sum()),
            "Available sizes": available_count,
            "Sold sizes": sold_count,
            "Size count": len(valid_sizes),
            "Has error": bool(has_error),
            "Rows": group,
        })

    controls = st.columns([2, 1, 1])
    search_text = controls[0].text_input("Search SKU", placeholder="Type a SKU to find a product...")
    status_filter = controls[1].selectbox("Stock status", [
        "All products", "In stock", "Partially in stock", "Sold out", "Has errors"
    ])
    sort_option = controls[2].selectbox("Sort by", [
        "Input order", "Highest ATS", "Lowest ATS", "Most sold sizes"
    ])

    visible_products = product_rows.copy()
    if search_text.strip():
        visible_products = [p for p in visible_products if search_text.strip().lower() in str(p["SKU"]).lower()]
    if status_filter == "In stock":
        visible_products = [p for p in visible_products if p["Size count"] > 0 and p["Available sizes"] == p["Size count"] and not p["Has error"]]
    elif status_filter == "Partially in stock":
        visible_products = [p for p in visible_products if p["Available sizes"] > 0 and p["Sold sizes"] > 0]
    elif status_filter == "Sold out":
        visible_products = [p for p in visible_products if p["Size count"] > 0 and p["Available sizes"] == 0 and not p["Has error"]]
    elif status_filter == "Has errors":
        visible_products = [p for p in visible_products if p["Has error"]]
    if sort_option == "Highest ATS":
        visible_products.sort(key=lambda p: p["Total ATS"], reverse=True)
    elif sort_option == "Lowest ATS":
        visible_products.sort(key=lambda p: p["Total ATS"])
    elif sort_option == "Most sold sizes":
        visible_products.sort(key=lambda p: p["Sold sizes"], reverse=True)

    st.caption(f"Showing {len(visible_products)} of {len(product_rows)} products")
    if not visible_products:
        st.info("No products match the selected search and filters.")

    for item in visible_products:
        group = item["Rows"].copy()
        size_rows = group[group["Size"].astype(str) != ""].copy()
        size_rows["ATS_numeric"] = pd.to_numeric(size_rows["ATS"], errors="coerce")
        sku = str(item["SKU"])
        if item["Has error"]:
            availability = "Check error"
        elif item["Available sizes"] == 0:
            availability = "Sold out"
        elif item["Sold sizes"] == 0:
            availability = "In stock"
        else:
            availability = "Partially in stock"

        with st.container(border=True):
            image_col, info_col = st.columns([1, 4], gap="large")
            with image_col:
                image_url = product_images.get(sku, "")
                if image_url:
                    st.image(image_url, use_container_width=True)
                else:
                    st.caption("Image unavailable")
            with info_col:
                summary_cols = st.columns([2, 1])
                summary_cols[0].markdown(f"**{sku}**")
                summary_cols[0].caption("Availability")
                summary_cols[0].write(availability)
                summary_cols[1].caption("Total ATS")
                summary_cols[1].markdown(f"### {item['Total ATS']}")
                st.caption(f"{item['Available sizes']} of {item['Size count']} sizes in stock")
                if not size_rows.empty:
                    size_rows = size_rows.sort_values("Size", key=lambda col: col.astype(str))
                    size_cols = st.columns(min(len(size_rows), 8))
                    for size_index, (_, size_row) in enumerate(size_rows.iterrows()):
                        col = size_cols[size_index % len(size_cols)]
                        ats = size_row["ATS_numeric"]
                        if pd.notna(ats) and ats > 0:
                            col.success(f"**{size_row['Size']}**\n\n{int(ats)} ATS")
                        elif pd.notna(ats) and ats == 0:
                            col.error(f"**{size_row['Size']}**\n\nSold")
                        else:
                            col.warning(f"**{size_row['Size']}**\n\nCheck")
            with st.expander("View Product IDs"):
                st.dataframe(group[["Product ID", "Size"]], use_container_width=True, hide_index=True)

    error_df = result_df[result_df["Status"].isin(["ERROR", "PRODUCT_ERROR"])]
    if not error_df.empty:
        with st.expander(f"View errors ({len(error_df)})"):
            st.dataframe(error_df, use_container_width=True, hide_index=True)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        result_df.to_excel(writer, sheet_name="ATS Details", index=False)
    filename = f"Pedro_Stock_{datetime.now().strftime('%d%m%y_%H%M')}.xlsx"
    st.download_button(
        "Download Excel", data=output.getvalue(), file_name=filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
