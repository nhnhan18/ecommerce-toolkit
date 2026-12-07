import streamlit as st
from modules.ui import apply_global_styles

st.set_page_config(
    page_title="E-commerce Toolkit",
    page_icon="🛍️",
    layout="wide"
)

apply_global_styles()

verify_price = st.Page(
    "pages/01_Verify_Price.py",
    title="Verify Price",
    default=True
)

best_seller = st.Page(
    "pages/04_Best_Seller.py",
    title="Best Seller",
    icon="🏆"
)

st.navigation(
    [verify_price, best_seller],
    position="sidebar"
).run()
