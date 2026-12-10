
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

def get_staging_price(
    sku,
    site_date,
    username,
    password,
    brand="CK",
):
    """
    Retrieve product prices from Staging.

    Supported brands:
        CK
        PD
    """

    brand = str(brand).strip().upper()

    # Validate brand
    base_url = BRAND_URLS.get(brand)

    if not base_url:
        raise ValueError(
            f"Unsupported brand: {brand}"
        )

    # Build product URL
    url = (
        f"{base_url}{sku}.html"
        f"?__siteDate={site_date}"
    )

    try:
        # Get authenticated session
        session = get_session(
            username,
            password
        )

        response = session.get(
            url,
            timeout=(10, 25),
        )

        # Handle HTTP status
        if response.status_code == 401:
            return create_error_result(
                sku,
                url,
                "401 Unauthorized"
            )

        if response.status_code != 200:
            return create_error_result(
                sku,
                url,
                f"HTTP {response.status_code}"
            )
        
        from bs4 import BeautifulSoup
        
        # DEBUG: Check actual staging HTML
        soup = BeautifulSoup(response.content, "html.parser")
        
        print("========== STAGING DEBUG ==========")
        print("Brand:", brand)
        print("SKU:", sku)
        print("URL:", response.url)
        print("Status:", response.status_code)
        print("HTML length:", len(response.content))
        print("Page title:", soup.title.get_text(strip=True) if soup.title else "No title")
        
        print(
            "CK Full Price element:",
            soup.select_one(
                ".strike-through .value.ck-vnm-price_formatting"
            )
        )
        
        print(
            "CK Special Price element:",
            soup.select_one(
                ".price-discount .sales.ck-vnm-price_formatting"
            )
        )
        
        print(
            "CK Regular Price element:",
            soup.select_one(
                ".prices .sales.ck-vnm-price_formatting"
            )
        )
        
        print("===================================")

        # Brand-specific extraction
        if brand == "CK":
            original_price, sale_price = extract_ck_prices(
                response.content
            )

            # Preserve CK price mapping
            if (
                original_price is not None
                and sale_price is not None
            ):
                full_price = original_price
                current_price = sale_price

            elif original_price is not None:
                full_price = original_price
                current_price = original_price

            elif sale_price is not None:
                full_price = sale_price
                current_price = sale_price

            else:
                full_price = None
                current_price = None

        elif brand == "PD":
            original_price, sale_price = extract_pd_prices(
                response.content
            )

            full_price = original_price
            current_price = sale_price

        # Calculate discount
        discount = calculate_discount(
            full_price,
            current_price
        )

        return {
            "SKU": sku,
            "Staging Full Price": full_price,
            "Staging Current Price": current_price,
            "Discount (%)": discount,
            "Retrieval Error": "",
            "URL": url,
        }

    except requests.exceptions.Timeout as exc:
        return create_error_result(
            sku,
            url,
            f"Timeout: {str(exc)}"
        )

    except requests.exceptions.ConnectionError as exc:
        return create_error_result(
            sku,
            url,
            f"Connection Error: {str(exc)}"
        )

    except Exception as exc:
        return create_error_result(
            sku,
            url,
            str(exc)
        )
