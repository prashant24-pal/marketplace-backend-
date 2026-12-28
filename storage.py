"""The only module that reads or writes data/sales.xlsx."""
import datetime as dt
import os
import shutil
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout
from openpyxl import Workbook, load_workbook

DATA_FILE = Path("C:\\Users\\pc\\Documents\\Marketplace_commerce\\marketplace\\Data\\sales_summary.xlsx").resolve().parent.parent / "data" / "sales.xlsx"

SHEETS = {
    "Products": ["sku", "name", "price", "cost", "blinkit_id"],
    "Sales": ["sale_id", "date", "channel", "sku", "qty",
              "unit_price", "discount", "unit_cost", "city"],
    "Imports": ["file_name", "uploaded_at", "rows_added", "rows_rejected"],
}
TEXT_COLUMNS = {"sku", "name", "blinkit_id", "sale_id", "channel", "city", "file_name"}


class StorageError(Exception):
    pass


class DuplicateError(Exception):
    pass


@contextmanager
def _locked():
    """Hold the lock around a whole read, change and write."""
    try:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(DATA_FILE) + ".lock", timeout=10):
            yield
    except Timeout:
        raise StorageError("The data file is busy. Try again in a moment.")
    except PermissionError:
        raise StorageError("Cannot access sales.xlsx. Close it in Excel and try again.")


def _open():
    if not DATA_FILE.exists():
        wb = Workbook()
        wb.remove(wb.active)
        for title, headers in SHEETS.items():
            wb.create_sheet(title).append(headers)
        return wb
    try:
        wb = load_workbook(DATA_FILE)
    except PermissionError:
        raise
    except Exception as exc:
        # Never replace an unreadable file with an empty one.
        raise StorageError(f"sales.xlsx could not be read: {exc}")
    for title, headers in SHEETS.items():
        if title not in wb.sheetnames or not set(headers) <= {c.value for c in wb[title][1]}:
            raise StorageError(f"Sheet '{title}' is missing or has wrong column names.")
    return wb


def _clean(column, value):
    if column == "date" and isinstance(value, (dt.date, dt.datetime)):
        return value.strftime("%Y-%m-%d")
    if column in TEXT_COLUMNS:
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return str(value)
    return value


def _rows(ws):
    headers = [c.value for c in ws[1]]
    return [
        {h: _clean(h, v) for h, v in zip(headers, values)}
        for values in ws.iter_rows(min_row=2, values_only=True)
        if any(v is not None for v in values)
    ]


def _append(ws, row):
    headers = [c.value for c in ws[1]]
    ws.append([_clean(h, row.get(h)) for h in headers])
    for cell in ws[ws.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"  # text, never a formula


def _save(wb):
    temp = DATA_FILE.with_suffix(".tmp.xlsx")
    wb.save(temp)
    os.replace(temp, DATA_FILE)


def list_products():
    with _locked():
        return _rows(_open()["Products"])


def add_product(product):
    with _locked():
        wb = _open()
        for existing in _rows(wb["Products"]):
            if existing["sku"] == product["sku"]:
                raise DuplicateError(f"SKU '{product['sku']}' already exists.")
            if product.get("blinkit_id") and existing["blinkit_id"] == product["blinkit_id"]:
                raise DuplicateError(f"Blinkit ID '{product['blinkit_id']}' is already used.")
        _append(wb["Products"], product)
        _save(wb)
    return product


def add_sale(sale):
    with _locked():
        wb = _open()
        numbers = [
            int(r["sale_id"][4:]) for r in _rows(wb["Sales"])
            if r["sale_id"].startswith("OFF-") and r["sale_id"][4:].isdigit()
        ]
        row = {**sale, "sale_id": f"OFF-{max(numbers, default=0) + 1:04d}"}
        row["date"] = _clean("date", row["date"])
        _append(wb["Sales"], row)
        _save(wb)
    return row


def list_sales(date_from=None, date_to=None, channel=None):
    with _locked():
        rows = _rows(_open()["Sales"])
    start = date_from.isoformat() if date_from else None
    end = date_to.isoformat() if date_to else None
    return [
        r for r in rows
        if (start is None or r["date"] >= start)
        and (end is None or r["date"] <= end)
        and (channel is None or r["channel"] == channel)
    ]


def add_imported_sales(rows, file_name, rows_rejected):
    """For blinkit_import.py: back up, skip duplicates, save and log."""
    with _locked():
        wb = _open()
        if DATA_FILE.exists():
            backups = DATA_FILE.parent / "backups"
            backups.mkdir(exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(DATA_FILE, backups / f"sales-{stamp}.xlsx")
        seen = {r["sale_id"] for r in _rows(wb["Sales"])}
        added = 0
        for row in rows:
            sale_id = str(row["sale_id"])
            if sale_id in seen:
                continue
            _append(wb["Sales"], row)
            seen.add(sale_id)
            added += 1
        _append(wb["Imports"], {
            "file_name": file_name,
            "uploaded_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "rows_added": added,
            "rows_rejected": rows_rejected,
        })
        _save(wb)
    return added