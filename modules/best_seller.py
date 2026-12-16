"""Best Seller processing helpers for E-commerce Toolkit.

Đọc MEOS và Inventory theo tên cột thực tế; không tự loại đơn hủy/hoàn trả.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import pandas as pd

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
CATEGORY_FILE = CONFIG_DIR / "CATECODE CK.xlsx"

CATEGORY_FALLBACK = {
    "CK1": "Shoes", "CK2": "Bag", "CK3": "Acc", "CK6": "Slg",
    "CK9": "Acc", "CK10": "Acc", "CK17": "Gift",
}


def _norm(value):
    if pd.isna(value):
        return ""
    return re.sub(r"[^a-z0-9]+", "", str(value).strip().lower())


def _find_column(df, aliases):
    lookup = {_norm(c): c for c in df.columns}
    for alias in aliases:
        found = lookup.get(_norm(alias))
        if found is not None:
            return found
    return None


def read_meos(uploaded_file):
    """Đọc sheet net nếu có; nếu không, đọc sheet đầu tiên của workbook."""
    raw = uploaded_file.getvalue()
    excel = pd.ExcelFile(io.BytesIO(raw))
    sheet = next((s for s in excel.sheet_names if s.strip().lower() == "net"), excel.sheet_names[0])
    df = pd.read_excel(io.BytesIO(raw), sheet_name=sheet)
    df.columns = [str(c).strip() for c in df.columns]
    return df, sheet


def read_inventory(uploaded_file):
    raw = uploaded_file.getvalue()
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", low_memory=False)
        except UnicodeDecodeError:
            df = pd.read_csv(io.BytesIO(raw), encoding="latin-1", low_memory=False)
    else:
        df = pd.read_excel(io.BytesIO(raw))
    df.columns = [str(c).strip() for c in df.columns]
    return df


def load_category_mapping(uploaded_override=None):
    source = uploaded_override
    if source is not None:
        raw = io.BytesIO(source.getvalue())
        preview = pd.read_excel(raw, header=None, nrows=3)
        first = [str(v).strip().lower() for v in preview.iloc[0].tolist()[:2]]
        has_header = any(v in {"cate", "category", "cate code", "category code", "code", "prefix"} for v in first)
        raw.seek(0)
        df = pd.read_excel(raw, header=0 if has_header else None)
    elif CATEGORY_FILE.exists():
        # CATECODE CK.xlsx hiện là file không có header; đọc nguyên dòng đầu tiên.
        df = pd.read_excel(CATEGORY_FILE, header=None)
    else:
        return CATEGORY_FALLBACK.copy(), "Built-in fallback (limited)"

    df.columns = [str(c).strip() for c in df.columns]
    code_col = _find_column(df, ["Cate Code", "Category Code", "Code", "Prefix", "Style Prefix"])
    cate_col = _find_column(df, ["Cate", "Category", "Category Name", "Description"])
    if code_col is None or cate_col is None:
        if len(df.columns) < 2:
            raise ValueError("Category Mapping cần tối thiểu 2 cột: mã và category.")
        code_col, cate_col = df.columns[:2]

    mapping = {}
    for _, row in df[[code_col, cate_col]].dropna().iterrows():
        code, cate = str(row[code_col]).strip().upper(), str(row[cate_col]).strip()
        if code and cate:
            mapping[code] = cate.title()
    if not mapping:
        raise ValueError("Không tìm thấy dòng mapping hợp lệ trong Category Mapping.")
    return mapping, "Uploaded reference" if uploaded_override is not None else CATEGORY_FILE.name


def read_colour_convert(uploaded_file):
    """Đọc bảng màu mới nhất từ sheet Color; không lưu cache hoặc mapping cố định."""
    if uploaded_file is None:
        raise ValueError("Vui lòng upload Colour Convert.")
    raw = io.BytesIO(uploaded_file.getvalue())
    excel = pd.ExcelFile(raw)
    sheet = next((s for s in excel.sheet_names if _norm(s) == "color"), None)
    if sheet is None:
        raise ValueError("Colour Convert không có sheet 'Color'.")
    df = pd.read_excel(io.BytesIO(uploaded_file.getvalue()), sheet_name=sheet)
    df.columns = [str(c).strip() for c in df.columns]
    required = ["Color", "Color_Short", "Color_Code", "Color SAP", "Color_Long", "Launch", "Batch color"]
    missing = [name for name in required if _find_column(df, [name]) is None]
    if missing:
        raise ValueError("Sheet Color thiếu cột: " + ", ".join(missing))
    rename = { _find_column(df, [name]): name for name in required }
    df = df.rename(columns=rename)
    df = df.dropna(subset=["Color", "Color_Short"])
    df["Color_Short"] = df["Color_Short"].astype(str).str.strip().str.upper()
    df["Color_Code"] = df["Color_Code"].astype("string").str.strip()
    df["Launch"] = df["Launch"].astype("string").str.strip()
    return df.reset_index(drop=True), sheet


def _style_prefix(style):
    match = re.match(r"^([A-Z]+\d+)", str(style).strip().upper())
    return match.group(1) if match else ""


def _pick_meos_columns(df):
    style_col = _find_column(df, ["Style code", "Style Code", "Article", "Style"])
    qty_col = _find_column(df, ["Số lượng sản phẩm", "So luong san pham", "Quantity", "Qty"])
    # Ưu tiên DOANH THU; nếu không có thì dùng Doanh Số.
    revenue_col = _find_column(df, ["DOANH THU", "Revenue", "Net Sales", "Total Sales"])
    if revenue_col is None:
        revenue_col = _find_column(df, ["Doanh Số", "Sales"])
    if style_col is None or qty_col is None:
        raise ValueError("MEOS thiếu cột Style code hoặc Số lượng sản phẩm.")
    return style_col, qty_col, revenue_col


def build_sales_pivot(meos_df, category_mapping, include_revenue=True,
                      exclude_cancelled=False, exclude_returns=False):
    style_col, qty_col, revenue_col = _pick_meos_columns(meos_df)
    work = pd.DataFrame({
        "Style Code": meos_df[style_col].astype("string").str.strip(),
        "Total Qty": pd.to_numeric(meos_df[qty_col], errors="coerce").fillna(0),
    })
    if include_revenue and revenue_col:
        work["Total Revenue"] = pd.to_numeric(meos_df[revenue_col], errors="coerce").fillna(0)

    if exclude_cancelled:
        status_col = _find_column(meos_df, ["Trạng thái POS", "POS Status", "Order Status"])
        if status_col:
            cancelled = meos_df[status_col].astype("string").str.contains("hủy|huy|cancel", case=False, na=False)
            work = work.loc[~cancelled].copy()

    if exclude_returns:
        return_col = _find_column(meos_df, ["Sản phẩm hoàn trả", "Returned Product", "Return"])
        if return_col:
            returned = meos_df[return_col].notna() & meos_df[return_col].astype("string").str.strip().ne("")
            work = work.loc[~returned].copy()

    work = work[work["Style Code"].notna() & work["Style Code"].ne("")]
    work["Cate"] = work["Style Code"].map(
        lambda s: category_mapping.get(_style_prefix(s), "Unmapped")
    )
    metrics = {"Total Qty": "sum"}
    if "Total Revenue" in work.columns:
        metrics["Total Revenue"] = "sum"
    result = work.groupby(["Cate", "Style Code"], as_index=False, dropna=False).agg(metrics)
    return result.sort_values(
        ["Cate", "Total Qty", "Style Code"], ascending=[True, False, True]
    ).reset_index(drop=True)


def _style_from_vg(value):
    if pd.isna(value):
        return ""
    text = str(value).strip().upper()
    if not text:
        return ""
    return text.split("_", 1)[0].removesuffix("-VN")


def build_inventory_mapping(sales_df, inventory_df):
    required = ["SKU", "ATS", "SKU_VG"]
    missing = [c for c in required if _find_column(inventory_df, [c]) is None]
    if missing:
        raise ValueError("Inventory thiếu cột bắt buộc: " + ", ".join(missing))

    sku_col, ats_col, vg_col = [_find_column(inventory_df, [c]) for c in required]
    inv = inventory_df.copy()
    inv["SKU_VG"] = inv[vg_col].fillna("").astype(str).str.strip()
    inv["ATS"] = pd.to_numeric(inv[ats_col], errors="coerce").fillna(0)
    inv["Style Code"] = inv["SKU_VG"].map(_style_from_vg)
    inv = inv[inv["SKU_VG"].ne("")]
    grouped = inv.groupby(["Style Code", "SKU_VG"], as_index=False).agg(Stock=("ATS", "sum"))

    cols = ["Cate", "Style Code", "Total Qty"]
    if "Total Revenue" in sales_df.columns:
        cols.append("Total Revenue")
    base = sales_df[cols].drop_duplicates("Style Code")
    result = grouped.merge(base, on="Style Code", how="inner")
    ordered = ["Cate", "Style Code", "Total Qty", "SKU_VG", "Stock"]
    if "Total Revenue" in result.columns:
        ordered.append("Total Revenue")
    return result[ordered].sort_values(
        ["Cate", "Total Qty", "Style Code", "SKU_VG"],
        ascending=[True, False, True, True]
    ).reset_index(drop=True)


def dataframe_to_excel(df, sheet_name="Data"):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name[:31])
        ws = writer.sheets[sheet_name[:31]]
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cells in ws.columns:
            letter = cells[0].column_letter
            max_len = max((len(str(cell.value or "")) for cell in cells), default=10)
            ws.column_dimensions[letter].width = min(max(max_len + 2, 12), 42)
    output.seek(0)
    return output.getvalue()


def read_onsite_schedule(uploaded_file):
    """Đọc sheet CK và giữ bản ghi mới nhất theo Stylecode + Color_STD."""
    raw = io.BytesIO(uploaded_file.getvalue())
    excel = pd.ExcelFile(raw)
    sheet = next((s for s in excel.sheet_names if _norm(s) == "ck"), excel.sheet_names[0])
    df = pd.read_excel(io.BytesIO(uploaded_file.getvalue()), sheet_name=sheet)
    df.columns = [str(c).strip() for c in df.columns]
    style = _find_column(df, ["Stylecode", "Style Code", "Article"])
    color = _find_column(df, ["Color_STD", "Color Short", "Color"])
    year = _find_column(df, ["Year"])
    week = _find_column(df, ["Week"])
    if not all([style, color, year, week]):
        raise ValueError("Onsite Schedule cần có Stylecode, Color_STD, Year và Week.")
    df["_style"] = df[style].astype("string").str.strip().str.upper()
    df["_color"] = df[color].astype("string").str.strip().str.upper()
    df["_year"] = pd.to_numeric(df[year], errors="coerce").fillna(0)
    df["_week"] = pd.to_numeric(df[week], errors="coerce").fillna(0)
    df = df.sort_values(["_year", "_week"]).drop_duplicates(["_style", "_color"], keep="last")
    type_col = _find_column(df, ["Type"])
    season_col = _find_column(df, ["Season", "Launch"])
    result = df[["_style", "_color"]].copy()
    result["Type"] = df[type_col].fillna("").astype(str).str.strip() if type_col else ""
    result["Launch"] = df[season_col].fillna("").astype(str).str.strip() if season_col else ""
    return result, sheet


def build_output3_data(sales_df, inventory_df, colour_df, onsite_df, fx_rate=19600):
    """Gộp dữ liệu thành một dòng cho mỗi Article; Color giữ thứ tự theo Inventory."""
    inv = inventory_df.copy()
    vg_col = _find_column(inv, ["SKU_VG"])
    ats_col = _find_column(inv, ["ATS"])
    if vg_col is None or ats_col is None:
        missing = []
        if vg_col is None:
            missing.append("SKU_VG")
        if ats_col is None:
            missing.append("ATS")
        raise ValueError("Inventory Mapping thiếu cột: " + ", ".join(missing) + ".")

    inv["_vg"] = inv[vg_col].fillna("").astype(str).str.strip().str.upper()
    inv["_style"] = inv["_vg"].map(_style_from_vg)
    inv["_color_code"] = inv["_vg"].str.split("_").str[-1].str.replace("-VN", "", regex=False)
    inv["_ats"] = pd.to_numeric(inv[ats_col], errors="coerce").fillna(0)
    inv = inv[inv["_vg"].ne("")].copy()
    inv["_source_order"] = range(len(inv))
    stocks = inv.groupby(["_style", "_color_code"], as_index=False, sort=False).agg(
        Stock=("_ats", "sum"), _source_order=("_source_order", "min")
    ).sort_values("_source_order")

    sales_cols = ["Style Code", "Cate", "Total Qty"]
    if "Total Revenue" in sales_df.columns:
        sales_cols.append("Total Revenue")
    sales = sales_df[sales_cols].copy()
    sales["Style Code"] = sales["Style Code"].astype(str).str.strip().str.upper()
    sales["Sales"] = (
        pd.to_numeric(sales["Total Revenue"], errors="coerce").fillna(0) / float(fx_rate)
        if "Total Revenue" in sales.columns else 0.0
    )
    sales = sales.rename(columns={"Style Code": "_style", "Total Qty": "Qty"})
    sales = sales.drop(columns=["Total Revenue"], errors="ignore")

    colors = colour_df.copy()
    colors["_color_code"] = colors["Color_Code"].fillna("").astype(str).str.strip().str.upper()
    colors["_color_name"] = colors["Color_Long"].fillna("").astype(str).str.strip()
    colors["_color_short"] = colors["Color_Short"].fillna("").astype(str).str.strip().str.upper()
    colors["_color_display"] = colors["Color"].fillna("").astype(str).str.strip()
    color_map = {}
    for _, color_row in colors.iterrows():
        code = color_row["_color_code"]
        if code:
            color_map[code] = {
                "name": color_row["_color_name"] or color_row["_color_display"] or color_row["_color_short"] or code,
                "code": code,
                "short": color_row["_color_short"],
            }

    stocks["_color_name"] = stocks["_color_code"].map(
        lambda code: color_map.get(str(code).upper(), {}).get("name", str(code))
    )
    stocks["_image_code"] = stocks["_color_code"].map(
        lambda code: color_map.get(str(code).upper(), {}).get("code", str(code))
    )
    stocks["_color_short"] = stocks["_color_code"].map(
        lambda code: color_map.get(str(code).upper(), {}).get("short", "")
    )
    onsite = onsite_df.copy()
    onsite["_color"] = onsite["_color"].astype(str).str.strip().str.upper()
    stocks["_color_name_key"] = stocks["_color_name"].astype(str).str.strip().str.upper()
    stocks["_color_short_key"] = stocks["_color_short"].astype(str).str.strip().str.upper()
    detail = stocks.merge(
        onsite, left_on=["_style", "_color_name_key"], right_on=["_style", "_color"], how="left"
    )
    missing_launch = detail["Launch"].isna() | detail["Launch"].astype(str).str.strip().eq("")
    if missing_launch.any():
        fallback = detail.loc[missing_launch, ["_style", "_color_short_key"]].merge(
            onsite, left_on=["_style", "_color_short_key"], right_on=["_style", "_color"], how="left"
        )
        for idx, (_, fallback_row) in zip(detail.index[missing_launch], fallback.iterrows()):
            detail.at[idx, "Launch"] = fallback_row.get("Launch", "")
            detail.at[idx, "Type"] = fallback_row.get("Type", "")

    detail = detail.merge(sales, on="_style", how="inner")
    detail["Color"] = detail["_color_name"]
    detail["Article"] = detail["_style"]
    detail["Sales"] = pd.to_numeric(detail["Sales"], errors="coerce").fillna(0)
    detail["Qty"] = pd.to_numeric(detail["Qty"], errors="coerce").fillna(0)
    detail["ASP"] = detail.apply(lambda row: row["Sales"] / row["Qty"] if row["Qty"] else 0, axis=1)

    rows = []
    for article, group in detail.groupby("Article", sort=False):
        group = group.drop_duplicates("_color_code", keep="first").sort_values("_source_order")
        color_items = [{
            "name": str(item["Color"]),
            "code": str(item["_image_code"]),
            "launch": str(item.get("Launch", "") or "").strip(),
            "type": str(item.get("Type", "") or "").strip(),
        } for _, item in group.iterrows()]
        first = group.iloc[0]
        rows.append({
            "Article": article,
            "Color": "\n".join(item["name"] for item in color_items),
            "Type": next((item["type"] for item in color_items if item["type"]), ""),
            "Category": str(first["Cate"]),
            "Launch": "\n".join(dict.fromkeys(item["launch"] for item in color_items if item["launch"])),
            "Sales": float(first["Sales"]),
            "Qty": int(round(float(first["Qty"]))),
            "ASP": float(first["ASP"]),
            "_color_items": color_items,
        })
    result = pd.DataFrame(rows)
    if not result.empty:
        result = result.sort_values(["Category", "Sales", "Qty"], ascending=[True, False, False]).reset_index(drop=True)
    return result


def _template_special_cases(ws):
    cases = {}
    headers = [str(c.value or "").strip() for c in ws[1]]
    if not headers or not any(headers):
        headers = ["Article", "Color", "Launch", "FullImageURL"]
        start = 2
        cols = {name: i + 1 for i, name in enumerate(headers)}
    else:
        cols = {name: i + 1 for i, name in enumerate(headers)}
        start = 2
    required = ["Article", "Color", "Launch", "FullImageURL"]
    if not all(k in cols for k in required):
        return cases
    for row in ws.iter_rows(min_row=start, values_only=True):
        vals = {k: row[cols[k]-1] if len(row) >= cols[k] else None for k in required}
        if all(vals.values()):
            cases[tuple(str(vals[k]).strip().casefold() for k in required[:3])] = str(vals["FullImageURL"]).strip()
    return cases


def generate_best_seller_workbook(template_file, output_df, top_n=10, fx_rate=19600,
                                  base_url="https://www.charleskeith.vn/dw/image/v2/BCWJ_PRD/on/demandware.static/-/Sites-vn-products/default/dwab8c736f/images/hi-res/"):
    """Tạo workbook 4 sheet; một dòng mỗi Article, màu và ảnh theo cùng thứ tự."""
    from copy import copy
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Border, Side
    from openpyxl.drawing.image import Image as XLImage
    import requests

    raw = template_file.getvalue() if hasattr(template_file, "getvalue") else template_file.read()
    wb = load_workbook(io.BytesIO(raw))
    special = _template_special_cases(wb["SpecialCases"]) if "SpecialCases" in wb.sheetnames else {}

    # Chỉ giữ 4 sheet báo cáo; sheet tham chiếu chỉ dùng nội bộ để tra cứu.
    for sheet_name in list(wb.sheetnames):
        if sheet_name not in {"Bag", "Shoes", "Slg", "Overall"}:
            del wb[sheet_name]

    category_sheets = {"Bag": "Bag", "Shoes": "Shoes", "Slg": "Slg"}
    frames = {name: output_df[output_df["Category"].astype(str).str.casefold() == cate.casefold()].copy()
              for name, cate in category_sheets.items()}
    frames["Overall"] = output_df.copy()

    thin_grey = Side(style="thin", color="B7B7B7")
    full_border = Border(left=thin_grey, right=thin_grey, top=thin_grey, bottom=thin_grey)
    image_columns = list(range(4, 12))  # D:K, giữ thứ tự tương ứng với Color ở cột M.

    for sheet_name, frame in frames.items():
        ws = wb[sheet_name]
        # Xóa dữ liệu và ảnh mẫu cũ, giữ nguyên header và style của template.
        for row in ws.iter_rows(min_row=3, max_row=max(ws.max_row, 12), min_col=2, max_col=19):
            for cell in row:
                cell.value = None
                cell.hyperlink = None
        ws._images = []

        frame = frame.sort_values(["Sales", "Qty"], ascending=[False, False])
        if top_n and int(top_n) > 0:
            frame = frame.head(int(top_n))
        frame = frame.reset_index(drop=True)

        # Mở rộng style từ dòng mẫu đầu tiên cho đủ số dòng cần ghi.
        for i in range(len(frame)):
            excel_row = i + 3
            if excel_row > ws.max_row:
                ws.insert_rows(excel_row)
            for col in range(2, 20):
                source = ws.cell(3, col)
                target = ws.cell(excel_row, col)
                if excel_row != 3:
                    if source.has_style:
                        target._style = copy(source._style)
                    if source.number_format:
                        target.number_format = source.number_format
                target.border = copy(full_border)
            ws.row_dimensions[excel_row].height = 100

        for i, row in frame.iterrows():
            r = i + 3
            ws.cell(r, 2, f'=IF(Q{r}="","",RANK(Q{r},$Q$3:$Q${max(3, len(frame)+2)},0))')
            ws.cell(r, 3, f'=IF(R{r}="","",RANK(R{r},$R$3:$R${max(3, len(frame)+2)},0))')
            ws.cell(r, 12, row["Article"])
            ws.cell(r, 13, row["Color"])
            ws.cell(r, 14, row.get("Type", ""))
            ws.cell(r, 15, row["Category"])
            ws.cell(r, 16, row.get("Launch", ""))
            ws.cell(r, 17, float(row["Sales"]))
            ws.cell(r, 18, int(row["Qty"]))
            ws.cell(r, 19, f'=IFERROR(Q{r}/R{r},0)')
            for col in range(2, 20):
                ws.cell(r, col).border = copy(full_border)
                ws.cell(r, col).alignment = Alignment(vertical="center", wrap_text=True)

            color_items = row.get("_color_items", []) or []
            article = str(row["Article"]).strip()
            # Mỗi màu dùng đúng vị trí ảnh tương ứng; tối đa 7 ảnh trên một hàng theo layout D:J.
            for image_index, color_item in enumerate(color_items):
                if image_index >= len(image_columns):
                    break
                color_name = str(color_item.get("name", "")).strip()
                launch = str(color_item.get("launch", "")).strip()
                key = (article.casefold(), color_name.casefold(), launch.casefold())
                image_url = special.get(key, "")
                if not image_url and launch and color_item.get("code"):
                    # URL chuẩn được dùng làm fallback; SpecialCases luôn được ưu tiên.
                    launch_text = launch.strip().upper()
                    launch_match = re.fullmatch(r"L(\d)(\d{2})", launch_text)
                    if launch_match:
                        launch_code = f"L{launch_match.group(1)}"
                        launch_year = str(2000 + int(launch_match.group(2)))
                        image_url = f"{base_url}{launch_year}-{launch_code}-{article}-{color_item['code']}-1.jpg"
                    else:
                        image_url = ""
                if not image_url:
                    continue
                cell = ws.cell(r, image_columns[image_index])
                cell.hyperlink = image_url
                cell.style = "Hyperlink"
                try:
                    response = requests.get(image_url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
                    response.raise_for_status()
                    image = XLImage(io.BytesIO(response.content))
                    image.width = 72
                    image.height = 92
                    ws.add_image(image, cell.coordinate)
                    cell.value = None
                except Exception:
                    cell.value = "Open image"
            # Đảm bảo các ảnh nằm đúng thứ tự màu; danh sách màu luôn đầy đủ ở cột M.
            ws.cell(r, 13).alignment = Alignment(wrap_text=True, vertical="center")
            ws.cell(r, 16).alignment = Alignment(wrap_text=True, vertical="center")

        # Xóa các dòng mẫu thừa sau dòng cuối cùng; không ảnh hưởng header.
        last_row = len(frame) + 2
        if ws.max_row > max(last_row, 2):
            ws.delete_rows(max(last_row, 2) + 1, ws.max_row - max(last_row, 2))
        ws.freeze_panes = "B3"
        ws.auto_filter.ref = f"B2:S{max(last_row, 2)}"

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()
