"""Best Seller processing helpers for E-commerce Toolkit.

The module deliberately reads columns by header first and falls back to the
known MEOS export positions only when the headers are unavailable.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import pandas as pd

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
CATEGORY_FILE = CONFIG_DIR / "CATECODE CK.xlsx"

CATEGORY_FALLBACK = {
    "CK1": "Shoes",
    "CK2": "Bag",
    "CK3": "Acc",
    "CK6": "Slg",
    "CK9": "Acc",
    "CK10": "Acc",
    "CK17": "Gift",
}

def _norm(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())

def _find_column(df, aliases):
    lookup = {_norm(c): c for c in df.columns}
    for alias in aliases:
        if _norm(alias) in lookup:
            return lookup[_norm(alias)]
    return None

def read_meos(uploaded_file):
    """Read MEOS workbook; prefer the processed 'net' sheet when present."""
    raw = uploaded_file.getvalue()
    excel = pd.ExcelFile(io.BytesIO(raw))
    sheet = next((s for s in excel.sheet_names if s.strip().lower() == "net"), None)
    if sheet is None:
        sheet = next((s for s in excel.sheet_names if s.strip().lower() == "raw"), excel.sheet_names[0])
    df = pd.read_excel(io.BytesIO(raw), sheet_name=sheet)
    df.columns = [str(c).strip() for c in df.columns]
    return df, sheet

def read_inventory(uploaded_file):
    raw = uploaded_file.getvalue()
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", low_memory=False)
        except UnicodeDecodeError:
            df = pd.read_csv(io.BytesIO(raw), encoding="latin-1", low_memory=False)
    else:
        df = pd.read_excel(io.BytesIO(raw))
    df.columns = [str(c).strip() for c in df.columns]
    return df

def load_category_mapping(uploaded_override=None):
    """Load fixed category reference; accepts an optional setup-time override."""
    source = uploaded_override
    if source is not None:
        df = pd.read_excel(io.BytesIO(source.getvalue()))
    elif CATEGORY_FILE.exists():
        df = pd.read_excel(CATEGORY_FILE)
    else:
        return CATEGORY_FALLBACK.copy(), "Built-in fallback (limited)"

    df.columns = [str(c).strip() for c in df.columns]
    # Common reference formats: first column is code/prefix, second is category.
    code_col = _find_column(df, ["Cate Code", "Category Code", "Code", "Prefix", "Style Prefix"])
    cate_col = _find_column(df, ["Cate", "Category", "Category Name", "Description"])
    if code_col is None or cate_col is None:
        if len(df.columns) < 2:
            raise ValueError("Category Mapping needs at least two columns: code and category.")
        code_col, cate_col = df.columns[:2]
    mapping = {}
    for _, row in df[[code_col, cate_col]].dropna().iterrows():
        code = str(row[code_col]).strip().upper()
        cate = str(row[cate_col]).strip()
        if code and cate:
            mapping[code] = cate
    if not mapping:
        raise ValueError("No usable Category Mapping rows were found.")
    return mapping, "Uploaded reference" if uploaded_override is not None else str(CATEGORY_FILE.name)

def _style_prefix(style):
    match = re.match(r"^(CK\d+)", str(style).strip().upper())
    return match.group(1) if match else ""

def _pick_meos_columns(df):
    style_col = _find_column(df, ["Style code", "Style Code", "Article", "Style"])
    qty_col = _find_column(df, ["Số lượng sản phẩm", "So luong san pham", "Quantity", "Qty"])
    revenue_col = _find_column(df, ["DOANH THU", "Doanh Số", "Revenue", "Net Sales", "Total Sales"])
    # Original MEOS raw export positions: U, Y, AY (0-based 20, 24, 50).
    if style_col is None and len(df.columns) > 20:
        style_col = df.columns[20]
    if qty_col is None and len(df.columns) > 24:
        qty_col = df.columns[24]
    if revenue_col is None and len(df.columns) > 50:
        revenue_col = df.columns[50]
    if not style_col or not qty_col:
        raise ValueError("MEOS is missing Style Code or Quantity columns.")
    return style_col, qty_col, revenue_col

def build_sales_pivot(meos_df, category_mapping, include_revenue=True):
    style_col, qty_col, revenue_col = _pick_meos_columns(meos_df)
    work = pd.DataFrame({
        "Style Code": meos_df[style_col].astype("string").str.strip(),
        "Total Qty": pd.to_numeric(meos_df[qty_col], errors="coerce").fillna(0),
    })
    if include_revenue and revenue_col:
        work["Total Revenue"] = pd.to_numeric(meos_df[revenue_col], errors="coerce").fillna(0)
    work = work[work["Style Code"].notna() & work["Style Code"].ne("")]
    work["Cate"] = work["Style Code"].map(lambda s: category_mapping.get(_style_prefix(s), "Unmapped"))
    metrics = {"Total Qty": "sum"}
    if "Total Revenue" in work.columns:
        metrics["Total Revenue"] = "sum"
    result = work.groupby(["Cate", "Style Code"], as_index=False, dropna=False).agg(metrics)
    result = result.sort_values(["Cate", "Total Qty", "Style Code"], ascending=[True, False, True]).reset_index(drop=True)
    return result

def _style_from_vg(value):
    text = str(value or "").strip().upper()
    if not text:
        return ""
    # SKU_VG format: STYLE_COLOUR-VN
    return text.split("_", 1)[0].replace("-VN", "")

def build_inventory_mapping(sales_df, inventory_df):
    required = ["SKU", "ATS", "SKU_VG"]
    missing = [c for c in required if c not in inventory_df.columns]
    if missing:
        raise ValueError("Inventory file missing required columns: " + ", ".join(missing))
    inv = inventory_df.copy()
    inv["SKU_VG"] = inv["SKU_VG"].fillna("").astype(str).str.strip()
    inv["ATS"] = pd.to_numeric(inv["ATS"], errors="coerce").fillna(0)
    inv["Style Code"] = inv["SKU_VG"].map(_style_from_vg)
    inv = inv[inv["SKU_VG"].ne("")]
    grouped = inv.groupby(["Style Code", "SKU_VG"], as_index=False).agg(Stock=("ATS", "sum"))
    cols = ["Cate", "Style Code", "Total Qty"]
    if "Total Revenue" in sales_df.columns:
        cols.append("Total Revenue")
    base = sales_df[cols].drop_duplicates("Style Code")
    result = grouped.merge(base, on="Style Code", how="inner")
    ordered = ["Cate", "Style Code", "Total Qty", "SKU_VG", "Stock"]
    if "Total Revenue" in result.columns:
        ordered.append("Total Revenue")
    return result[ordered].sort_values(["Cate", "Total Qty", "Style Code", "SKU_VG"], ascending=[True, False, True, True]).reset_index(drop=True)

def dataframe_to_excel(df, sheet_name="Data"):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name[:31])
        ws = writer.sheets[sheet_name[:31]]
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for column_cells in ws.columns:
            letter = column_cells[0].column_letter
            max_len = max((len(str(cell.value or "")) for cell in column_cells), default=10)
            ws.column_dimensions[letter].width = min(max(max_len + 2, 12), 42)
    output.seek(0)
    return output.getvalue()
