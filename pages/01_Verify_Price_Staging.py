import streamlit as st

st.set_page_config(
    page_title="Verify Price - Staging",
    page_icon="💰",
    layout="wide"
)

st.title("💰 Verify Price - Staging")

st.markdown("""
Check product prices between Price File and Staging website.
""")

st.divider()

# STEP 1: Upload Price File
st.subheader("01. Upload Price File")

price_file = st.file_uploader(
    "Upload Price File",
    type=["xlsx", "xls", "txt"]
)

st.divider()

# STEP 2: Input SKU
st.subheader("02. Input SKU List")

sku_input = st.text_area(
    "Paste SKU list",
    placeholder="CK1-60051112_AP.BLK-VN\nCK1-60190390_BEIGE-VN",
    height=150
)

st.caption("Enter one SKU per line.")

st.divider()

# STEP 3: Run Verification
if st.button("🚀 Run Verification", type="primary"):
    if price_file is None:
        st.error("Please upload a Price File.")
    elif not sku_input.strip():
        st.error("Please enter at least one SKU.")
    else:
        st.success("Inputs received successfully!")
