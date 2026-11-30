
import json
from urllib.parse import (
    parse_qs,
    urlencode,
    urljoin,
    urlparse,
    urlunparse,
)

import requests
from bs4 import BeautifulSoup

from .stock_utils import build_ats_row


# =========================================================
# 1. CONFIGURATION
# =========================================================

BASE_URL = "https://www.charleskeith.vn"

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "text/html,application/json,*/*",
    "X-Requested-With": "XMLHttpRequest",
}


# =========================================================
# 2. CREATE SESSION
# =========================================================

def create_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


# =========================================================
# 3. EXTRACT PRODUCT IMAGE FROM PDP
# =========================================================

def extract_product_image(soup, page_url):
    """
    Extract the main product image directly from PDP.

    Priority:
    1. First image in the main PDP gallery (data-index=0)
    2. First image in the PDP gallery
    3. Any image with gallery selector
    4. Open Graph image
    5. Twitter image
    """

    selectors = [
        '.js-pdp-swiper-wrapper img.js-fullscreenslides--zoom[data-index="0"]',
        '.js-pdp-swiper-wrapper img.js-fullscreenslides--zoom',
        'img.js-fullscreenslides--zoom[data-rel="gallery"]',
        'meta[property="og:image"]',
        'meta[name="twitter:image"]',
    ]

    for selector in selectors:

        element = soup.select_one(selector)

        if not element:
            continue

        # Meta image
        if element.name == "meta":
            image_url = element.get("content", "")

        else:
            image_url = ""

            # Try image URL attributes
            for attribute in (
                "src",
                "data-src",
                "data-lazy",
                "data-original",
            ):

                value = element.get(attribute)

                if value and not value.startswith("data:"):
                    image_url = value
                    break

            # Fallback to srcset
            if not image_url:

                srcset = element.get("srcset", "")

                if srcset:
                    image_url = (
                        srcset.split(",")[0]
                        .strip()
                        .split(" ")[0]
                    )

        if image_url:
            return urljoin(page_url, image_url)

    return ""


# =========================================================
# 4. GET PRODUCT INFORMATION
# =========================================================

def get_product_info(session, sku):
    """
    Get product information:
    - Product details
    - Main product image
    - Selected color
    - VariationCache URL
    - Available sizes
    """

    # 1. Get PDP
    url = f"{BASE_URL}/vn/{sku}.html"

    response = session.get(
        url,
        timeout=30,
    )

    response.raise_for_status()

    soup = BeautifulSoup(
        response.text,
        "html.parser",
    )

    # 2. Extract product image directly from PDP
    image_url = extract_product_image(
        soup,
        response.url,
    )

    # 3. Get product details
    product_element = soup.select_one(
        "[data-product-details]"
    )

    if not product_element:
        raise ValueError("Product details not found")

    product_details = json.loads(
        product_element.get("data-product-details")
    )

    # 4. Get PDP Description URL
    description_element = soup.select_one(
        "[data-descriptions-url]"
    )

    if not description_element:
        raise ValueError("PDP Description URL not found")

    description_url = urljoin(
        BASE_URL,
        description_element.get("data-descriptions-url"),
    )

    description_response = session.get(
        description_url,
        timeout=30,
    )

    description_response.raise_for_status()

    description_soup = BeautifulSoup(
        description_response.text,
        "html.parser",
    )

    # 5. Get selected color
    selected_color = description_soup.select_one(
        ".js-color-pdp-attr "
        ".js-variant-attribute-color .selected"
    )

    if not selected_color:
        raise ValueError(
            "Selected color not found in PDP Description"
        )

    color_link = selected_color.find_parent(
        "a",
        class_="js-variant-attribute-color",
    )

    if not color_link:
        raise ValueError("Selected color link not found")

    # 6. Get VariationCache URL
    variation_url = color_link.get("data-url")

    if not variation_url:
        raise ValueError("VariationCache URL not found")

    variation_url = urljoin(
        BASE_URL,
        variation_url,
    )

    # 7. Extract color code and variation ID
    parsed = urlparse(variation_url)
    params = parse_qs(parsed.query)

    color_param = next(
        (
            key for key in params
            if key.endswith("_color")
        ),
        None,
    )

    if not color_param:
        raise ValueError("Color parameter not found")

    dwvar_id = (
        color_param
        .replace("dwvar_", "")
        .replace("_color", "")
    )

    color_code = params[color_param][0]

    # 8. Extract available sizes
    size_elements = description_soup.select(
        ".js-size-pdp-attr .js-variant-attribute-size"
    )

    sizes = []

    for element in size_elements:

        size_value = element.select_one(
            "[data-attr-value]"
        )

        if not size_value:
            continue

        size_code = size_value.get(
            "data-attr-value"
        )

        size_label = size_value.get_text(
            strip=True
        )

        if size_code and size_label:
            sizes.append({
                "code": size_code,
                "label": size_label,
            })

    # 9. Remove duplicate sizes
    unique_sizes = list({
        item["code"]: item
        for item in sizes
    }.values())

    if not unique_sizes:
        raise ValueError(
            "No sizes found in PDP Description"
        )

    # 10. Return product information
    return {
        "sku": sku,
        "master_id": dwvar_id,
        "color_code": color_code,
        "variation_url": variation_url,
        "sizes": unique_sizes,
        "product_details": product_details,
        "image_url": image_url,
    }


# =========================================================
# 5. FIND PRODUCT VARIATION DATA
# =========================================================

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

    values = (
        obj.values()
        if isinstance(obj, dict)
        else obj
    )

    for value in values:

        found = find_product_data(
            value,
            depth + 1,
        )

        if found is not None:
            return found

    return None


# =========================================================
# 6. GET ATS BY SIZE
# =========================================================

def get_ats(session, product_info, size):

    # 1. Parse VariationCache URL
    parsed = urlparse(
        product_info["variation_url"]
    )

    params = parse_qs(
        parsed.query,
    )

    dwvar_id = product_info["master_id"]

    # 2. Set color code
    params[f"dwvar_{dwvar_id}_color"] = [
        product_info["color_code"]
    ]

    # 3. Set size code
    params[f"dwvar_{dwvar_id}_size"] = [
        size["code"]
    ]

    # 4. Build request URL
    request_url = urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        urlencode(params, doseq=True),
        parsed.fragment,
    ))

    # 5. Call VariationCache API
    response = session.get(
        request_url,
        timeout=30,
    )

    response.raise_for_status()

    data = response.json()

    # 6. Find product variation
    product = find_product_data(data)

    if not product:
        raise ValueError(
            "Product variation or ATS data not found"
        )

    # 7. Extract ATS information
    availability = product.get(
        "availability",
        {},
    ) or {}

    # Status is derived from ATS (shared rule with Pedro).
    # The website's own availabilityStatus is kept as "Site Status".
    return build_ats_row(
        product.get("id", ""),
        product_info["sku"],
        size["label"],
        availability.get("availableToSell"),
        site_status=product.get("availabilityStatus", ""),
    )
