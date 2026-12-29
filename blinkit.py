"""Import Blinkit sales and inventory files and calculate the main numbers."""
import json
import math
import re
import sys
from pathlib import Path
import pandas as pd
from marketplace.database.database import get_connection, init_db

DATA = Path(r"C:\Users\pc\Documents\Marketplace_commerce\marketplace\data\sales_summary.xlsx").resolve().parent.parent / "data"

SCHEMA = """
CREATE TABLE IF NOT EXISTS blinkit_sales (
    order_id TEXT, item_id TEXT, order_date TEXT, product TEXT,
    supply_city TEXT, customer_city TEXT, status TEXT, qty INTEGER,
    mrp REAL, selling_price REAL, tax REAL, gross REAL,
    PRIMARY KEY (order_id, item_id));
CREATE TABLE IF NOT EXISTS blinkit_sales_raw (
    order_id TEXT, item_id TEXT, data TEXT,
    PRIMARY KEY (order_id, item_id));
CREATE TABLE IF NOT EXISTS blinkit_inventory (
    snapshot_date TEXT, item_id TEXT, product TEXT, warehouse TEXT,
    sellable INTEGER, darkstore INTEGER, unsellable INTEGER,
    sold_7 INTEGER, sold_15 INTEGER, sold_30 INTEGER,
    PRIMARY KEY (snapshot_date, item_id, warehouse));
CREATE TABLE IF NOT EXISTS blinkit_inventory_raw (
    snapshot_date TEXT, item_id TEXT, product TEXT, warehouse TEXT,
    data TEXT, PRIMARY KEY (snapshot_date, item_id, warehouse));
"""

def prepare():
    init_db()
    conn = get_connection()
    conn.executescript(SCHEMA)
    return conn

def import_sales(path):
    df = pd.read_excel(path, dtype=str)
    conn = prepare()
    added = 0
    with conn:
        for _, r in df.iterrows():
            conn.execute("INSERT OR REPLACE INTO blinkit_sales_raw VALUES (?,?,?)",
                         (r["Order Id"], r["Item Id"], r.to_json()))
            tax = sum(float(r[c]) for c in ("IGST Value", "CGST Value", "SGST Value", "CESS Value"))
            added += conn.execute(
                "INSERT OR IGNORE INTO blinkit_sales VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["Order Id"], r["Item Id"], r["Order Date"][:10], r["Product Name"],
                 r["Supply City"], r["Customer City"], r["Order Status"], int(r["Quantity"]),
                 float(r["MRP (Rs)"]), float(r["Selling Price (Rs)"]), tax,
                 float(r["Total Gross Bill Amount"]))).rowcount
    conn.close()
    return f"Sales: {added} new rows, {len(df) - added} already imported."

def import_inventory(path):
    first_cell = str(pd.read_excel(path, header=None, nrows=1).iat[0, 0])
    found = re.search(r"\d{4}-\d{2}-\d{2}", first_cell)
    if not found:
        raise ValueError("Report date not found in the first cell of the inventory file.")
    df = pd.read_excel(path, header=2, dtype={"Item ID": str}).dropna(subset=["Item ID"])
    conn = prepare()
    with conn:
        for _, r in df.iterrows():
            conn.execute(
                "INSERT OR REPLACE INTO blinkit_inventory VALUES (?,?,?,?,?,?,?,?,?,?)",
                (found.group(), r["Item ID"], r["Item Name"], r["Warehouse Facility Name"],
                 *(int(r[c]) for c in ("Total sellable", "Darkstore", "Total unsellable",
                                       "Last 7 days", "Last 15 days", "Last 30 days"))))
            conn.execute(
                "INSERT OR REPLACE INTO blinkit_inventory_raw VALUES (?,?,?,?,?)",
                (found.group(), r["Item ID"], r["Item Name"], r["Warehouse Facility Name"],
                 r.to_json()))
    conn.close()
    return f"Inventory: {len(df)} rows saved for {found.group()}."

def read(query):
    conn = prepare()
    df = pd.read_sql_query(query, conn)
    conn.close()
    return df

DEFAULT_COLUMNS = ["Order Date", "Order Id", "Product Name", "Supply City",
                   "Customer City", "Order Status", "Quantity",
                   "Selling Price (Rs)", "Total Gross Bill Amount","Total Tax","MRP (Rs)"]

def raw_sales():
    """Every column of the uploaded sales file, important ones first."""
    rows = read("SELECT data FROM blinkit_sales_raw")["data"]
    df = pd.DataFrame([json.loads(x) for x in rows])
    if df.empty:
        return pd.DataFrame(columns=DEFAULT_COLUMNS)
    others = [c for c in df.columns if c not in DEFAULT_COLUMNS]
    return df[DEFAULT_COLUMNS + others].sort_values("Order Date", ascending=False)

def blinkit_summary():
    df = read("SELECT * FROM blinkit_sales WHERE status = 'DELIVERED'")
    units, gross = int(df["qty"].sum()), float(df["gross"].sum())
    return {
        "Orders": int(df["order_id"].nunique()),
        "Units sold": units,
        "Gross sales": round(gross, 2),
        "Sales excl. GST": round(gross - float(df["tax"].sum()), 2),
        "Avg selling price": round(gross / units, 2) if units else 0.0,
    }

def city_sales():
    return read("""SELECT supply_city, SUM(qty) AS units, SUM(gross) AS gross_sales
                   FROM blinkit_sales WHERE status = 'DELIVERED'
                   GROUP BY supply_city ORDER BY gross_sales DESC""")

def stock_status():
    df = read("""SELECT product, warehouse, sellable, unsellable, sold_30
                 FROM blinkit_inventory
                 WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM blinkit_inventory)""")
    daily = df["sold_30"] / 30
    df["days_left"] = (df["sellable"] / daily.where(daily > 0)).round()
    return df

def stock_with_city():
    df = stock_status()
    # warehouse names start with the city, e.g. "Pune P3 - Feeder Warehouse"
    df["city"] = df["warehouse"].str.split().str[0]
    return df

def inventory_report(lead_days=7, target_days=30, low_days=15, excess_days=90):
    """All inventory fields for the latest report, with alerts and restock quantity."""
    rows = read("""SELECT data FROM blinkit_inventory_raw WHERE snapshot_date =
                   (SELECT MAX(snapshot_date) FROM blinkit_inventory_raw)""")["data"]
    df = pd.DataFrame([json.loads(x) for x in rows])
    if df.empty:
        return df
    df.insert(0, "City", df["Warehouse Facility Name"].str.split().str[0])
    daily = df["Last 30 days"] / 30
    df["Days left"] = (df["Total sellable"] / daily.where(daily > 0)).round()

    def status(r):
        if r["Total sellable"] == 0:
            return "Out of stock"
        if r["Last 30 days"] == 0:
            return "No recent sales"
        if r["Days left"] < low_days:
            return "Low"
        return "Excess" if r["Days left"] > excess_days else "OK"

    df["Alert"] = df.apply(status, axis=1)
    need = df["Last 30 days"] * (lead_days + target_days) / 30
    have = df["Total sellable"] + df["Incoming scheduled inventory"]
    df["Send units"] = [max(0, math.ceil(n - h)) for n, h in zip(need, have)]
    return df

if __name__ == "__main__":
    sales_file = sys.argv[1] if len(sys.argv) > 1 else DATA / "sales_summary.xlsx"
    stock_file = sys.argv[2] if len(sys.argv) > 2 else DATA / "InventoryData.xlsx"
    print(import_sales(sales_file))
    print(import_inventory(stock_file))
    print("\nSUMMARY", blinkit_summary())
    print("\nBY CITY\n", city_sales().to_string(index=False))
    print("\nSTOCK\n", stock_status().to_string(index=False))