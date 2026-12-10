from bs4 import BeautifulSoup


def extract_price(element):
    """
    Extract numeric price from a BeautifulSoup element.
    Return None when no valid price is found.
    """

    if not element:
        return None

    text = element.get_text(strip=True)

    text = (
        text
        .replace("\xa0", "")
        .replace(",", "")
    )

    import re

    digits = re.sub(
        r"[^\d]",
        "",
        text
    )

    if not digits:
        return None

    return int(digits)


def extract_pd_prices(html):
    """
    Extract original price and sale price from PD product HTML.

    PD selectors:
    - Full Price:
      .strike-through .value.pd-vn-price_formatting

    - Current Price:
      .sales.sales-discount.pd-vn-price_formatting

    - Fallback:
      meta[itemprop="price"] for Current Price only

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
        ".strike-through .value.pd-vn-price_formatting"
    )

    original_price = extract_price(
        original_span
    )

    # ----------------------------------
    # Current Price
    # ----------------------------------

    sale_span = soup.select_one(
        ".sales.sales-discount.pd-vn-price_formatting"
    )

    sale_price = extract_price(
        sale_span
    )

    # ----------------------------------
    # Fallback Meta Price
    # ----------------------------------

    if sale_price is None:

        meta_price = soup.find(
            "meta",
            itemprop="price"
        )

        if (
            meta_price
            and meta_price.get("content")
        ):

            try:
                sale_price = int(
                    float(meta_price["content"])
                )

            except (TypeError, ValueError):
                pass

    return original_price, sale_price
