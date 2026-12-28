import csv
import io
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook

import storage


def _decimal(value, default="0"):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, AttributeError):
        return Decimal(default)


def _read_rows(file_name, content):
    if file_name.lower().endswith(".csv"):
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("The CSV file has no header row.")
        return reader.fieldnames, list(reader)

    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    try:
        headers = [str(value).strip() if value is not None else "" for value in next(rows)]
    except StopIteration:
        raise ValueError("The XLSX file is empty.")
    if not headers:
        raise ValueError("The XLSX file has no header row.")
    return headers, [
        dict(zip(headers, values))
        for values in rows
        if any(value is not None for value in values)
    ]


def import_report(file_name, content):
    headers, source_rows = _read_rows(file_name, content)
    normalized_headers = {header.lower().strip().replace(" ", "_"): header for header in headers}

    missing = [name for name in ("date", "qty") if name not in normalized_headers]
    if "sku" not in normalized_headers and not any(
        name in normalized_headers for name in ("blinkit_id", "item_id", "product_id")
    ):
        missing.append("sku or Blinkit ID")
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}.")

    products = storage.list_products()
    products_by_blinkit_id = {
        str(product["blinkit_id"]): product
        for product in products
        if product.get("blinkit_id")
    }
    products_by_sku = {str(product["sku"]): product for product in products}

    imported_rows = []
    rows_rejected = 0

    for source in source_rows:
        def value(*names):
            for name in names:
                key = normalized_headers.get(name)
                if key is not None:
                    return source.get(key)
            return None

        date_value = value("date", "order_date")
        sku_value = value("sku", "product_sku")
        blinkit_id = value("blinkit_id", "item_id", "product_id")
        qty = value("qty", "quantity")

        product = None
        if blinkit_id is not None:
            product = products_by_blinkit_id.get(str(blinkit_id).strip())
        if product is None and sku_value is not None:
            product = products_by_sku.get(str(sku_value).strip())
        if product is None or date_value is None or qty is None:
            rows_rejected += 1
            continue

        try:
            quantity = int(str(qty).strip())
            date_text = str(date_value).strip()
            unit_price = _decimal(value("unit_price", "price", "sale_price"), product["price"])
        except (ValueError, KeyError):
            rows_rejected += 1
            continue
        if quantity == 0:
            rows_rejected += 1
            continue

        imported_rows.append({
            "sale_id": str(value("sale_id", "order_id") or ""),
            "date": date_text,
            "channel": "blinkit",
            "sku": str(product["sku"]),
            "qty": quantity,
            "unit_price": unit_price,
            "discount": _decimal(value("discount"), "0"),
            "unit_cost": Decimal(str(product["cost"])),
            "city": str(value("city") or ""),
        })

    if not imported_rows and source_rows:
        raise ValueError("No valid Blinkit rows could be imported.")

    added = storage.add_imported_sales(imported_rows, file_name, rows_rejected)
    return {
        "rows_added": added,
        "rows_rejected": rows_rejected,
        "rows_read": len(source_rows),
    }
