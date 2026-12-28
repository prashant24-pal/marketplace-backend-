from pathlib import Path

import pandas as pd
from marketplace.database.database import get_connection

def load_sales(start=None, end=None, channel=None, store=None):
    query = """SELECT s.*, p.name AS product, p.category, p.cost_price
               FROM sales s JOIN products p ON p.sku = s.sku WHERE 1=1"""
    params = []
    for clause, value in (("s.date >= ?", start), ("s.date <= ?", end),
                          ("s.channel = ?", channel), ("s.store_or_city = ?", store)):
        if value:
            query += " AND " + clause
            params.append(value)
    conn = get_connection()
    df = pd.read_sql_query(query, conn, params=params)
    conn.close()

    df["units"] = df["qty"] - df["returned_qty"]
    df["gross_sales"] = df["qty"] * df["unit_price"]
    # discount counts only if at least one unit was kept
    df["net_sales"] = df["units"] * df["unit_price"] - df["discount"].where(df["units"] > 0, 0)
    df["profit"] = df["net_sales"] - df["units"] * df["cost_price"]
    return df

def summary(df):
    net = df["net_sales"].sum()
    profit = df["profit"].sum()
    return {
        "Orders": int(df["order_ref"].nunique()),
        "Units sold": int(df["units"].sum()),
        "Gross sales": round(float(df["gross_sales"].sum()), 2),
        "Net sales": round(float(net), 2),
        "Gross profit": round(float(profit), 2),
        "Margin %": round(float(profit / net * 100), 1) if net else 0.0,
    }

def breakdown(df, by):
    cols = ["units", "gross_sales", "net_sales", "profit"]
    return df.groupby(by)[cols].sum().sort_values("net_sales", ascending=False)

def low_stock():
    conn = get_connection()
    df = pd.read_sql_query(
        """SELECT i.store_or_city AS store, p.name AS product,
                  i.closing_stock, i.reorder_level
           FROM inventory i JOIN products p ON p.sku = i.sku
           WHERE i.closing_stock <= i.reorder_level
             AND i.snapshot_date = (SELECT MAX(snapshot_date) FROM inventory)
           ORDER BY i.closing_stock""", conn)
    conn.close()
    return df

if __name__ == "__main__":
    data = load_sales()
    print("SUMMARY")
    for name, value in summary(data).items():
        print(f"  {name}: {value}")
    print("\nBY STORE\n", breakdown(data, "store_or_city"))
    print("\nTOP 5 PRODUCTS\n", breakdown(data, "product").head())
    print("\nLOW STOCK\n", low_stock().to_string(index=False))

MRP_FILE = Path(r'C:\Users\pc\Documents\Marketplace_commerce\marketplace\data\product_mrp.csv')

def product_margins(sales):
    """MRP, selling price and margin for every product, using the given sales rows."""
    conn = get_connection()
    df = pd.read_sql_query(
        "SELECT sku, name AS product, selling_price, cost_price FROM products", conn)
    conn.close()
    if MRP_FILE.exists():
        df = df.merge(pd.read_csv(MRP_FILE), on="sku", how="left")
    else:
        df["mrp"] = None
    df["margin_per_unit"] = df["selling_price"] - df["cost_price"]
    df["margin_pct"] = (df["margin_per_unit"] / df["selling_price"] * 100).round(1)
    sold = sales.groupby("sku")[["units", "net_sales", "profit"]].sum()
    df = df.join(sold, on="sku").fillna({"units": 0, "net_sales": 0, "profit": 0})
    df["actual_margin_pct"] = (
        df["profit"] / df["net_sales"].where(df["net_sales"] > 0) * 100).round(1)
    order = ["sku", "product", "mrp", "selling_price", "cost_price", "margin_per_unit",
             "margin_pct", "units", "net_sales", "profit", "actual_margin_pct"]
    return df[order].sort_values("profit", ascending=False)