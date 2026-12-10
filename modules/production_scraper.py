
import re
import threading

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ==========================================
# 01. SESSION MANAGEMENT
# ==========================================

_thread_local = threading.local()


def get_session():
    """Create and reuse a Session for each worker thread."""

    session = getattr(
        _thread_local,
        "session",
        None
    )

    if session is None:

        session = requests.Session()

        retry_strategy = Retry(
            total=2,
            connect=2,
            read=2,
            status=2,
            backoff_factor=0.5,
            status_forcelist=[
                429,
                500,
                502,
                503,
                504,
            ],
            allowed_methods=["GET"],
            respect_retry_after_header=True,
            raise_on_status=False,
        )

        adapter = HTTPAdapter(
            max_retries=retry_strategy,
            pool_connections=10,
            pool_maxsize=10,
        )

        session.mount("https://", adapter)
        session.mount("http://", adapter)

        session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        })

        _thread_local.session = session

    return session


# ==========================================
# 02. COMMON PRICE HELPER
# ==========================================

def extract_price(element):
    """
    Extract numeric price from a BeautifulSoup element.
    Return None when no valid price is found.
    """

    if not element:
        return None

    text = (
        element.get_text(strip=True)
        .replace("\xa0", "")
        .replace(".", "")
        .replace(",", "")
    )

    digits = re.sub(
        r"[^\d]",
        "",
        text
    )

    return int(digits) if digits else None


def extract_meta_price(soup):
    """Extract price from meta itemprop='price'."""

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
    Extract CK original price and sale price.

    Original CK selectors:
    - Sale: sales + ck-vnm-price_formatting
    - Original: value + ck-vnm-price_formatting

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
        class_=re.compile(
            r"sales.*ck-vnm-price_formatting"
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
        class_=re.compile(
            r"value.*ck-vnm-price_formatting"
        )
    )

    original_price = extract_price(
        strike_span
    )

    # ----------------------------------
    # Fallback Meta Price
    # ----------------------------------

    if (
        not original_price
        and not sale_price
    ):

        meta_value = extract_meta_price(
            soup
        )

        if meta_value is not None:
            original_price = meta_value
            sale_price = meta_value

    return original_price, sale_price


# ==========================================
# 04. PD PRICE EXTRACTION
# ==========================================

def extract_pd_prices(html):
    """
    Extract PD Full Price and Current Price.

    Regular-price product:
        Full Price = sales
        Current Price = meta price

    Sale product:
        Full Price = strike-through value
        Current Price = sales-discount

    Returns:
        full_price, current_price
    """

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    # ----------------------------------
    # Detect Sale Product
    # ----------------------------------

    sale_span = soup.select_one(
        ".sales.sales-discount.pd-vn-price_formatting"
    )

    # ----------------------------------
    # Sale Product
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
    # Regular-price Product
    # ----------------------------------

    else:

        regular_span = soup.select_one(
            ".sales.pd-vn-price_formatting"
        )

        regular_price = extract_price(
            regular_span
        )

        meta_price = extract_meta_price(
            soup
        )

        full_price = regular_price

        current_price = (
            meta_price
            if meta_price is not None
            else regular_price
        )

    return full_price, current_price


# ==========================================
# 05. DISCOUNT CALCULATION
# ==========================================

def calculate_discount(
    full_price,
    current_price
):
    """Calculate discount percentage."""

    if (
        full_price is None
        or current_price is None
        or full_price <= 0
    ):
        return ""

    discount_value = round(
        100 * (
            full_price - current_price
        ) / full_price
    )

    return f"{discount_value}%"


# ==========================================
# 06. PRODUCTION PRICE SCRAPER
# ==========================================

def get_production_price(
    product_code,
    brand="CK"
):
    """
    Scrape production product page and retrieve prices.

    Supported brands:
        CK
        PD

    Returns:
        Article
        Full Price
        Current Price/Markdown
        Discount (%)
        URL
        Error
    """

    brand = str(brand).strip().upper()

    brand_urls = {
        "CK": "https://www.charleskeith.vn/vn/",
        "PD": "https://www.pedroshoes.com/vn/",
    }

    base_url = brand_urls.get(brand)

    if not base_url:
        raise ValueError(
            f"Unsupported brand: {brand}"
        )

    url = f"{base_url}{product_code}.html"

    try:

        # ----------------------------------
        # Request Product Page
        # ----------------------------------

        session = get_session()

        response = session.get(
            url,
            timeout=(10, 25),
        )

        response.raise_for_status()

        # ----------------------------------
        # Brand-specific Price Extraction
        # ----------------------------------

        if brand == "CK":

            original_price, sale_price = (
                extract_ck_prices(
                    response.content
                )
            )

            # Preserve original CK display logic
            if (
                original_price
                and sale_price
                and sale_price < original_price
            ):

                discount = (
                    f"{round(100 * (original_price - sale_price) / original_price)}%"
                )

                full_price_display = original_price
                current_price_display = sale_price

            elif original_price and not sale_price:

                discount = "0%"

                full_price_display = original_price
                current_price_display = original_price

            elif sale_price and not original_price:

                discount = "0%"

                full_price_display = sale_price
                current_price_display = sale_price

            elif original_price == sale_price:

                discount = "0%"

                full_price_display = original_price
                current_price_display = sale_price

            else:

                discount = ""

                full_price_display = ""
                current_price_display = ""

        elif brand == "PD":

            full_price, current_price = (
                extract_pd_prices(
                    response.content
                )
            )

            # PD price mapping
            full_price_display = (
                full_price
                if full_price is not None
                else ""
            )

            current_price_display = (
                current_price
                if current_price is not None
                else ""
            )

            discount = calculate_discount(
                full_price,
                current_price
            )

        # ----------------------------------
        # Return Result
        # ----------------------------------

        return {
            "Article": product_code,
            "Full Price": full_price_display,
            "Current Price/Markdown": current_price_display,
            "Discount (%)": discount,
            "URL": url,
            "Error": ""
        }

    except Exception as e:

        return {
            "Article": product_code,
            "Full Price": "",
            "Current Price/Markdown": "",
            "Discount (%)": "",
            "URL": url,
            "Error": str(e)
        }
