
import re
import threading

import requests

from bs4 import BeautifulSoup
from requests.auth import HTTPBasicAuth
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ==========================================
# 01. THREAD-LOCAL SESSION
# ==========================================

_thread_local = threading.local()


def get_session(username, password):
    """
    Reuse HTTP connections within each worker thread.

    Each thread owns its own Session to avoid sharing
    a requests.Session across concurrent workers.
    """

    session_key = (username, password)

    current_key = getattr(
        _thread_local,
        "session_key",
        None
    )

    # Reuse the existing session only when credentials match.
    if (
        hasattr(_thread_local, "session")
        and current_key == session_key
    ):
        return _thread_local.session

    session = requests.Session()

    session.auth = HTTPBasicAuth(
        username,
        password
    )

    session.headers.update({
        "User-Agent": "Mozilla/5.0",
        "Accept": (
            "text/html,application/xhtml+xml,"
            "application/xml;q=0.9,*/*;q=0.8"
        ),
        "Connection": "keep-alive",
    })

    # ----------------------------------
    # Retry configuration
    # ----------------------------------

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
        allowed_methods=frozenset(["GET"]),
        respect_retry_after_header=True,
        raise_on_status=False,
    )

    adapter = HTTPAdapter(
        max_retries=retry_strategy,
        pool_connections=10,
        pool_maxsize=10,
    )

    session.mount(
        "https://",
        adapter
    )

    session.mount(
        "http://",
        adapter
    )

    _thread_local.session = session
    _thread_local.session_key = session_key

    return session


# ==========================================
# 02. PRICE EXTRACTION HELPERS
# ==========================================

def extract_price(span):
    """
    Extract numeric price from a BeautifulSoup element.
    Return None when no valid price is found.
    """

    if not span:
        return None

    text = span.get_text(strip=True)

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


def extract_prices(html):
    """
    Extract original price and sale price from product HTML.
    """

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    # ----------------------------------
    # Sale price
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
    # Original price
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
    # Fallback meta price
    # ----------------------------------

    if not original_price and not sale_price:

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


# ==========================================
# 03. STAGING PRICE SCRAPER
# ==========================================

def get_staging_price(
    sku,
    site_date,
    username,
    password,
    brand="CK",
):
    """
    Retrieve product prices from Staging.

    Returns:
        SKU
        Staging Full Price
        Staging Current Price
        Discount (%)
        Retrieval Error
        URL
    """

    brand_urls = {
        "CK": "https://stag.charleskeith.com/vn/",
        "PD": "https://stag.charleskeith.com/vnp/",
    }

    base_url = brand_urls.get(brand)

    if not base_url:
        raise ValueError(
            f"Unsupported brand: {brand}"
        )

    url = (
        f"{base_url}{sku}.html"
        f"?__siteDate={site_date}"
    )

    try:

        # ----------------------------------
        # Request product page
        # ----------------------------------

        session = get_session(
            username,
            password
        )

        response = session.get(
            url,
            timeout=(10, 25),
        )

        # ----------------------------------
        # Handle HTTP status
        # ----------------------------------

        if response.status_code == 401:

            return {
                "SKU": sku,
                "Staging Full Price": None,
                "Staging Current Price": None,
                "Discount (%)": None,
                "Retrieval Error": "401 Unauthorized",
                "URL": url,
            }

        if response.status_code != 200:

            return {
                "SKU": sku,
                "Staging Full Price": None,
                "Staging Current Price": None,
                "Discount (%)": None,
                "Retrieval Error": (
                    f"HTTP {response.status_code}"
                ),
                "URL": url,
            }

        # ----------------------------------
        # Extract prices
        # ----------------------------------

        original_price, sale_price = extract_prices(
            response.content
        )

        # ----------------------------------
        # Determine Full Price / Current Price
        # ----------------------------------

        if original_price and sale_price:

            full_price = original_price
            current_price = sale_price

        elif original_price:

            full_price = original_price
            current_price = original_price

        elif sale_price:

            full_price = sale_price
            current_price = sale_price

        else:

            full_price = None
            current_price = None

        # ----------------------------------
        # Calculate discount
        # ----------------------------------

        if (
            full_price is not None
            and current_price is not None
            and full_price > 0
        ):

            discount_value = round(
                100 * (
                    full_price - current_price
                ) / full_price
            )

            discount = f"{discount_value}%"

        else:

            discount = None

        return {
            "SKU": sku,
            "Staging Full Price": full_price,
            "Staging Current Price": current_price,
            "Discount (%)": discount,
            "Retrieval Error": "",
            "URL": url,
        }

    except requests.exceptions.Timeout as exc:

        return {
            "SKU": sku,
            "Staging Full Price": None,
            "Staging Current Price": None,
            "Discount (%)": None,
            "Retrieval Error": f"Timeout: {str(exc)}",
            "URL": url,
        }

    except requests.exceptions.ConnectionError as exc:

        return {
            "SKU": sku,
            "Staging Full Price": None,
            "Staging Current Price": None,
            "Discount (%)": None,
            "Retrieval Error": f"Connection Error: {str(exc)}",
            "URL": url,
        }

    except Exception as exc:

        return {
            "SKU": sku,
            "Staging Full Price": None,
            "Staging Current Price": None,
            "Discount (%)": None,
            "Retrieval Error": str(exc),
            "URL": url,
        }
