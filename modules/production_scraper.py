import re

import requests
from bs4 import BeautifulSoup


def get_production_price(product_code, brand="CK"):
    """Scrape a Charles & Keith Vietnam production product page.

    The parsing and price-selection logic follows the original production
    Colab scraper supplied by the user.
    """
    brand_urls = {
    "CK": "https://www.charleskeith.vn/vn/",
    "PD": "https://www.pedroshoes.com/vn/",
    }
    
    base_url = brand_urls.get(brand)
    
    if not base_url:
        raise ValueError(f"Unsupported brand: {brand}")
    
    url = f"{base_url}{product_code}.html"

    try:
        response = requests.get(url, timeout=10)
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
            discount = f"{round(100 * (original_price - sale_price) / original_price)}%"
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
