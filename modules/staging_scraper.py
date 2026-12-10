
import re

from bs4 import BeautifulSoup


# ==========================================
# 01. COMMON PRICE EXTRACTION
# ==========================================

def extract_price(element):
    """
    Extract numeric price from a BeautifulSoup element.

    Return None when no valid price is found.
    """

    if not element:
        return None

    text = element.get_text(
        strip=True
    )

    text = (
        text
        .replace("\xa0", "")
        .replace(",", "")
    )

    digits = re.sub(
        r"[^\d]",
        "",
        text
    )

    if not digits:
        return None

    return int(digits)


# ==========================================
# 02. META PRICE FALLBACK
# ==========================================

def extract_meta_price(soup):
    """
    Extract price from meta itemprop='price'.
    """

    meta_price = soup.find(
        "meta",
        itemprop="price"
    )

    if (
        not meta_price
        or not meta_price.get("content")
    ):
        return None

    try:
        return int(
            float(meta_price["content"])
        )

    except (TypeError, ValueError):
        return None


# ==========================================
# 03. CK PRICE EXTRACTION
# ==========================================

def extract_ck_prices(html):
    """
    Extract original price and current price from CK HTML.

    Sale product:
    - Full Price:
      .strike-through .value.ck-vnm-price_formatting

    - Current Price:
      .price-discount .sales.ck-vnm-price_formatting

    Regular product:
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
    # Full Price
    # ----------------------------------

    original_span = soup.select_one(
        ".strike-through .value.ck-vnm-price_formatting"
    )

    original_price = extract_price(
        original_span
    )

    # ----------------------------------
    # Current / Special Price
    # ----------------------------------

    sale_span = soup.select_one(
        ".price-discount .sales.ck-vnm-price_formatting"
    )

    sale_price = extract_price(
        sale_span
    )

    # ----------------------------------
    # Regular Price
    # ----------------------------------

    if sale_price is None:

        regular_span = soup.select_one(
            ".prices .sales.ck-vnm-price_formatting"
        )

        regular_price = extract_price(
            regular_span
        )

        if regular_price is not None:
            sale_price = regular_price

    # ----------------------------------
    # Meta Price Fallback
    # ----------------------------------

    if (
        original_price is None
        and sale_price is None
    ):

        meta_price = extract_meta_price(
            soup
        )

        if meta_price is not None:
            original_price = meta_price
            sale_price = meta_price

    return original_price, sale_price
