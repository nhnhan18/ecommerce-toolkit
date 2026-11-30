"""Price verification rules for Tool 01 (Verify Price).

Reference date = the Site Date chosen on Staging (or "now" in Vietnam for
Production). Dates in the price file are whole days: a "from" date is
effective from 00:00 of that day, a "to" date is effective through the end
of that day. A blank "to" date means no end date; a blank "from" date means
no start restriction.

For each SKU at the reference date:

1. Special active  (Special_price present and reference date inside
   Special_from_date..Special_to_date)
       expected Full    = Price   (only if Price itself is effective)
       expected Current = Special_price
2. Special not active, Price effective
       expected Full = expected Current = Price
3. Price not effective (reference date before Price_from_date or after
   Price_to_date) and no active Special
       -> NOT EFFECTIVE: the price file holds nothing to compare against.
"""

from datetime import date, datetime

import numpy as np
import pandas as pd

STATUS_PASS = "🟢 PASS"
STATUS_FAIL = "🔴 FAIL"
STATUS_ERROR = "🟠 ERROR"
STATUS_NOT_EFFECTIVE = "⚪ NOT EFFECTIVE"

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d")


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------
def _is_blank(value):
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _to_number(value):
    """Return float, or None for blank / non-numeric values."""
    if _is_blank(value):
        return None
    try:
        if isinstance(value, str):
            return float(value.replace(",", "").strip())
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_number(value):
    """Whole numbers as int (nicer in tables / Excel)."""
    if value is None:
        return None
    return int(value) if float(value).is_integer() else float(value)


def parse_file_date(value, column="date"):
    """Parse a date from the price file into datetime.date (or None if blank).

    Accepts 20261118 (int / float / text), 2026-11-18, 18/11/2026,
    and real Excel dates. Raises ValueError for anything else.
    """
    if _is_blank(value):
        return None

    if isinstance(value, datetime):  # includes pandas Timestamp
        return value.date()
    if isinstance(value, date):
        return value

    if isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool):
        text = str(int(value))
    else:
        text = str(value).strip()
        if text.endswith(".0"):
            text = text[:-2]

    if text.isdigit():
        if len(text) == 8:
            try:
                return datetime.strptime(text, "%Y%m%d").date()
            except ValueError:
                pass
        raise ValueError(f"Invalid date '{value}' in {column} (expected YYYYMMDD).")

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"Invalid date '{value}' in {column} (expected YYYYMMDD).")


def _in_range(ref_date, start, end):
    return (start is None or start <= ref_date) and (end is None or ref_date <= end)


def _range_text(start, end):
    start_text = start.isoformat() if start else "no start date"
    end_text = end.isoformat() if end else "no end date"
    return f"{start_text} → {end_text}"


def _money(value):
    return f"{value:,.0f}"


# ---------------------------------------------------------------------------
# Expected prices
# ---------------------------------------------------------------------------
def resolve_expected_prices(row, ref_date):
    """Work out the expected prices for one price-file row at ref_date.

    Returns a dict:
        compare           True when there is something to compare
        expected_full     float or None (None = Full Price is not compared)
        expected_current  float or None
        rule              human-readable explanation of the rule applied
    Raises ValueError for unusable data (bad date, missing Price).
    """
    price = _to_number(row.get("Price"))
    special = _to_number(row.get("Special_price"))

    price_from = parse_file_date(row.get("Price_from_date"), "Price_from_date")
    price_to = parse_file_date(row.get("Price_to_date"), "Price_to_date")
    special_from = parse_file_date(row.get("Special_from_date"), "Special_from_date")
    special_to = parse_file_date(row.get("Special_to_date"), "Special_to_date")

    price_effective = price is not None and _in_range(ref_date, price_from, price_to)
    special_active = special is not None and _in_range(ref_date, special_from, special_to)

    # 1) Special price active
    if special_active:
        rule = f"Special active ({_range_text(special_from, special_to)})"
        expected_full = price if price_effective else None
        if expected_full is None:
            reason = "missing" if price is None else "not effective"
            rule += f"; Full Price not compared (Price {reason})"
        return {
            "compare": True,
            "expected_full": expected_full,
            "expected_current": special,
            "rule": rule,
        }

    if price is None:
        raise ValueError("Price is missing in the price file.")

    # 2) Regular price effective
    if price_effective:
        if special is None:
            rule = "No special price → Price"
        elif special_from and ref_date < special_from:
            rule = f"Special not started (from {special_from.isoformat()}) → Price"
        else:
            rule = f"Special expired (to {special_to.isoformat()}) → Price"
        return {
            "compare": True,
            "expected_full": price,
            "expected_current": price,
            "rule": rule,
        }

    # 3) Regular price not effective -> nothing to compare
    if price_from and ref_date < price_from:
        rule = f"Price not effective yet (from {price_from.isoformat()})"
    else:
        rule = f"Price expired (to {price_to.isoformat()})"
    return {
        "compare": False,
        "expected_full": None,
        "expected_current": None,
        "rule": rule,
    }


# ---------------------------------------------------------------------------
# Verification of one SKU
# ---------------------------------------------------------------------------
def verify_row(row, reference_dt, environment, full_col, current_col):
    """Verify one merged row (price file + scraped prices). Returns a result dict."""
    result = {
        "SKU": row.get("SKU"),
        "Style Code": row.get("Style Code"),
        "Reference Date": reference_dt.strftime("%Y-%m-%d %H:%M"),
        "Input Full Price": row.get("Price"),
        "Input Special Price": row.get("Special_price"),
        full_col: row.get(full_col),
        current_col: row.get(current_col),
        "Expected Full Price": None,
        "Expected Current Price": None,
        "Full Price Difference": None,
        "Price Difference": None,
        "Verification Status": STATUS_ERROR,
        "Price Rule Applied": "",
        "Note / Detail": "",
    }

    def finish(status, note):
        result["Verification Status"] = status
        result["Note / Detail"] = note
        return result

    # 1. SKU not in the price file
    if row.get("Mapping Status") != "Mapped":
        return finish(STATUS_ERROR, "Style code not found in price file.")

    # 2. Expected prices at the reference date
    try:
        expected = resolve_expected_prices(row, reference_dt.date())
    except ValueError as exc:
        return finish(STATUS_ERROR, str(exc))

    result["Price Rule Applied"] = expected["rule"]
    result["Expected Full Price"] = _clean_number(expected["expected_full"])
    result["Expected Current Price"] = _clean_number(expected["expected_current"])

    # 3. Nothing to compare against at this date
    if not expected["compare"]:
        return finish(
            STATUS_NOT_EFFECTIVE,
            "Price not effective at the reference date; no price to compare.",
        )

    # 4. Retrieval problems
    retrieval_error = row.get("Retrieval Error")
    if not _is_blank(retrieval_error):
        return finish(STATUS_ERROR, str(retrieval_error))

    actual_current = _to_number(row.get(current_col))
    if actual_current is None:
        return finish(STATUS_ERROR, f"{environment} current price not found.")

    expected_full = expected["expected_full"]
    actual_full = _to_number(row.get(full_col))
    if expected_full is not None and actual_full is None:
        return finish(STATUS_ERROR, f"{environment} full price not found.")

    # 5. Compare
    problems = []

    current_diff = actual_current - expected["expected_current"]
    result["Price Difference"] = _clean_number(current_diff)
    if abs(current_diff) >= 0.5:
        problems.append(
            f"Current: expected {_money(expected['expected_current'])} "
            f"/ actual {_money(actual_current)}"
        )

    if expected_full is not None:
        full_diff = actual_full - expected_full
        result["Full Price Difference"] = _clean_number(full_diff)
        if abs(full_diff) >= 0.5:
            problems.append(
                f"Full: expected {_money(expected_full)} "
                f"/ actual {_money(actual_full)}"
            )

    if problems:
        return finish(STATUS_FAIL, "; ".join(problems))

    if expected_full is None:
        return finish(STATUS_PASS, "Current price matched (Full Price not compared).")
    return finish(STATUS_PASS, "Full and Current price matched.")
