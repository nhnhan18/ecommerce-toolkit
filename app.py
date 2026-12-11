
import streamlit as st
from modules.ui import apply_global_styles


# Cấu hình trang
st.set_page_config(
    page_title="E-commerce Toolkit",
    page_icon="🛍️",
    layout="wide"
)

# Áp dụng giao diện chung
apply_global_styles()


# Khai báo các trang
verify_price = st.Page(
    "pages/01_Verify_Price.py",
    title="Verify Price",
    default=True
)

ckvn_stock_checker = st.Page(
    "pages/CKVN_Stock_Checker.py",
    title="CKVN Stock Checker"
)


# Điều hướng sidebar
navigation = st.navigation(
    {
        "E-commerce Tools": [
            verify_price,
            ckvn_stock_checker
        ]
    },
    position="sidebar"
)

# Chạy ứng dụng
navigation.run()
