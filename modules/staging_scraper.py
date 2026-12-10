
import threading
import requests

from requests.auth import HTTPBasicAuth
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from modules.ck_staging_scraper import extract_ck_prices
from modules.pd_staging_scraper import extract_pd_prices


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

    session_key = (
        username,
        password
    )

    current_key = getattr(
        _thread_local,
        "session_key",
        None
    )

    # ----------------------------------
    # Reuse existing session
    # ----------------------------------

    if (
        hasattr(_thread_local, "session")
        and current_key == session_key
    ):
        return _thread_local.session

    # ----------------------------------
    # Create new session
    # ----------------------------------

    # Close previous session if credentials changed
    old_session = getattr(
        _thread_local,
        "session",
        None
    )

    if old_session:
        old_session.close()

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
# 02. BRAND CONFIGURATION
# ==========================================

BRAND_URLS = {
    "CK": "https://stag.charleskeith.com/vn/",
    "PD": "https://stag.charleskeith.com/vnp/",
}


# ==========================================
# 03. ERROR RESPONSE
# ==========================================

def create_error_result(
    sku,
    url,
    error_message
):
    """
    Return standardized error result.
    """

    return {
        "SKU": sku,
        "Staging Full Price": None,
        "Staging Current Price": None,
        "Discount (%)": None,
        "Retrieval Error": str(error_message),
        "URL": url,
    }


# ==========================================
# 04. DISCOUNT CALCULATION
# ==========================================

def calculate_discount(
    full_price,
    current_price
):
    """
    Calculate discount percentage.
    """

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

        return f"{discount_value}%"

    return None


# ==========================================
# 05. STAGING PRICE SCRAPER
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

    Supported brands:
        CK
        PD

    Returns:
        SKU
        Staging Full Price
        Staging Current Price
        Discount (%)
        Retrieval Error
        URL
    """

    brand = str(brand).strip().upper()

    # ----------------------------------
    # Validate brand
    # ----------------------------------

    base_url = BRAND_URLS.get(brand)

    if not base_url:

        raise ValueError(
            f"Unsupported brand: {brand}"
        )

    # ----------------------------------
    # Build product URL
    # ----------------------------------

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

        actual_url = response.url

        # ----------------------------------
        # Handle HTTP status
        # ----------------------------------

        if response.status_code == 401:

            return create_error_result(
                sku,
                actual_url,
                "401 Unauthorized"
            )

        if response.status_code != 200:

            return create_error_result(
                sku,
                actual_url,
                f"HTTP {response.status_code}"
            )

        # ----------------------------------
        # Debug information
        # ----------------------------------

        print("========== STAGING DEBUG ==========")
        print("Brand:", brand)
        print("SKU:", sku)
        print("Requested URL:", url)
        print("Actual URL:", actual_url)
        print("Status:", response.status_code)
        print("HTML length:", len(response.content))

        # ----------------------------------
        # Brand-specific price extraction
        # ----------------------------------

        if brand == "CK":

            original_price, sale_price = (
                extract_ck_prices(
                    response.content
                )
            )

            print("CK Original Price:", original_price)
            print("CK Sale Price:", sale_price)

            # Preserve existing CK fallback logic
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

            original_price, sale_price = (
                extract_pd_prices(
                    response.content
                )
            )

            print("PD Original Price:", original_price)
            print("PD Sale Price:", sale_price)

            # PD uses independent price mapping
            full_price = original_price
            current_price = sale_price

        else:

            return create_error_result(
                sku,
                actual_url,
                f"Unsupported brand: {brand}"
            )

        # ----------------------------------
        # Calculate discount
        # ----------------------------------

        discount = calculate_discount(
            full_price,
            current_price
        )

        print("Full Price:", full_price)
        print("Current Price:", current_price)
        print("Discount:", discount)
        print("===================================")

        # ----------------------------------
        # Return result
        # ----------------------------------

        return {
            "SKU": sku,
            "Staging Full Price": full_price,
            "Staging Current Price": current_price,
            "Discount (%)": discount,
            "Retrieval Error": "",
            "URL": actual_url,
        }

    # ==================================
    # ERROR HANDLING
    # ==================================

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

    except requests.exceptions.RequestException as exc:

        return create_error_result(
            sku,
            url,
            f"Request Error: {str(exc)}"
        )

    except Exception as exc:

        return create_error_result(
            sku,
            url,
            str(exc)
        )
