import streamlit as st


def apply_dashboard_style():
    """Shared visual styling only. Keeps the existing page layout."""
    st.markdown(
        """
        <style>
        :root {
            --canvas: #F4F5F9;
            --surface: #FFFFFF;
            --ink: #252938;
            --muted: #777D8E;
            --line: #E8EAF1;
            --lavender: #E9E5FF;
            --lavender-strong: #7868D8;
        }

        .stApp {
            background: var(--canvas);
            color: var(--ink);
        }

        [data-testid="stHeader"] {
            background: rgba(244, 245, 249, 0.92);
        }

        [data-testid="stSidebar"] {
            background: var(--surface);
            border-right: 1px solid var(--line);
        }

        h1, h2, h3 {
            color: var(--ink);
            letter-spacing: -0.025em;
        }

        h1 {
            font-weight: 750 !important;
        }

        h2, h3 {
            font-weight: 700 !important;
        }

        p, [data-testid="stCaptionContainer"] {
            color: var(--muted);
        }

        [data-testid="stMetric"] {
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: 14px;
            padding: 1rem;
            box-shadow: 0 3px 14px rgba(40, 44, 70, 0.035);
        }

        [data-testid="stMetricLabel"] {
            color: var(--muted);
        }

        [data-testid="stMetricValue"] {
            color: var(--ink);
            font-weight: 750;
        }

        [data-testid="stVerticalBlockBorderWrapper"] {
            border-color: var(--line) !important;
            border-radius: 16px !important;
            background: var(--surface);
        }

        div[data-testid="stDataFrame"] {
            border: 1px solid var(--line);
            border-radius: 12px;
            overflow: hidden;
        }

        div[data-testid="stTextInput"] input,
        div[data-testid="stTextArea"] textarea,
        div[data-testid="stSelectbox"] [data-baseweb="select"],
        div[data-testid="stDateInput"] input,
        div[data-testid="stTimeInput"] input {
            border-radius: 10px;
        }

        div.stButton > button,
        div.stDownloadButton > button {
            border-radius: 10px;
            font-weight: 650;
            min-height: 2.5rem;
        }

        div.stButton > button[kind="primary"] {
            background: var(--lavender-strong);
            border-color: var(--lavender-strong);
            color: #FFFFFF !important;
        }
        
        div.stButton > button[kind="primary"] p {
            color: #FFFFFF !important;
        }
        
        div.stButton > button[kind="primary"]:hover {
            background: #6858CA;
            border-color: #6858CA;
            color: #FFFFFF !important;
        }
        
        div.stButton > button[kind="primary"]:hover p {
            color: #FFFFFF !important;
        }

        div.stDownloadButton > button {
            background: #FFFFFF !important;
            border: 1px solid #2E9D57 !important;
            color: #23864C !important;
            height: 40px !important;
            min-height: 40px !important;
            padding: 0 14px !important;
            box-sizing: border-box;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
        }

        div.stDownloadButton > button::before {
            content: "";
            display: inline-block;
            width: 22px;
            height: 22px;
            flex: 0 0 22px;
            background-image: url("https://img.icons8.com/?size=100&id=13654&format=png&color=000000");
            background-repeat: no-repeat;
            background-position: center;
            background-size: contain;
        }

        div.stDownloadButton > button p {
            color: #23864C !important;
        }

        div.stDownloadButton > button:hover {
            background: #F0F8F2 !important;
            border-color: #258B4D !important;
            color: #1F7A43 !important;
        }

        div.stDownloadButton > button:hover p {
            color: #1F7A43 !important;
        }



        [data-testid="stExpander"] {
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: 12px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def apply_global_styles():
    """Backward-compatible alias for pages using the previous function name."""
    apply_dashboard_style()
