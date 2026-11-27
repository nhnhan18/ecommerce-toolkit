import streamlit as st


def apply_global_styles():
    """Apply the shared PastelVista theme to every app page."""
    st.markdown(
        """
        <style>
        :root {
            --pv-ink: #30313B;
            --pv-muted: #737586;
            --pv-lavender: #E5DFFF;
            --pv-mint: #BDEFE3;
            --pv-peach: #FFD9D4;
            --pv-butter: #FFF0C9;
            --pv-line: #E8E6EF;
            --pv-paper: #FFFDF9;
        }
        .stApp { background: var(--pv-paper); color: var(--pv-ink); }
        [data-testid="stHeader"] { background: rgba(255,253,249,.88); }
        [data-testid="stSidebar"] { background: #F5F1FF; border-right: 1px solid var(--pv-line); }
        h1, h2, h3 { color: var(--pv-ink); letter-spacing: -0.025em; }
        h1 { font-weight: 750; }
        [data-testid="stCaptionContainer"] { color: var(--pv-muted); }
        [data-testid="stVerticalBlockBorderWrapper"] {
            border-color: var(--pv-line) !important;
            border-radius: 18px !important;
            background: rgba(255,255,255,.82);
        }
        div[data-testid="stTextInput"] input,
        div[data-testid="stTextArea"] textarea,
        div[data-testid="stNumberInput"] input,
        div[data-testid="stDateInput"] input,
        div[data-testid="stTimeInput"] input {
            border-radius: 12px !important;
            border-color: #DDD8EF !important;
            background: #FFFFFF !important;
        }
        div[data-testid="stSelectbox"] [data-baseweb="select"] > div,
        div[data-testid="stMultiSelect"] [data-baseweb="select"] > div {
            border-radius: 12px !important;
            border-color: #DDD8EF !important;
        }
        .stButton > button, .stDownloadButton > button {
            border-radius: 12px !important;
            border: 1px solid #D6CFF5 !important;
            background: var(--pv-lavender) !important;
            color: #51447E !important;
            font-weight: 650 !important;
            transition: transform .12s ease, box-shadow .12s ease;
        }
        .stButton > button:hover, .stDownloadButton > button:hover {
            border-color: #BDB0F0 !important;
            box-shadow: 0 4px 14px rgba(105,83,165,.12);
            transform: translateY(-1px);
        }
        .stButton > button[kind="primary"] {
            background: var(--pv-mint) !important;
            border-color: #A6E0D2 !important;
            color: #245F55 !important;
        }
        [data-testid="stMetric"] {
            background: #F3F0FF;
            border: 1px solid #E6E0FA;
            border-radius: 16px;
            padding: 14px 16px;
        }
        [data-testid="stMetricLabel"] { color: #6C638A; }
        [data-testid="stMetricValue"] { color: var(--pv-ink); }
        [data-testid="stDataFrame"] { border: 1px solid var(--pv-line); border-radius: 12px; overflow: hidden; }
        [data-testid="stAlert"] { border-radius: 14px; }
        [data-testid="stExpander"] details { border-color: var(--pv-line); border-radius: 14px; }
        hr { border-color: var(--pv-line); }
        </style>
        """,
        unsafe_allow_html=True,
    )
