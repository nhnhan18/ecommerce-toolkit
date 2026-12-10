import re
from bs4 import BeautifulSoup


def extract_price(element):
    if not element:
        return None

    text = element.get_text(strip=True)

    text = (
        text
        .replace("\xa0", "")
        .replace(",", "")
    )

    digits = re.sub(r"[^\d]", "", text)

    return int(digits) if digits else None


def extract_pd_prices(html):
    """
    Extract PD Full Price and Current Price.

    Regular price:
        Full Price = sales
        Current Price = meta price

    Sale price:
        Full Price = strike-through value
        Current Price = sales-discount
    """

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    # ----------------------------------
    # Detect sale price
    # ----------------------------------

    sale_span = soup.select_one(
        ".sales.sales-discount.pd-vn-price_formatting"
    )

    # ----------------------------------
    # Sale product
    # ----------------------------------

    if sale_span:

        original_span = soup.select_one(
            ".strike-through .value.pd-vn-price_formatting"
        )

        full_price = extract_price(
            original_span
        )

        current_price = extract_price(
            sale_span
        )

    # ----------------------------------
    # Regular-price product
    # ----------------------------------

    else:

        regular_span = soup.select_one(
            ".sales.pd-vn-price_formatting"
        )

        regular_price = extract_price(
            regular_span
        )

        meta_price = soup.select_one(
            'meta[itemprop="price"]'
        )

        try:
            meta_value = (
                int(float(meta_price["content"]))
                if meta_price and meta_price.get("content")
                else None
            )
        except (TypeError, ValueError):
            meta_value = None

        full_price = regular_price
        current_price = meta_value

    return full_price, current_price
