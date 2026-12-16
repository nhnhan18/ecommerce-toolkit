import io
from pathlib import Path

import streamlit as st

from modules.ui import apply_dashboard_style, apply_global_styles
from modules.best_seller import (
    read_meos, read_inventory, load_category_mapping,
    build_sales_pivot, build_inventory_mapping, dataframe_to_excel, read_colour_convert,
    read_onsite_schedule, build_output3_data, generate_best_seller_workbook,
)

st.set_page_config(page_title="Best Seller - CKVN", page_icon="🏆", layout="wide")
@st.cache_data(show_spinner=False)
def cached_read_meos(raw_bytes):
    return read_meos(io.BytesIO(raw_bytes))

@st.cache_data(show_spinner=False)
def cached_read_inventory(raw_bytes, filename):
    uploaded = type("Uploaded", (), {"name": filename, "getvalue": lambda self: raw_bytes})()
    return read_inventory(uploaded)

@st.cache_data(show_spinner=False)
def cached_read_colour(raw_bytes):
    return read_colour_convert(io.BytesIO(raw_bytes))

@st.cache_data(show_spinner=False)
def cached_excel_export(df, sheet_name):
    return dataframe_to_excel(df, sheet_name)

@st.cache_data(show_spinner=False)
def cached_template_info(raw_bytes):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    return [{"Sheet": ws.title, "Rows": max(ws.max_row - 2, 0), "Columns": ws.max_column} for ws in wb.worksheets]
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
    inventory_file = st.file_uploader("Input 2 – Inventory File (optional)", type=["csv", "xlsx", "xls"], key="bs_inventory")

meos_preview = None
inventory_preview = None

if meos_file:
    try:
        meos_preview, selected_sheet = cached_read_meos(meos_file.getvalue())
        with st.expander(f"MEOS preview · sheet: {selected_sheet}", expanded=False):
            st.caption(f"{len(meos_preview):,} rows · {len(meos_preview.columns)} columns")
            st.dataframe(meos_preview.head(100), use_container_width=True)
            st.download_button(
                "Export MEOS Data to Excel", cached_excel_export(meos_preview, "MEOS Data"),
                file_name="MEOS_Data.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="bs_export_meos"
            )
    except Exception as exc:
        st.error(f"Không đọc được MEOS Data: {exc}")

if inventory_file:
    try:
        inventory_preview = cached_read_inventory(inventory_file.getvalue(), inventory_file.name)
        with st.expander("Inventory preview", expanded=False):
            st.caption(f"{len(inventory_preview):,} rows · {len(inventory_preview.columns)} columns")
            st.dataframe(inventory_preview.head(100), use_container_width=True)
            st.download_button(
                "Export Inventory to Excel", cached_excel_export(inventory_preview, "Inventory"),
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

run = st.button("Generate Best Seller", type="primary", use_container_width=True)
if run:
    if meos_preview is None:
        st.error("Please upload MEOS Data.")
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

            st.session_state["best_seller_sales"] = sales
            if inventory_preview is not None:
                st.session_state["best_seller_inventory"] = build_inventory_mapping(sales, inventory_preview)
            else:
                st.session_state.pop("best_seller_inventory", None)
            st.session_state["best_seller_mapping_source"] = mapping_source
            st.success(f"Processing completed · Category reference: {mapping_source}")
        except Exception as exc:
            st.error(f"Processing failed: {exc}")

if "best_seller_sales" in st.session_state:
    sales = st.session_state["best_seller_sales"]
    inventory = st.session_state.get("best_seller_inventory")
    st.divider()
    st.subheader("Output 1 – Sales Pivot")
    categories = sorted(sales["Cate"].dropna().astype(str).unique().tolist())

    # Đặt sắp xếp và lọc Category trên cùng một hàng.
    sort_col, filter_col = st.columns([1, 1.35], vertical_alignment="top")
    with sort_col:
        st.markdown("**Sort Category**")
        try:
            from streamlit_sortables import sort_items
            ordered_categories = sort_items(
                categories,
                direction="vertical",
                key="bs_category_order",
            )
            st.caption("Kéo thả các mục để thay đổi thứ tự Category.")
        except Exception:
            ordered_categories = categories
            st.caption("Không tải được chức năng kéo thả; dùng thứ tự mặc định.")

    with filter_col:
        st.markdown("**Filter Category (empty = All)**")
        selected_categories = st.multiselect(
            " ",
            options=ordered_categories,
            default=[],
            key="bs_cate_filter",
            label_visibility="collapsed",
            placeholder="Chọn Category cần hiển thị",
        )

    visible_sales = sales.copy() if not selected_categories else sales[sales["Cate"].isin(selected_categories)].copy()
    category_order = {category: index for index, category in enumerate(ordered_categories)}
    visible_sales["_category_order"] = visible_sales["Cate"].map(category_order)
    visible_sales = visible_sales.sort_values(
        ["_category_order", "Total Qty"], ascending=[True, False]
    ).drop(columns="_category_order")
    st.metric("Styles", f"{visible_sales['Style Code'].nunique():,}")
    st.dataframe(visible_sales, use_container_width=True, hide_index=True)
    st.download_button(
        "Download Output 1 – Sales Pivot", cached_excel_export(visible_sales, "Sales Pivot"),
        file_name="Best_Seller_Output_1.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bs_download_output1"
    )

    if inventory is not None:
        st.subheader("Output 2 – Inventory Mapping")
        visible_inventory = inventory.copy() if not selected_categories else inventory[inventory["Cate"].isin(selected_categories)].copy()
        st.caption("Stock = tổng ATS của tất cả size thuộc cùng SKU_VG (một dòng cho mỗi màu).")
        st.dataframe(visible_inventory, use_container_width=True, hide_index=True)
        st.download_button(
            "Download Output 2 – Inventory Mapping",
            cached_excel_export(visible_inventory, "Inventory Mapping"),
            file_name="Best_Seller_Output_2.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="bs_download_output2"
        )
    
    else:
        st.info("Chưa có Inventory File. Output 1 vẫn hoạt động; Output 2 và Output 3 cần Inventory.")
st.divider()
with st.expander("Output 3 – Best Seller CK report", expanded=False):
    st.caption("Tạo workbook theo template Bag / Shoes / Slg / Overall. Sales được quy đổi từ VND sang SGD.")
    create_template = st.checkbox("Tạo file Best Seller CK", value=False, key="bs_create_template")
    if create_template:
        onsite_file = st.file_uploader("Onsite Schedule CK", type=["xlsx", "xls"], key="bs_onsite")
        config_dir = Path(__file__).resolve().parents[1] / "config"
        colour_path = config_dir / "Colour converter.xlsx"
        template_path = config_dir / "BEST SELLER CK.xlsx"
        colour_upload = st.file_uploader("Upload new Colour Convert (optional replacement)", type=["xlsx", "xls"], key="bs_colour")
        colour_source = colour_upload if colour_upload is not None else (io.BytesIO(colour_path.read_bytes()) if colour_path.exists() else None)
        if colour_source is None: st.warning("Missing config/Colour converter.xlsx")
        else: st.caption("Colour Convert: " + ("uploaded replacement" if colour_upload else "config/Colour converter.xlsx"))
        template_bytes = template_path.read_bytes() if template_path.exists() else None
        template_file = io.BytesIO(template_bytes) if template_bytes is not None else st.file_uploader("Upload Best Seller CK template (fallback)", type=["xlsx", "xls"], key="bs_template")
        if template_bytes is not None:
            st.success("Template CK đã tải từ config/BEST SELLER CK.xlsx.")
            try:
                with st.expander("Preview – Template CK structure", expanded=False):
                    st.dataframe(cached_template_info(template_bytes), use_container_width=True, hide_index=True)
            except Exception as exc:
                st.error(f"Không đọc được cấu trúc Template CK: {exc}")
        else:
            st.warning("Missing config/BEST SELLER CK.xlsx")
        setting1, setting2 = st.columns(2)
        with setting1: fx_rate = st.number_input("VND per SGD", min_value=1, value=19600, step=100, key="bs_fx")
        with setting2: output_top_n = st.number_input("Top rows per sheet (0 = all)", min_value=0, value=10, step=1, key="bs_output_topn")
        base_url = st.text_input("Standard image base URL", value="https://www.charleskeith.vn/dw/image/v2/BCWJ_PRD/on/demandware.static/-/Sites-vn-products/default/images/hi-res/20", key="bs_image_base_url")
        colour_df = None
        if colour_source is not None:
            try:
                colour_df, colour_sheet = cached_read_colour(colour_source.getvalue())
                st.success(f"Colour Convert loaded: {len(colour_df):,} records · sheet {colour_sheet}.")
                with st.expander("Preview – Colour Convert data", expanded=True):
                    st.caption("Dữ liệu mặc định đang được đọc từ config/Colour converter.xlsx.")
                    st.dataframe(colour_df, use_container_width=True, hide_index=True, height=320)
            except Exception as exc: st.error(f"Colour Convert không hợp lệ: {exc}")
        generate3 = st.button("Generate Output 3 – Best Seller CK", type="primary", use_container_width=True, key="bs_generate3")
        if generate3:
            if st.session_state.get("best_seller_inventory") is None or "best_seller_sales" not in st.session_state:
                st.error("Output 3 cần MEOS Data và Inventory File. Vui lòng upload Inventory File rồi Generate Best Seller trước.")
            elif not all([onsite_file, colour_df is not None, template_file]):
                st.error("Vui lòng cung cấp Onsite Schedule CK, Colour Convert và template.")
            else:
                try:
                    onsite_df, onsite_sheet = read_onsite_schedule(onsite_file)
                    result3 = build_output3_data(st.session_state["best_seller_sales"], st.session_state["best_seller_inventory"].rename(columns={"Stock": "ATS"}), colour_df, onsite_df, fx_rate=fx_rate)
                    workbook_bytes = generate_best_seller_workbook(template_file, result3, top_n=int(output_top_n), fx_rate=fx_rate, base_url=base_url)
                    st.session_state["best_seller_output3"] = workbook_bytes
                    st.success(f"Output 3 generated · {len(result3):,} Article + Color rows · Onsite sheet: {onsite_sheet}.")
                except Exception as exc: st.error(f"Không thể tạo Output 3: {exc}")
        if "best_seller_output3" in st.session_state:
            st.download_button("Download Best Seller CK workbook", data=st.session_state["best_seller_output3"], file_name="Best_Seller_CK.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True, key="bs_download_output3")
