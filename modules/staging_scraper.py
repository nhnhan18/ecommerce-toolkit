
import requests
import re

from bs4 import BeautifulSoup
from requests.auth import HTTPBasicAuth


def get_staging_price(
    sku,
    site_date,
    username,
    password,
    brand="CK"
):

    brand_urls = {
        "CK": "https://stag.charleskeith.com/vn/",
        "PD": "https://stag.charleskeith.com/vnp/",
    }

    base_url = brand_urls.get(brand)

    if not base_url:
        raise ValueError(f"Unsupported brand: {brand}")

    url = f"{base_url}{sku}.html?__siteDate={site_date}"

    try:
        # Request with retry for ReadTimeout
        response = None

        for attempt in range(3):
            try:
                response = requests.get(
                    url,
                    timeout=(10, 30),
                    auth=HTTPBasicAuth(username, password),
                    headers={
                        "User-Agent": "Mozilla/5.0"
                    }
                )
                break

            except requests.exceptions.ReadTimeout:
                if attempt == 2:
                    raise

        if response.status_code == 401:
            return {
                "SKU": sku,
                "Staging Full Price": None,
                "Staging Current Price": None,
                "Discount (%)": None,
                "Retrieval Error": "401 Unauthorized",
                "URL": url
            }

        if response.status_code != 200:
            return {
                "SKU": sku,
                "Staging Full Price": None,
                "Staging Current Price": None,
                "Discount (%)": None,
                "Retrieval Error": f"HTTP {response.status_code}",
                "URL": url
            }

        soup = BeautifulSoup(
            response.content,
            "html.parser"
        )

        # Get sale price
        sales_span = soup.find(
            "span",
            class_=re.compile(
                r"sales.*ck-vnm-price_formatting"
            )
        )

        sale_price = None

        if sales_span:
            text = sales_span.get_text(strip=True)
            text = text.replace("\xa0", "").replace(",", "")
            digits = re.sub(r"[^\d]", "", text)

            if digits:
                sale_price = int(digits)

        # Get original price
        strike_span = soup.find(
            "span",
            class_=re.compile(
                r"value.*ck-vnm-price_formatting"
            )
        )

        original_price = None

        if strike_span:
            text = strike_span.get_text(strip=True)
            text = text.replace("\xa0", "").replace(",", "")
            digits = re.sub(r"[^\d]", "", text)

            if digits:
                original_price = int(digits)

        # Fallback meta price
        if not original_price and not sale_price:

            meta_price = soup.find(
                "meta",
                itemprop="price"
            )

            if meta_price and meta_price.get("content"):
                meta_val = int(float(meta_price["content"]))
                original_price = meta_val
                sale_price = meta_val

        # Determine prices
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

        # Calculate discount
        if full_price and current_price:
            discount = round(
                100 * (full_price - current_price) / full_price
            )
            discount = f"{discount}%"
        else:
            discount = None

        return {
            "SKU": sku,
            "Staging Full Price": full_price,
            "Staging Current Price": current_price,
            "Discount (%)": discount,
            "Retrieval Error": "",
            "URL": url
        }

    except Exception as e:

        return {
            "SKU": sku,
            "Staging Full Price": None,
            "Staging Current Price": None,
            "Discount (%)": None,
            "Retrieval Error": str(e),
            "URL": url
        }
