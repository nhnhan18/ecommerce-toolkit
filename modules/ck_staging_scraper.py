
import re
import requests

from bs4 import BeautifulSoup
from urllib.parse import urljoin


# =========================================================
# 1. CONFIGURATION
# =========================================================

STAGING_URLS = {
    "CK": "https://stag.charleskeith.com/vn/",
    "PD": "https://stag.charleskeith.com/vnp/"
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


# =========================================================
# 2. COMMON PRICE EXTRACTION
# =========================================================

def extract_price(element):
    """
    Extract numeric price from a BeautifulSoup element.

    Return None when no valid price is found.
    """

    if not element:
        return None

    text = element.get_text(strip=True)

    text = text.replace("\xa0", "")

    digits = re.sub(r"[^\d]", "", text)

    if not digits:
        return None

    return int(digits)


def extract_meta_price(soup):
    """
    Extract price from meta itemprop='price'.
    """

    meta_price = soup.find(
        "meta",
        itemprop="price"
    )

    if not meta_price or not meta_price.get("content"):
        return None

    try:
        return int(float(meta_price["content"]))

    except (TypeError, ValueError):
        return None


# =========================================================
# 3. CK PRICE EXTRACTION
# =========================================================

def extract_ck_prices(html):
    """
    Extract original price and current price from CK HTML.

    CK Sale:
    - Full Price:
      .strike-through .value.ck-vnm-price_formatting

    - Current Price:
      .price-discount .sales.ck-vnm-price_formatting

    CK Regular:
    - Current Price:
      .prices .sales.ck-vnm-price_formatting

    Returns:
        original_price, sale_price
    """

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    # ----------------------------------
    # Original / Full Price
    # ----------------------------------

    original_span = soup.select_one(
        ".strike-through .value.ck-vnm-price_formatting"
    )

    original_price = extract_price(
        original_span
    )

    # ----------------------------------
    # Current / Sale Price
    # ----------------------------------

    sale_span = soup.select_one(
        ".price-discount .sales.ck-vnm-price_formatting"
    )

    # Fallback for regular-price HTML
    if not sale_span:
        sale_span = soup.select_one(
            ".prices .sales.ck-vnm-price_formatting"
        )

    sale_price = extract_price(
        sale_span
    )

    # ----------------------------------
    # Regular Price Fallback
    # ----------------------------------

    if (
        sale_price is None
        and original_price is None
    ):

        regular_span = soup.select_one(
            ".prices .sales.ck-vnm-price_formatting"
        )

        regular_price = extract_price(
            regular_span
        )

        if regular_price is not None:
            original_price = regular_price
            sale_price = regular_price

    # ----------------------------------
    # Meta Price Fallback
    # ----------------------------------

    if (
        sale_price is None
        and original_price is None
    ):

        meta_price = extract_meta_price(soup)

        if meta_price is not None:
            original_price = meta_price
            sale_price = meta_price

    return original_price, sale_price


# =========================================================
# 4. PEDRO PRICE EXTRACTION
# =========================================================

def extract_pd_prices(html):
    """
    Extract original price and current price from Pedro HTML.

    PD Sale:
    - Full Price:
      .strike-through .value.pd-vn-price_formatting

    - Current Price:
      .sales.sales-discount.pd-vn-price_formatting

    PD Regular:
    - Current Price:
      .sales.pd-vn-price_formatting

    Returns:
        original_price, sale_price
    """

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    # ----------------------------------
    # Sale Price HTML
    # ----------------------------------

    original_span = soup.select_one(
        ".strike-through .value.pd-vn-price_formatting"
    )

    sale_span = soup.select_one(
        ".sales.sales-discount.pd-vn-price_formatting"
    )

    original_price = extract_price(
        original_span
    )

    sale_price = extract_price(
        sale_span
    )

    # ----------------------------------
    # Regular Price HTML
    # ----------------------------------

    if (
        original_price is None
        and sale_price is None
    ):

        regular_span = soup.select_one(
            ".prices .sales.pd-vn-price_formatting"
        )

        regular_price = extract_price(
            regular_span
        )

        if regular_price is not None:
            original_price = regular_price
            sale_price = regular_price

    # ----------------------------------
    # Meta Price Fallback
    # ----------------------------------

    if (
        original_price is None
        and sale_price is None
    ):

        meta_price = extract_meta_price(soup)

        if meta_price is not None:
            original_price = meta_price
            sale_price = meta_price

    return original_price, sale_price


# =========================================================
# 5. MAIN STAGING SCRAPER
# =========================================================

def get_staging_price(product_code, brand="CK"):
    """
    Get product prices from staging website.

    Supported brands:
    - CK: Charles & Keith
    - PD: Pedro

    Returns:
        {
            "Full Price": int or None,
            "Current Price": int or None,
            "URL": str,
            "Error": str or None
        }
    """

    brand = str(brand).upper().strip()

    # ----------------------------------
    # Validate Brand
    # ----------------------------------

    if brand not in STAGING_URLS:
        return {
            "Full Price": None,
            "Current Price": None,
            "URL": None,
            "Error": f"Unsupported brand: {brand}"
        }

    # ----------------------------------
    # Build Product URL
    # ----------------------------------

    base_url = STAGING_URLS[brand]

    url = urljoin(
        base_url,
        str(product_code).lstrip("/")
    )

    try:

        # ----------------------------------
        # Request Product Page
        # ----------------------------------

        response = requests.get(
            url,
            headers=HEADERS,
            timeout=20
        )

        response.raise_for_status()

        html = response.text

        # ----------------------------------
        # Brand-specific Extraction
        # ----------------------------------

        if brand == "CK":

            original_price, sale_price = extract_ck_prices(
                html
            )

        elif brand == "PD":

            original_price, sale_price = extract_pd_prices(
                html
            )

        # ----------------------------------
        # Return Result
        # ----------------------------------

        return {
            "Full Price": original_price,
            "Current Price": sale_price,
            "URL": url,
            "Error": None
        }

    except requests.exceptions.RequestException as e:

        return {
            "Full Price": None,
            "Current Price": None,
            "URL": url,
            "Error": str(e)
        }

    except Exception as e:

        return {
            "Full Price": None,
            "Current Price": None,
            "URL": url,
            "Error": str(e)
        }
