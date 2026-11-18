import json
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.charleskeith.vn"
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "text/html,application/json,*/*",
    "X-Requested-With": "XMLHttpRequest",
}


def create_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


def get_product_info(session, sku):
    """Get PDP metadata, selected color, and available size options."""
    url = f"{BASE_URL}/vn/{sku}.html"
    response = session.get(url, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    product_element = soup.select_one("[data-product-details]")
    if not product_element:
        raise ValueError("Product details not found")

    product_details = json.loads(product_element.get("data-product-details"))

    description_element = soup.select_one("[data-descriptions-url]")
    if not description_element:
        raise ValueError("PDP Description URL not found")

    description_url = urljoin(BASE_URL, description_element.get("data-descriptions-url"))
    description_response = session.get(description_url, timeout=30)
    description_response.raise_for_status()
    description_soup = BeautifulSoup(description_response.text, "html.parser")

    selected_color = description_soup.select_one(
        ".js-color-pdp-attr .js-variant-attribute-color .selected"
    )
    if not selected_color:
        raise ValueError("Selected color not found in PDP Description")

    color_link = selected_color.find_parent("a", class_="js-variant-attribute-color")
    if not color_link:
        raise ValueError("Selected color link not found")

    variation_url = color_link.get("data-url")
    if not variation_url:
        raise ValueError("VariationCache URL not found")
    variation_url = urljoin(BASE_URL, variation_url)

    parsed = urlparse(variation_url)
    params = parse_qs(parsed.query)
    color_param = next((key for key in params if key.endswith("_color")), None)
    if not color_param:
        raise ValueError("Color parameter not found")

    dwvar_id = color_param.replace("dwvar_", "").replace("_color", "")
    color_code = params[color_param][0]

    size_elements = description_soup.select(
        ".js-size-pdp-attr .js-variant-attribute-size"
    )
    sizes = []
    for element in size_elements:
        size_value = element.select_one("[data-attr-value]")
        if not size_value:
            continue
        size_code = size_value.get("data-attr-value")
        size_label = size_value.get_text(strip=True)
        if size_code and size_label:
            sizes.append({"code": size_code, "label": size_label})

    unique_sizes = list({item["code"]: item for item in sizes}.values())
    if not unique_sizes:
        raise ValueError("No sizes found in PDP Description")

    return {
        "sku": sku,
        "master_id": dwvar_id,
        "color_code": color_code,
        "variation_url": variation_url,
        "sizes": unique_sizes,
        "product_details": product_details,
    }


def find_product_data(obj, depth=0):
    if not isinstance(obj, (dict, list)) or depth > 15:
        return None

    if isinstance(obj, dict):
        availability = obj.get("availability")
        if (
            isinstance(availability, dict)
            and "availableToSell" in availability
            and obj.get("id")
            and obj.get("id") != "undefined"
        ):
            return obj

    values = obj.values() if isinstance(obj, dict) else obj
    for value in values:
        found = find_product_data(value, depth + 1)
        if found is not None:
            return found
    return None


def get_ats(session, product_info, size):
    parsed = urlparse(product_info["variation_url"])
    params = parse_qs(parsed.query)
    dwvar_id = product_info["master_id"]

    params[f"dwvar_{dwvar_id}_color"] = [product_info["color_code"]]
    params[f"dwvar_{dwvar_id}_size"] = [size["code"]]

    request_url = urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        urlencode(params, doseq=True),
        parsed.fragment,
    ))

    response = session.get(request_url, timeout=30)
    response.raise_for_status()
    data = response.json()
    product = find_product_data(data)
    if not product:
        raise ValueError("Product variation or ATS data not found")

    availability = product.get("availability", {})
    return {
        "Product ID": product.get("id", ""),
        "SKU": product_info["sku"],
        "Size": size["label"],
        "ATS": availability.get("availableToSell"),
        "Status": product.get("availabilityStatus", ""),
        "Error": "",
    }
