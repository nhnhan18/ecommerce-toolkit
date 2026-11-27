import streamlit as st
from modules.ui import apply_global_styles

st.set_page_config(
    page_title="E-commerce Toolkit",
    page_icon="🛍️",
    layout="wide"
)

apply_global_styles()

st.title("🛍️ E-commerce Toolkit")

st.markdown("""
Welcome to E-commerce Toolkit.

Select a tool from the sidebar to get started.
""")
