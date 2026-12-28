import sqlite3
from pathlib import Path

DB_PATH = Path(r'C:\Users\pc\Documents\Marketplace_commerce\marketplace\data\pet_store_sample_data.xlsx').resolve().parents[2] / "data" / "pet_sales.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    sku TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT,
    selling_price REAL, cost_price REAL);
CREATE TABLE IF NOT EXISTS stores (
    store_id TEXT PRIMARY KEY, name TEXT NOT NULL, channel TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sku_mapping (
    blinkit_item_id TEXT PRIMARY KEY,
    sku TEXT NOT NULL REFERENCES products(sku));
CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY, file_name TEXT, file_type TEXT,
    file_hash TEXT UNIQUE, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
    row_count INTEGER, status TEXT);
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY, date TEXT NOT NULL, channel TEXT NOT NULL,
    store_or_city TEXT, sku TEXT NOT NULL REFERENCES products(sku),
    order_ref TEXT, qty INTEGER NOT NULL, returned_qty INTEGER DEFAULT 0,
    unit_price REAL NOT NULL, discount REAL DEFAULT 0,
    upload_id INTEGER REFERENCES uploads(id),
    UNIQUE (channel, order_ref, sku));
CREATE TABLE IF NOT EXISTS inventory (
    snapshot_date TEXT, store_or_city TEXT,
    sku TEXT REFERENCES products(sku),
    closing_stock INTEGER, reorder_level INTEGER,
    PRIMARY KEY (snapshot_date, store_or_city, sku));
CREATE TABLE IF NOT EXISTS payouts (
    id INTEGER PRIMARY KEY, period TEXT, order_ref TEXT,
    gross_amount REAL, deductions REAL, net_payout REAL,
    upload_id INTEGER REFERENCES uploads(id));
"""

def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    conn = get_connection()
    conn.executescript(SCHEMA)
    conn.commit()
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    conn.close()
    return tables

if __name__ == "__main__":
    print("Database ready. Tables:", ", ".join(init_db()))