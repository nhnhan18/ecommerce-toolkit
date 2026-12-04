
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
    """Tạo và tái sử dụng Session riêng cho từng worker thread."""

    session = getattr(_thread_local, "session", None)

    if session is None:
        session = requests.Session()

        retry_strategy = Retry(
            total=2,
            connect=2,
            read=2,
            status=2,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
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
# 02. PRODUCTION PRICE SCRAPER
# ==========================================

def get_production_price(product_code, brand="CK"):
    """Scrape production product page and retrieve prices."""

    brand_urls = {
        "CK": "https://www.charleskeith.vn/vn/",
        "PD": "https://www.pedroshoes.com/vn/",
    }

    base_url = brand_urls.get(brand)

    if not base_url:
        raise ValueError(f"Unsupported brand: {brand}")

    url = f"{base_url}{product_code}.html"

    try:
        session = get_session()

        response = session.get(
            url,
            timeout=(10, 25),
        )
        response.raise_for_status()

        soup = BeautifulSoup(response.content, "html.parser")

        # Find sale price
        sales_span = soup.find(
            "span",
            class_=re.compile(r"sales.*ck-vnm-price_formatting")
        )

        sale_price = None

        if sales_span:
            sale_price_text = (
                sales_span.get_text(strip=True)
                .replace("\xa0", "")
                .replace(".", "")
                .replace(",", "")
            )

            sale_price = (
                int(re.sub(r"[^\d]", "", sale_price_text))
                if sale_price_text else None
            )

        # Find original price
        strike_span = soup.find(
            "span",
            class_=re.compile(r"value.*ck-vnm-price_formatting")
        )

        original_price = None

        if strike_span:
            original_text = (
                strike_span.get_text(strip=True)
                .replace("\xa0", "")
                .replace(".", "")
                .replace(",", "")
            )

            original_price = (
                int(re.sub(r"[^\d]", "", original_text))
                if original_text else None
            )

        # Fallback to meta price when neither span is available
        if not original_price and not sale_price:
            meta_price = soup.find("meta", itemprop="price")

            if meta_price and meta_price.get("content"):
                meta_val = int(float(meta_price["content"]))
                original_price = meta_val
                sale_price = meta_val

        # Original production display logic
        if original_price and sale_price and sale_price < original_price:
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
