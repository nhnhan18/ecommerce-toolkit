"""Pedro Vietnam stock checker scraper.

Tách riêng khỏi module CKVN. Dữ liệu tồn theo size lấy từ
Product-VariationCache -> product.availability.availableToSell.

Quy ước SKU Pedro: <stylecode>_<colour>-VN (ví dụ PW1-66380054_LTGOLD-VN).
Mở /vn/<sku>.html sẽ tự điều hướng sang women/men và đã chọn sẵn màu.
Response VariationCache trả về product.id dạng <stylecode>_<colour>_<size>-VN
(ví dụ PW1-66380054_LTGOLD_37-VN) nên dùng để kiểm tra đúng màu / đúng size.
"""

import json
import re
from collections import Counter
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from .stock_utils import build_ats_row, parse_ats

BASE_URL = "https://www.pedroshoes.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/json,*/*",
    "X-Requested-With": "XMLHttpRequest",
}

# Nhãn size trên web có thể kèm "- Không có sẵn" khi size hết hàng.
_SIZE_UNAVAILABLE_RE = re.compile(
    r"\s*[-–]?\s*(?:Không có sẵn|Out of stock|Unavailable).*$",
    re.IGNORECASE,
)


def create_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------
def normalize_product_url(value):
    """Accept a Pedro product URL or a product SKU/path.

    SKU -> https://www.pedroshoes.com/vn/<sku>.html
    (website tự điều hướng sang /vn/women/ hoặc /vn/men/ ...)
    """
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
    return f"{BASE_URL}/vn/{value}.html"


def _group_id_from_url(url):
    """Last path segment without .html, e.g. PW1-66380054_LTGOLD-VN."""
    return urlparse(url).path.rsplit("/", 1)[-1].removesuffix(".html")


def _first_value(obj, keys):
    if not isinstance(obj, dict):
        return None
    for key in keys:
        value = obj.get(key)
        if value not in (None, ""):
            return value
    return None


# ---------------------------------------------------------------------------
# Query-parameter helpers
# ---------------------------------------------------------------------------
def _find_param(query, name):
    """Find a query key such as dwvar_<master>__<colour>-VN_size for name='size'."""
    name = name.lower()
    return next(
        (
            key
            for key in query
            if key.lower() == name or key.lower().endswith("_" + name)
        ),
        "",
    )


def _colour_of(query):
    key = _find_param(query, "color")
    values = query.get(key) if key else None
    return values[0] if values else ""


# ---------------------------------------------------------------------------
# Variation URL discovery
# ---------------------------------------------------------------------------
def _find_variation_urls(soup, page_url):
    """Collect every Product-VariationCache URL exposed in the PDP markup."""
    candidates = []
    for element in soup.find_all(True):
        for attr in ("data-url", "href", "action", "data-href"):
            value = element.get(attr)
            if value and "Product-VariationCache" in value:
                candidates.append(value)

    if not candidates:
        # Some templates keep the action URL in inline scripts or JSON attributes.
        html = str(soup)
        pattern = (
            r"(?:https?:)?//[^\"'\s<>]*Product-VariationCache[^\"'\s<>]*"
            r"|/[^\"'\s<>]*Product-VariationCache[^\"'\s<>]*"
        )
        candidates.extend(match.group(0) for match in re.finditer(pattern, html))

    urls = []
    for candidate in candidates:
        url = urljoin(
            page_url,
            candidate.replace("\\u0026", "&").replace("&amp;", "&"),
        )
        if url not in urls:
            urls.append(url)
    return urls


def _pick_variation_url(urls, group_id):
    """Pick the VariationCache URL that belongs to the SKU's own colour.

    The PDP exposes several VariationCache URLs: size swatches (current colour)
    but also colour swatches that point to OTHER colours (different pid /
    colour code). Taking "the first URL with a size parameter" can therefore
    land on another colour. So:
      1. keep URLs that carry a size parameter,
      2. keep URLs whose pid equals the SKU's own group id,
      3. among those, take the dominant colour code (size swatches all share
         the current colour, so they outnumber stray colour swatches).
    """
    if not urls:
        return ""

    parsed = [(url, parse_qs(urlparse(url).query)) for url in urls]

    pool = [(u, q) for u, q in parsed if _find_param(q, "size")] or parsed

    if group_id:
        same_group = [
            (u, q) for u, q in pool if group_id in q.get("pid", [])
        ]
        pool = same_group or pool

    colour_counts = Counter(_colour_of(q) for _, q in pool)
    dominant = colour_counts.most_common(1)[0][0]

    for url, query in pool:
        if _colour_of(query) == dominant:
            return url
    return pool[0][0]


# ---------------------------------------------------------------------------
# Size discovery
# ---------------------------------------------------------------------------
def _clean_size_label(label):
    """Remove the '- Không có sẵn' suffix. Returns (clean_label, was_unavailable)."""
    label = " ".join(str(label or "").split())
    cleaned = _SIZE_UNAVAILABLE_RE.sub("", label).strip()
    return cleaned, cleaned != label


_HTML_TAG_RE = re.compile(r"<[^>]*>")


def _clean_selected_size(value):
    """selectedAttributes.size can carry HTML for unavailable sizes, e.g.
    '41  <span class = variable-property_unavailable ">- Không có sẵn</span>"'.
    Return just the size label ('41')."""
    text = _HTML_TAG_RE.sub(" ", str(value))
    cleaned, _ = _clean_size_label(text)
    return cleaned


def _extract_sizes(soup):
    """Extract unique size code/label pairs from common SFCC size controls."""
    selectors = [
        '[data-attr-value][data-attr="size"]',
        '[data-attr-value][data-attribute="size"]',
        ".size-selector [data-attr-value]",
        ".size-attribute [data-attr-value]",
        ".product-size [data-attr-value]",
        # Pedro Vietnam SFCC size swatches
        ".attribute-values--pwshoes .js-sizes[data-attr-value]",
        ".js-variant-attribute-size .js-sizes[data-attr-value]",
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

            label, site_unavailable = _clean_size_label(label)

            if code and label and label.lower() not in {
                "select",
                "please select",
                "choose size",
            }:
                sizes.append({
                    "code": str(code).strip(),
                    "label": label,
                    "site_unavailable": site_unavailable,
                })

    unique = {}
    for size in sizes:
        unique.setdefault(size["code"], size)

    return list(unique.values())


# ---------------------------------------------------------------------------
# Product info
# ---------------------------------------------------------------------------
def get_product_info(session, sku_or_url):
    product_url = normalize_product_url(sku_or_url)
    response = session.get(product_url, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    # SKU group id (stylecode_colour-VN) comes from the URL we were redirected to.
    group_id = _group_id_from_url(response.url)

    canonical = soup.select_one('link[rel="canonical"]')
    if canonical and canonical.get("href"):
        product_url = urljoin(response.url, canonical["href"])
    else:
        product_url = response.url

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

    # Without the SKU group id we cannot verify colour/size of the response,
    # so treat it as "not a product page" instead of reporting unverified ATS.
    if not group_id:
        raise ValueError(
            "Không xác định được SKU từ URL sản phẩm Pedro "
            f"(URL sau điều hướng: {response.url})."
        )
    sku = group_id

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

    variation_url = _pick_variation_url(
        _find_variation_urls(soup, product_url),
        group_id,
    )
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
                            "site_unavailable": False,
                        })

                    stack.extend(node.values())

                elif isinstance(node, list):
                    stack.extend(node)

            if sizes:
                break

    # Determine the size query parameter name from the endpoint template.
    size_param = ""
    if variation_url:
        size_param = _find_param(parse_qs(urlparse(variation_url).query), "size")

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
        "sku": sku,
        "group_id": group_id,
        "product_name": product_name,
        "product_url": product_url,
        "variation_url": variation_url,
        "size_param": size_param,
        "sizes": sizes,
        "image_url": image_url,
    }


# ---------------------------------------------------------------------------
# VariationCache response handling
# ---------------------------------------------------------------------------
def _search_product(obj, depth=0):
    """Fallback: find any object carrying availability.availableToSell."""
    if depth > 20 or not isinstance(obj, (dict, list)):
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
        values = obj.values()
    else:
        values = obj

    for value in values:
        found = _search_product(value, depth + 1)
        if found is not None:
            return found
    return None


def find_product_data(payload):
    """Return the variation object. Pedro responses keep it at payload['product']."""
    if isinstance(payload, dict):
        product = payload.get("product")
        if isinstance(product, dict) and product.get("id"):
            return product
    return _search_product(payload)


def _variation_mismatch(product, product_info, size):
    """Return an error message when the response is NOT the requested SKU/size.

    Expected: product.id == <stylecode>_<colour>_<size>-VN and
    product.selectedAttributes.size == requested size label.
    Returns "" when the variation matches.
    """
    pid = str(product.get("id") or "")
    group_id = product_info.get("group_id") or ""
    label = str(size["label"]).strip()

    base, dash, tail = group_id.rpartition("-")
    if dash and len(tail) == 2 and tail.isalpha():
        prefix_base, market = base, f"-{tail}"
    else:
        prefix_base, market = group_id, ""

    if group_id:
        expected_prefix = f"{prefix_base}_"
        if not pid.lower().startswith(expected_prefix.lower()):
            return (
                f"Variation trả về không khớp SKU: nhận '{pid or '(trống)'}', "
                f"cần bắt đầu bằng '{expected_prefix}'."
            )

    selected_size = (product.get("selectedAttributes") or {}).get("size")
    if selected_size is not None:
        shown_size = _clean_selected_size(selected_size)
        if shown_size != label:
            return (
                f"Variation trả về size '{shown_size}', "
                f"cần size '{label}'."
            )
    elif group_id:
        expected_id = f"{prefix_base}_{label}{market}"
        if pid.lower() != expected_id.lower():
            return (
                f"Variation trả về '{pid}', cần '{expected_id}' "
                "(không có selectedAttributes.size để đối chiếu)."
            )

    return ""


def _site_status(product):
    """Availability text shown by the website (informational only)."""
    availability = product.get("availability") or {}
    messages = availability.get("messages")
    if isinstance(messages, list) and messages:
        return "; ".join(str(message) for message in messages)

    badge = product.get("availabilityBadge") or {}
    return str(
        badge.get("avaliabilityText") or badge.get("availabilityText") or ""
    )


def get_ats(session, product_info, size):
    parsed = urlparse(product_info["variation_url"])
    params = parse_qs(parsed.query)
    params[product_info["size_param"]] = [str(size["code"])]

    # Always request the SKU's own variation group (not a neighbouring colour).
    if product_info.get("group_id") and "pid" in params:
        params["pid"] = [product_info["group_id"]]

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

    sku = product_info["sku"]
    label = size["label"]

    product = find_product_data(payload)
    if not product:
        return build_ats_row(
            "", sku, label, None,
            error="Không tìm thấy object product trong response.",
        )

    product_id = product.get("id", "")
    site_status = _site_status(product)

    mismatch = _variation_mismatch(product, product_info, size)
    if mismatch:
        # Wrong variation: never report its ATS.
        return build_ats_row(
            product_id, sku, label, None,
            site_status=site_status,
            error=mismatch,
        )

    ats_raw = (product.get("availability") or {}).get("availableToSell")

    error = ""
    if parse_ats(ats_raw) is None:
        # Show what the site actually returned so the cause is visible in Excel.
        raw_availability = json.dumps(
            product.get("availability"), ensure_ascii=False
        )
        error = (
            "availableToSell không hợp lệ hoặc bị thiếu. "
            f"availability={raw_availability[:200]}"
        )
        if size.get("site_unavailable"):
            error += " (web đánh dấu size này 'Không có sẵn')"

    return build_ats_row(
        product_id, sku, label, ats_raw,
        site_status=site_status,
        error=error,
    )
