import hashlib
import sys
from pathlib import Path
import pandas as pd

try:
    from .database.database import get_connection, init_db
except ImportError:
    from database.database import get_connection, init_db

DEFAULT_FILE = Path(__file__).resolve().parent / "data" / "pet_store_sample_data.xlsx"

def import_offline(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Excel file not found: {path}")
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Please upload an .xlsx file")

    init_db()
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    products = pd.read_excel(path, sheet_name="Products")
    sales = pd.read_excel(path, sheet_name="Sales")
    stock = pd.read_excel(path, sheet_name="Inventory")
    if stock["Closing Stock"].isna().any():
        raise ValueError("Closing Stock is empty. Open the file in Excel, save it, and retry.")

    conn = get_connection()
    try:
        if conn.execute("SELECT 1 FROM uploads WHERE file_hash=?", (file_hash,)).fetchone():
            return "This file was already imported. Nothing changed."
        with conn:  # saves everything, or nothing if any row fails
            upload_id = conn.execute(
                "INSERT INTO uploads (file_name, file_type, file_hash, row_count, status) "
                "VALUES (?, 'offline', ?, ?, 'ok')",
                (path.name, file_hash, len(sales))).lastrowid
            for _, p in products.iterrows():
                conn.execute(
                    "INSERT INTO products VALUES (?,?,?,?,?) ON CONFLICT(sku) DO UPDATE SET "
                    "name=excluded.name, category=excluded.category, "
                    "selling_price=excluded.selling_price, cost_price=excluded.cost_price",
                    (p["SKU"], p["Product Name"], p["Category"],
                     float(p["Selling Price"]), float(p["Cost Price"])))
            for _, s in sales[["Store ID", "Store Name"]].drop_duplicates().iterrows():
                conn.execute("INSERT OR IGNORE INTO stores VALUES (?,?,'offline')",
                             (s["Store ID"], s["Store Name"]))
            for _, r in sales.iterrows():
                conn.execute(
                    "INSERT INTO sales (date, channel, store_or_city, sku, order_ref, qty, "
                    "returned_qty, unit_price, discount, upload_id) "
                    "VALUES (?,'offline',?,?,?,?,?,?,?,?)",
                    (pd.to_datetime(r["Date"]).date().isoformat(), r["Store ID"], r["SKU"],
                     r["Invoice No"], int(r["Qty"]), int(r["Returned Qty"]),
                     float(r["Unit Price"]), float(r["Discount"]), upload_id))
            snapshot = pd.to_datetime(sales["Date"]).max().date().isoformat()
            for _, i in stock.iterrows():
                conn.execute("INSERT OR REPLACE INTO inventory VALUES (?,?,?,?,?)",
                             (snapshot, i["Store ID"], i["SKU"],
                              int(i["Closing Stock"]), int(i["Reorder Level"])))
        return f"Imported {len(products)} products, {len(sales)} sales rows, {len(stock)} stock rows."
    finally:
        conn.close()

if __name__ == "__main__":
    print(import_offline(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_FILE))