"""Shared helpers for the CKVN and Pedro stock checkers.

Status rule (single source of truth for both tools):
    ATS > 0   -> IN_STOCK
    ATS <= 0  -> OUT_OF_STOCK   (a negative ATS is shown as-is but counts as out of stock)
    ATS missing / invalid -> ERROR
"""

import re

import pandas as pd

# ---------------------------------------------------------------------------
# Status constants (change the strings here if downstream Excel formulas
# still expect the old "NOT_AVAILABLE" value).
# ---------------------------------------------------------------------------
STATUS_IN_STOCK = "IN_STOCK"
STATUS_OUT_OF_STOCK = "OUT_OF_STOCK"
STATUS_ERROR = "ERROR"
STATUS_PRODUCT_ERROR = "PRODUCT_ERROR"
ERROR_STATUSES = (STATUS_ERROR, STATUS_PRODUCT_ERROR)

STOCK_COLUMNS = [
    "Product ID",
    "SKU",
    "Size",
    "ATS",
    "Status",
    "Site Status",
    "Error",
]

DEFAULT_ATS_ERROR = "availableToSell không hợp lệ hoặc bị thiếu"


# ---------------------------------------------------------------------------
# ATS -> status
# ---------------------------------------------------------------------------
def parse_ats(raw):
    """Return ATS as int, or None when missing / not a number."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError, OverflowError):
        return None


def ats_to_status(ats):
    if ats is None:
        return STATUS_ERROR
    return STATUS_IN_STOCK if ats > 0 else STATUS_OUT_OF_STOCK


def build_ats_row(product_id, sku, size_label, ats_raw, site_status="", error=""):
    """Build one result row. Status is always derived from ATS."""
    ats = parse_ats(ats_raw)
    status = ats_to_status(ats)

    if ats is None:
        error_text = error or DEFAULT_ATS_ERROR
    else:
        error_text = ""

    return {
        "Product ID": product_id or "",
        "SKU": sku,
        "Size": size_label,
        "ATS": ats,
        "Status": status,
        "Site Status": site_status or "",
        "Error": error_text,
    }


# ---------------------------------------------------------------------------
# Size ordering
# ---------------------------------------------------------------------------
_LETTER_SIZES = [
    "XXXS", "XXS", "XS", "S", "M", "L", "XL", "XXL", "2XL", "XXXL", "3XL",
]
_ONE_SIZE = {"ONE SIZE", "ONESIZE", "OS", "FREE SIZE", "FREE", "U", "UNI"}


def size_sort_key(label):
    """Sort key: numeric sizes first (35, 36, 37.5, 10), then XS..XXL, then One Size."""
    text = str(label or "").strip()
    upper = text.upper()

    match = re.match(r"^\d+(?:[.,]\d+)?", text)
    if match:
        return (0, float(match.group(0).replace(",", ".")), upper)

    if upper in _LETTER_SIZES:
        return (1, _LETTER_SIZES.index(upper), upper)

    if upper in _ONE_SIZE:
        return (2, 0, upper)

    return (3, 0, upper)


def sort_size_rows(df, column="Size"):
    """Return df sorted by size order (stable, keeps site order for ties)."""
    if df.empty:
        return df
    labels = df[column].tolist()
    order = sorted(range(len(labels)), key=lambda i: size_sort_key(labels[i]))
    return df.iloc[order]


# ---------------------------------------------------------------------------
# Per-product summary used by both stock pages
# ---------------------------------------------------------------------------
def summarize_product(group):
    """Return counts for one SKU group of result rows (ATS based)."""
    sizes = group[group["Size"].astype(str) != ""].copy()
    sizes["ATS_numeric"] = pd.to_numeric(sizes["ATS"], errors="coerce")

    return {
        "sizes": sizes,
        "available": int((sizes["ATS_numeric"] > 0).sum()),
        "sold": int((sizes["ATS_numeric"] <= 0).sum()),
        "total_ats": int(sizes["ATS_numeric"].fillna(0).clip(lower=0).sum()),
        "has_error": bool(group["Status"].isin(ERROR_STATUSES).any()),
    }
