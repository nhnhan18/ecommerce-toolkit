import re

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

    digits = re.sub(r"[^\d]", "", text)

    if not digits:
        return None

    return int(digits)


def extract_ck_prices(html):
    """
    Extract original price and sale price from CK product HTML.

    CK selectors:
    - Full Price: value + ck-vnm-price_formatting
    - Current Price: sales + ck-vnm-price_formatting

    Returns:
        original_price, sale_price
    """

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    # ----------------------------------
    # Sale Price
    # ----------------------------------

    sales_span = soup.find(
        "span",
        class_=lambda classes: (
            classes is not None
            and "sales" in classes
            and any(
                "ck-vnm-price_formatting" in cls
                for cls in classes
            )
        )
    )

    sale_price = extract_price(
        sales_span
    )

    # ----------------------------------
    # Original Price
    # ----------------------------------

    strike_span = soup.find(
        "span",
        class_=lambda classes: (
            classes is not None
            and "value" in classes
            and any(
                "ck-vnm-price_formatting" in cls
                for cls in classes
            )
        )
    )

    original_price = extract_price(
        strike_span
    )

    # ----------------------------------
    # Fallback Meta Price
    # ----------------------------------

    if (
        original_price is None
        and sale_price is None
    ):

        meta_price = soup.find(
            "meta",
            itemprop="price"
        )

        if (
            meta_price
            and meta_price.get("content")
        ):

            try:
                meta_value = int(
                    float(meta_price["content"])
                )

                original_price = meta_value
                sale_price = meta_value

            except (TypeError, ValueError):
                pass

    return original_price, sale_price
