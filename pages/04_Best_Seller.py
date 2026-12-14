import streamlit as st

from modules.ui import apply_dashboard_style, apply_global_styles
from modules.best_seller import (
    read_meos, read_inventory, load_category_mapping,
    build_sales_pivot, build_inventory_mapping, dataframe_to_excel, read_colour_convert,\n    read_onsite_schedule, build_output3_data, generate_best_seller_workbook,
)

st.set_page_config(page_title="Best Seller - CKVN", page_icon="🏆", layout="wide")
apply_dashboard_style()
apply_global_styles()

st.title("Best Seller")
st.caption("Tạo bảng xếp hạng doanh số và tồn kho theo màu từ MEOS Data + Inventory File.")

with st.expander("Reference setup", expanded=False):
    st.caption("Category Mapping là file cố định tại config/CATECODE CK.xlsx.")
    category_override = st.file_uploader(
        "Upload Category Mapping (chỉ dùng khi cần thay file cố định)",
        type=["xlsx", "xls"], key="bs_category_override"
    )

left, right = st.columns(2)
with left:
    meos_file = st.file_uploader("Input 1 – MEOS Data", type=["xlsx", "xls"], key="bs_meos")
with right:
    inventory_file = st.file_uploader("Input 2 – Inventory File", type=["csv", "xlsx", "xls"], key="bs_inventory")

meos_preview = None
inventory_preview = None

if meos_file:
    try:
        meos_preview, selected_sheet = read_meos(meos_file)
        with st.expander(f"MEOS preview · sheet: {selected_sheet}", expanded=False):
            st.caption(f"{len(meos_preview):,} rows · {len(meos_preview.columns)} columns")
            st.dataframe(meos_preview.head(100), use_container_width=True)
            st.download_button(
                "Export MEOS Data to Excel", dataframe_to_excel(meos_preview, "MEOS Data"),
                file_name="MEOS_Data.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="bs_export_meos"
            )
    except Exception as exc:
        st.error(f"Không đọc được MEOS Data: {exc}")

if inventory_file:
    try:
        inventory_preview = read_inventory(inventory_file)
        with st.expander("Inventory preview", expanded=False):
            st.caption(f"{len(inventory_preview):,} rows · {len(inventory_preview.columns)} columns")
            st.dataframe(inventory_preview.head(100), use_container_width=True)
            st.download_button(
                "Export Inventory to Excel", dataframe_to_excel(inventory_preview, "Inventory"),
                file_name="Inventory_File.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="bs_export_inventory"
            )
    except Exception as exc:
        st.error(f"Không đọc được Inventory File: {exc}")

st.divider()
st.subheader("Output settings")
c1, c2, c3 = st.columns([1.2, 1, 1])
with c1:
    include_revenue = st.toggle("Include Revenue", value=True)
with c2:
    exclude_cancelled = st.checkbox("Exclude cancelled orders", value=False)
with c3:
    exclude_returns = st.checkbox("Exclude returned products", value=False)

d1, d2 = st.columns(2)
with d1:
    top_n = st.number_input("Number of styles per category (0 = all)", min_value=0, value=0, step=5)
with d2:
    sort_by = st.selectbox("Sort by", ["Total Qty", "Total Revenue"])

run = st.button("Generate Output 1 + Output 2", type="primary", use_container_width=True)
if run:
    if meos_preview is None or inventory_preview is None:
        st.error("Please upload both MEOS Data and Inventory File.")
    else:
        try:
            mapping, mapping_source = load_category_mapping(category_override)
            sales = build_sales_pivot(
                meos_preview, mapping, include_revenue,
                exclude_cancelled=exclude_cancelled, exclude_returns=exclude_returns
            )
            if top_n > 0:
                sales = sales.sort_values(
                    ["Cate", sort_by] if sort_by in sales.columns else ["Cate", "Total Qty"],
                    ascending=[True, False]
                ).groupby("Cate", group_keys=False).head(int(top_n)).reset_index(drop=True)
            elif sort_by in sales.columns:
                sales = sales.sort_values(["Cate", sort_by], ascending=[True, False]).reset_index(drop=True)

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
        "Download Output 1 – Sales Pivot", dataframe_to_excel(visible_sales, "Sales Pivot"),
        file_name="Best_Seller_Output_1.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bs_download_output1"
    )

    st.subheader("Output 2 – Inventory Mapping")
    visible_inventory = inventory[inventory["Cate"].isin(selected_categories)].copy()
    st.caption("Stock = tổng ATS của tất cả size thuộc cùng SKU_VG (một dòng cho mỗi màu).")
    st.dataframe(visible_inventory, use_container_width=True, hide_index=True)
    st.download_button(
        "Download Output 2 – Inventory Mapping",
        dataframe_to_excel(visible_inventory, "Inventory Mapping"),
        file_name="Best_Seller_Output_2.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bs_download_output2"
    )

st.divider()
with st.expander("Output 3 – Best Seller CK report", expanded=False):
    st.caption("Tạo workbook theo template Bag / Shoes / Slg / Overall. Sales được quy đổi từ VND sang SGD.")
    onsite_file = st.file_uploader("Onsite Schedule CK", type=["xlsx", "xls"], key="bs_onsite")
    colour_file = st.file_uploader("Colour Convert (upload phiên bản mới nhất mỗi lần chạy)", type=["xlsx", "xls"], key="bs_colour")
    template_file = st.file_uploader("Best Seller CK template", type=["xlsx", "xls"], key="bs_template")

    setting1, setting2 = st.columns(2)
    with setting1:
        fx_rate = st.number_input("VND per SGD", min_value=1, value=19600, step=100, key="bs_fx")
    with setting2:
        output_top_n = st.number_input("Top rows per sheet (0 = all)", min_value=0, value=5, step=1, key="bs_output_topn")

    base_url = st.text_input(
        "Standard image base URL",
        value="https://www.charleskeith.vn/dw/image/v2/BCWJ_PRD/on/demandware.static/-/Sites-vn-products/default/images/hi-res/20",
        key="bs_image_base_url"
    )
    if colour_file:
        try:
            colour_df, colour_sheet = read_colour_convert(colour_file)
            st.success(f"Colour Convert loaded: {len(colour_df):,} colour records · sheet '{colour_sheet}'.")
            with st.expander("Preview Colour Convert", expanded=False):
                st.dataframe(colour_df, use_container_width=True, hide_index=True)
        except Exception as exc:
            colour_df = None
            st.error(f"Colour Convert không hợp lệ: {exc}")
    else:
        colour_df = None

    generate3 = st.button("Generate Output 3 – Best Seller CK", type="primary", use_container_width=True, key="bs_generate3")
    if generate3:
        required_state = all(k in st.session_state for k in ["best_seller_sales", "best_seller_inventory"])
        if not required_state:
            st.error("Vui lòng Generate Output 1 + Output 2 trước.")
        elif not all([onsite_file, colour_df is not None, template_file]):
            st.error("Vui lòng upload đủ Onsite Schedule CK, Colour Convert và Best Seller CK template.")
        else:
            try:
                onsite_df, onsite_sheet = read_onsite_schedule(onsite_file)
                result3 = build_output3_data(
                    st.session_state["best_seller_sales"],
                    # Inventory output 2 has one row per SKU_VG, stock already aggregated.
                    st.session_state["best_seller_inventory"].rename(columns={"Stock": "ATS"}),
                    colour_df, onsite_df, fx_rate=fx_rate
                )
                workbook_bytes = generate_best_seller_workbook(
                    template_file, result3, top_n=int(output_top_n),
                    fx_rate=fx_rate, base_url=base_url
                )
                st.session_state["best_seller_output3"] = workbook_bytes
                st.session_state["best_seller_output3_rows"] = len(result3)
                st.success(f"Output 3 generated · {len(result3):,} Article + Color rows · Onsite sheet: {onsite_sheet}.")
            except Exception as exc:
                st.error(f"Không thể tạo Output 3: {exc}")

    if "best_seller_output3" in st.session_state:
        st.download_button(
            "Download Best Seller CK workbook",
            data=st.session_state["best_seller_output3"],
            file_name="Best_Seller_CK.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key="bs_download_output3"
        )
