"""Pedro Vietnam stock checker scraper.

Tách riêng khỏi module CKVN. Dữ liệu tồn theo size lấy từ
Product-VariationCache -> product.availability.availableToSell.
"""

import json
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.pedroshoes.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/json,*/*",
    "X-Requested-With": "XMLHttpRequest",
}


def create_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


def normalize_product_url(value):
    """Accept a Pedro product URL or a product SKU/path."""
    value = (value or "").strip()
    if not value:
        raise ValueError("Vui lòng nhập SKU hoặc URL sản phẩm Pedro.")
    if value.startswith(("https://", "http://")):
        parsed = urlparse(value)
        if "pedroshoes.com" not in parsed.netloc.lower():
            raise ValueError("URL không thuộc website pedroshoes.com.")
        return value
    value = value.lstrip("/")
    if value.endswith(".html"):
        return urljoin(BASE_URL + "/", value)
    return f"{BASE_URL}/vn/women/{value}.html"


def _first_value(obj, keys):
    if not isinstance(obj, dict):
        return None
    for key in keys:
        value = obj.get(key)
        if value not in (None, ""):
            return value
    return None


def _find_variation_url(soup, page_url):
    """Find a Product-VariationCache URL exposed in PDP markup."""
    candidates = []
    for element in soup.find_all(True):
        for attr in ("data-url", "href", "action", "data-href"):
            value = element.get(attr)
            if value and "Product-VariationCache" in value:
                candidates.append(value)

    if not candidates:
        # Some templates keep the action URL in inline scripts or JSON attributes.
        html = str(soup)
        match = re.search(
            r"(?:https?:)?//[^\"'\s<>]*Product-VariationCache[^\"'\s<>]*"
            r"|/[^\"'\s<>]*Product-VariationCache[^\"'\s<>]*",
            html,
        )
        if match:
            candidates.append(match.group(0))

    # Prefer a variation URL that already contains a size parameter.
    # Pedro's PDP may expose several VariationCache URLs; the first one is
    # not always the size swatch URL.
    normalized = [
        urljoin(
            page_url,
            candidate.replace("\\u0026", "&").replace("&amp;", "&"),
        )
        for candidate in candidates
    ]

    for candidate in normalized:
        query = parse_qs(urlparse(candidate).query)
        if any(
            key.lower().endswith("_size") or key.lower() == "size"
            for key in query
        ):
            return candidate

    return normalized[0] if normalized else ""


def _extract_sizes(soup):
    """Extract unique size code/label pairs from common SFCC size controls."""
    selectors = [
        '[data-attr-value][data-attr="size"]',
        '[data-attr-value][data-attribute="size"]',
        ".size-selector [data-attr-value]",
        ".size-attribute [data-attr-value]",
        ".product-size [data-attr-value]",
        # Pedro Vietnam SFCC size swatches
        '.attribute-values--pwshoes .js-sizes[data-attr-value]',
        '.js-variant-attribute-size .js-sizes[data-attr-value]',
        'select[name*="size" i] option',
        'select[id*="size" i] option',
        "button[data-size]",
        "[data-size-value]",
    ]

    sizes = []
    for selector in selectors:
        for element in soup.select(selector):
            code = (
                element.get("data-attr-value")
                or element.get("data-size")
                or element.get("data-size-value")
                or element.get("value")
            )

            label = element.get_text(" ", strip=True)
            if not label:
                parent_link = element.find_parent("a", attrs={"aria-label": True})
                label = (
                    element.get("aria-label")
                    or (parent_link.get("aria-label") if parent_link else None)
                    or element.get("title")
                    or str(code or "")
                )

            if code and label and label.lower() not in {
                "select",
                "please select",
                "choose size",
            }:
                sizes.append({
                    "code": str(code).strip(),
                    "label": str(label).strip(),
                })

    unique = {}
    for size in sizes:
        unique.setdefault(size["code"], size)

    return list(unique.values())


def get_product_info(session, sku_or_url):
    product_url = normalize_product_url(sku_or_url)
    response = session.get(product_url, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    canonical = soup.select_one('link[rel="canonical"]')
    if canonical and canonical.get("href"):
        product_url = urljoin(response.url, canonical["href"])

    product_id = ""
    product_name = ""
    product_details_element = soup.select_one("[data-product-details]")

    if product_details_element:
        try:
            details = json.loads(
                product_details_element.get("data-product-details", "{}")
            )
            product_id = str(
                _first_value(details, ("id", "pid", "productId")) or ""
            )
            product_name = str(
                _first_value(details, ("productName", "name", "pageTitle")) or ""
            )
        except (json.JSONDecodeError, TypeError):
            pass

    if not product_id:
        product_id = (
            urlparse(product_url).path.rsplit("/", 1)[-1].removesuffix(".html")
        )

    if not product_name:
        title = soup.select_one("h1")
        product_name = title.get_text(" ", strip=True) if title else ""

    image_url = ""
    for selector, attr in (
        ('meta[property="og:image"]', "content"),
        ('meta[name="twitter:image"]', "content"),
        ('img[ fetchpriority="high"]', "src"),
        (".product-detail img", "src"),
    ):
        element = soup.select_one(selector)
        if element and element.get(attr):
            image_url = urljoin(product_url, element[attr])
            break

    variation_url = _find_variation_url(soup, product_url)
    sizes = _extract_sizes(soup)

    # Also inspect embedded JSON for size options if markup selectors did not match.
    if not sizes:
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                payload = json.loads(script.string or script.get_text())
            except (json.JSONDecodeError, TypeError):
                continue

            stack = [payload]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    name = str(node.get("name", ""))
                    value = _first_value(node, ("value", "sku", "size"))

                    if value and re.fullmatch(
                        r"(?:EU\s*)?\d{2}(?:\.\d)?",
                        name or str(value),
                        re.I,
                    ):
                        sizes.append({
                            "code": str(value),
                            "label": name or str(value),
                        })

                    stack.extend(node.values())

                elif isinstance(node, list):
                    stack.extend(node)

            if sizes:
                break

    # Determine the size query parameter name from the endpoint template.
    size_param = ""
    if variation_url:
        query = parse_qs(urlparse(variation_url).query)
        size_param = next(
            (
                key
                for key in query
                if key.lower().endswith("_size") or key.lower() == "size"
            ),
            "",
        )

    if not variation_url:
        raise ValueError(
            "Không tìm thấy Product-VariationCache URL trong HTML sản phẩm Pedro."
        )

    if not sizes:
        raise ValueError(
            "Không đọc được danh sách size từ trang sản phẩm Pedro."
        )

    if not size_param:
        raise ValueError(
            "Không xác định được query parameter size trong VariationCache URL."
        )

    return {
        "sku": product_id,
        "product_name": product_name,
        "product_url": product_url,
        "variation_url": variation_url,
        "size_param": size_param,
        "sizes": sizes,
        "image_url": image_url,
    }


def find_product_data(obj, expected_size=None, depth=0):
    """Find a variation object carrying availableToSell, preferring matching size."""
    if depth > 20 or not isinstance(obj, (dict, list)):
        return None

    if isinstance(obj, dict):
        availability = obj.get("availability")
        has_ats = (
            isinstance(availability, dict)
            and "availableToSell" in availability
        )

        if has_ats and obj.get("id") and obj.get("id") != "undefined":
            if expected_size is None:
                return obj

            candidate_text = " ".join(
                str(obj.get(key, ""))
                for key in ("id", "size", "sizeValue", "variationId")
            )

            if str(expected_size) in candidate_text:
                return obj

            # Do not reject the object: many responses contain only one selected variation.
            return obj

        values = obj.values()

    else:
        values = obj

    for value in values:
        found = find_product_data(value, expected_size, depth + 1)
        if found is not None:
            return found

    return None


def get_ats(session, product_info, size):
    parsed = urlparse(product_info["variation_url"])
    params = parse_qs(parsed.query)
    params[product_info["size_param"]] = [str(size["code"])]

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

    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError(
            "Pedro VariationCache không trả về JSON hợp lệ."
        ) from exc

    product = find_product_data(
        payload,
        expected_size=size["code"],
    )

    if not product:
        raise ValueError(
            "Không tìm thấy variation có availableToSell trong response."
        )

    availability = product.get("availability") or {}
    ats_raw = availability.get("availableToSell")

    try:
        ats = int(float(ats_raw)) if ats_raw is not None else None
    except (TypeError, ValueError):
        ats = None

    if ats is None:
        status = "ERROR"
    elif ats > 0:
        status = "IN_STOCK"
    else:
        status = "NOT_AVAILABLE"

    return {
        "Product ID": product.get("id", ""),
        "SKU": product_info["sku"],
        "Size": size["label"],
        "ATS": ats,
        "Status": status,
        "Error": (
            ""
            if ats is not None
            else "availableToSell không hợp lệ hoặc bị thiếu"
        ),
    }
