import streamlit as st
import pandas as pd

from modules.ui import apply_dashboard_style, apply_global_styles
from modules.best_seller import (
    read_meos, read_inventory, load_category_mapping,
    build_sales_pivot, build_inventory_mapping, dataframe_to_excel,
)

st.set_page_config(page_title="Best Seller - CKVN", page_icon="🏆", layout="wide")
apply_dashboard_style()
apply_global_styles()

st.title("Best Seller")
st.caption("Generate CKVN sales ranking and colour-level inventory mapping from MEOS data.")

with st.expander("Reference setup", expanded=False):
    st.caption("Category Mapping is a fixed reference. The app first looks for config/CATECODE CK.xlsx.")
    category_override = st.file_uploader(
        "Upload Category Mapping (only if the fixed reference is not installed)",
        type=["xlsx", "xls"],
        key="bs_category_override",
    )

left, right = st.columns(2)
with left:
    meos_file = st.file_uploader("Input 1 – MEOS Data", type=["xlsx", "xls"], key="bs_meos")
with right:
    inventory_file = st.file_uploader("Input 3 – Inventory File", type=["csv", "xlsx", "xls"], key="bs_inventory")

if meos_file:
    try:
        meos_preview, selected_sheet = read_meos(meos_file)
        with st.expander(f"MEOS preview · sheet: {selected_sheet}", expanded=False):
            st.caption(f"{len(meos_preview):,} rows · {len(meos_preview.columns)} columns")
            st.dataframe(meos_preview.head(100), use_container_width=True)
            st.download_button(
                "Export MEOS sheet to Excel",
                dataframe_to_excel(meos_preview, "MEOS Data"),
                file_name="MEOS_Data.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="bs_export_meos",
            )
    except Exception as exc:
        st.error(f"Unable to read MEOS file: {exc}")
        meos_preview = None
else:
    meos_preview = None

if inventory_file:
    try:
        inventory_preview = read_inventory(inventory_file)
        with st.expander("Inventory preview", expanded=False):
            st.caption(f"{len(inventory_preview):,} rows · {len(inventory_preview.columns)} columns")
            st.dataframe(inventory_preview.head(100), use_container_width=True)
            st.download_button(
                "Export Inventory to Excel",
                dataframe_to_excel(inventory_preview, "Inventory"),
                file_name="Inventory_File.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="bs_export_inventory",
            )
    except Exception as exc:
        st.error(f"Unable to read Inventory file: {exc}")
        inventory_preview = None
else:
    inventory_preview = None

st.divider()
st.subheader("Output settings")
c1, c2, c3 = st.columns([1.3, 1, 1])
with c1:
    include_revenue = st.toggle("Include Revenue", value=True)
with c2:
    top_n = st.number_input("Number of styles per category (0 = all)", min_value=0, value=0, step=5)
with c3:
    sort_by = st.selectbox("Sort by", ["Total Qty", "Total Revenue"])

run = st.button("Generate Output 1 + Output 2", type="primary", use_container_width=True)

if run:
    if meos_preview is None or inventory_preview is None:
        st.error("Please upload both MEOS Data and Inventory File.")
    else:
        try:
            mapping, mapping_source = load_category_mapping(category_override)
            sales = build_sales_pivot(meos_preview, mapping, include_revenue)
            if top_n > 0:
                sales = sales.groupby("Cate", group_keys=False).head(int(top_n)).reset_index(drop=True)
            if sort_by == "Total Revenue" and "Total Revenue" in sales.columns:
                sales = sales.sort_values(["Cate", "Total Revenue"], ascending=[True, False]).reset_index(drop=True)
            inventory = build_inventory_mapping(sales, inventory_preview)

            st.session_state["best_seller_sales"] = sales
            st.session_state["best_seller_inventory"] = inventory
            st.session_state["best_seller_mapping_source"] = mapping_source
            st.success(f"Processing completed · Category reference: {mapping_source}")
        except Exception as exc:
            st.error(f"Processing failed: {exc}")

if "best_seller_sales" in st.session_state:
    sales = st.session_state["best_seller_sales"]
    inventory = st.session_state["best_seller_inventory"]
    st.divider()
    st.subheader("Output 1 – Sales Pivot")
    categories = sorted(sales["Cate"].dropna().astype(str).unique().tolist())
    selected_categories = st.multiselect("Filter Category", categories, default=categories, key="bs_cate_filter")
    visible_sales = sales[sales["Cate"].isin(selected_categories)].copy()
    st.metric("Styles", f"{visible_sales['Style Code'].nunique():,}")
    st.dataframe(visible_sales, use_container_width=True, hide_index=True)
    st.download_button(
        "Download Output 1 – Sales Pivot",
        dataframe_to_excel(visible_sales, "Sales Pivot"),
        file_name="Best_Seller_Output_1.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bs_download_output1",
    )

    st.subheader("Output 2 – Inventory Mapping")
    visible_inventory = inventory[inventory["Cate"].isin(selected_categories)].copy()
    st.caption("Stock = sum of ATS across all size-level SKUs belonging to the same SKU_VG colour.")
    st.dataframe(visible_inventory, use_container_width=True, hide_index=True)
    st.download_button(
        "Download Output 2 – Inventory Mapping",
        dataframe_to_excel(visible_inventory, "Inventory Mapping"),
        file_name="Best_Seller_Output_2.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bs_download_output2",
    )

st.divider()
with st.expander("Output 3 – Best Seller CK report (optional)", expanded=False):
    st.info(
        "The report builder is the next integration stage. It will use the CK W40 template, "
        "latest Year + Week record from Onsite Schedule, the uploaded Colour Convert workbook, "
        "and the existing image URL / Special Case priority rules."
    )
    onsite_file = st.file_uploader("Onsite Schedule CK", type=["xlsx", "xls"], key="bs_onsite")
    colour_file = st.file_uploader("Colour Convert", type=["xlsx", "xls"], key="bs_colour")
    template_file = st.file_uploader("Best Seller CK template", type=["xlsx", "xls"], key="bs_template")
    st.caption("These reference files are collected here for the report-generation phase; no Output 3 file is produced yet.")
