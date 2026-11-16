import streamlit as st
import pandas as pd
import io

st.set_page_config(
    page_title="Verify Price - Staging",
    page_icon="💰",
    layout="wide"
)

st.title("💰 Verify Price - Staging")
st.caption("Compare Price File with Staging website prices.")

st.divider()

# ==========================================
# 01. UPLOAD PRICE FILE
# ==========================================

st.subheader("01. Upload Price File")

price_file = st.file_uploader(
    "Upload Price File",
    type=["xlsx", "xls", "txt"]
)

required_columns = [
    "Article",
    "Price",
    "Price_from_date",
    "Price_to_date",
    "Special_price",
    "Special_from_date",
    "Special_to_date"
]

price_df = None

if price_file is not None:

    try:
        file_name = price_file.name.lower()

        if file_name.endswith((".xlsx", ".xls")):
            price_df = pd.read_excel(price_file)

        elif file_name.endswith(".txt"):
            price_df = pd.read_csv(
                price_file,
                sep=None,
                engine="python"
            )

        # Kiểm tra tên cột
        price_df.columns = price_df.columns.astype(str).str.strip()

        missing_columns = [
            col for col in required_columns
            if col not in price_df.columns
        ]

        if missing_columns:
            st.error(
                f"Missing required columns: {', '.join(missing_columns)}"
            )
            price_df = None

        else:
            price_df["Article"] = (
                price_df["Article"].astype(str).str.strip()
            )

            st.success("Price File uploaded successfully!")

            st.write(f"Total Articles: {len(price_df)}")

            with st.expander("Preview Price File"):
                st.dataframe(price_df.head(10), use_container_width=True)

    except Exception as e:
        st.error(f"Unable to read file: {e}")


st.divider()

# ==========================================
# 02. INPUT SKU LIST
# ==========================================

st.subheader("02. Input SKU List")

sku_input = st.text_area(
    "Paste SKU list",
    placeholder=(
        "CK1-60051112_AP.BLK-VN\n"
        "CK1-60190390_BEIGE-VN\n"
        "CK1-60580357_AP.NAT-VN"
    ),
    height=180
)

st.caption("Enter one SKU per line.")

# ==========================================
# 03. SKU MAPPING
# ==========================================

if st.button("🔍 Map SKUs", type="primary"):

    if price_df is None:
        st.error("Please upload a valid Price File.")

    elif not sku_input.strip():
        st.error("Please enter at least one SKU.")

    else:

        # Chuẩn hóa SKU input
        sku_list = [
            sku.strip()
            for sku in sku_input.replace(",", "\n")
            .replace(";", "\n")
            .splitlines()
            if sku.strip()
        ]

        # Loại bỏ SKU trùng, giữ nguyên thứ tự
        sku_list = list(dict.fromkeys(sku_list))

        # Tạo bảng SKU
        sku_mapping = pd.DataFrame({
            "SKU": sku_list
        })

        # Tách Style Code trước dấu _
        sku_mapping["Style Code"] = (
            sku_mapping["SKU"].str.split("_").str[0]
        )

        # Kiểm tra Article trùng
        duplicates = price_df[
            price_df["Article"].duplicated(keep=False)
        ]

        if not duplicates.empty:

            st.error(
                "Duplicate Article found in Price File. "
                "Please check the source file."
            )

            st.dataframe(duplicates, use_container_width=True)

        else:

            # Mapping Style Code với Article
            sku_mapping = sku_mapping.merge(
                price_df,
                left_on="Style Code",
                right_on="Article",
                how="left",
                validate="many_to_one"
            )

            # Mapping Status
            sku_mapping["Mapping Status"] = (
                sku_mapping["Article"]
                .notna()
                .map({
                    True: "Mapped",
                    False: "Not Found"
                })
            )

            # Dashboard
            total_sku = len(sku_mapping)

            mapped_count = (
                sku_mapping["Mapping Status"] == "Mapped"
            ).sum()

            not_found_count = (
                sku_mapping["Mapping Status"] == "Not Found"
            ).sum()

            col1, col2, col3 = st.columns(3)

            col1.metric("Total SKU", total_sku)
            col2.metric("Successfully Mapped", mapped_count)
            col3.metric("Not Found", not_found_count)

            st.divider()

            st.subheader("SKU Mapping Results")

            st.dataframe(
                sku_mapping,
                use_container_width=True,
                hide_index=True
            )

            # Lưu dữ liệu cho các bước tiếp theo
            st.session_state["price_df"] = price_df
            st.session_state["sku_mapping"] = sku_mapping
            st.session_state["sku_list"] = sku_list

            st.success("SKU Mapping completed successfully!")
