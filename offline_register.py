"""Offline store sales register: import and read the 24-column Excel file."""
import datetime as dt
import json
import re
import tempfile
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, File, HTTPException, UploadFile

from marketplace.database.database import get_connection

COLUMNS = ["Company Name", "Item Name", "Bill No#", "Date", "Type", "PAN", "Bank Acct No.",
           "IFSC Code", "Party Name", "Batch", "Qty", "Free Qty", "Rate", "Scheme",
           "Discount", "Amount", "GST %", "Tax Amount", "MRP", "MRP Amt", "Area Name",
           "Route Name", "Sale Type", "GST No."]
NUMBERS = {"Qty", "Free Qty", "Rate", "Scheme", "Discount", "Amount", "GST %",
           "Tax Amount", "MRP", "MRP Amt"}
SENSITIVE = {"PAN", "Bank Acct No."}  # only the last 4 characters are saved

router = APIRouter(prefix="/offline-register", tags=["Offline register"])

def key(name):
    k = re.sub(r"[^a-z0-9%]", "", str(name).lower())
    return "companyname" if k == "compnayname" else k

def connect():
    conn = get_connection()
    conn.execute("""CREATE TABLE IF NOT EXISTS offline_register (
        company TEXT, bill_no TEXT, date TEXT, data TEXT)""")
    return conn

def clean(column, value):
    if pd.isna(value) or str(value).strip() == "":
        return 0.0 if column in NUMBERS else ""
    if column == "Date":
        if isinstance(value, (dt.date, dt.datetime)):
            return value.strftime("%Y-%m-%d")
        text = str(value).strip()
        iso = re.match(r"\d{4}-\d{2}-\d{2}", text)
        return pd.to_datetime(text, dayfirst=not iso).strftime("%Y-%m-%d")
    if column in NUMBERS:
        return float(str(value).replace(",", "").replace("%", ""))
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if column in SENSITIVE:
        return "XXXX" + text[-4:]
    return text

def import_register(path):
    raw = pd.read_excel(path, header=None, dtype=object)
    # the header row may sit below a report title
    start = next((i for i in range(min(15, len(raw)))
                  if {"itemname", "billno"} <= {key(v) for v in raw.iloc[i]}), None)
    if start is None:
        raise ValueError("Header row with 'Item Name' and 'Bill No#' not found.")
    found = {key(v): i for i, v in enumerate(raw.iloc[start])}
    missing = [c for c in COLUMNS if key(c) not in found]
    if missing:
        raise ValueError("Missing columns: " + ", ".join(missing))

    rows, skipped = [], 0
    for number, line in enumerate(raw.iloc[start + 1:].itertuples(index=False), start + 2):
        values = {c: line[found[key(c)]] for c in COLUMNS}
        if any(pd.isna(values[c]) for c in ("Item Name", "Bill No#", "Date")):
            skipped += 1  # blank and total lines
            continue
        try:
            rows.append({c: clean(c, v) for c, v in values.items()})
        except (ValueError, TypeError):
            raise ValueError(f"Bad date or number in Excel row {number}. Nothing was imported.")

    conn = connect()
    with conn:  # a bill uploaded again replaces its earlier lines
        bills = {(r["Company Name"], r["Bill No#"], r["Date"]) for r in rows}
        conn.executemany(
            "DELETE FROM offline_register WHERE company=? AND bill_no=? AND date=?", bills)
        conn.executemany(
            "INSERT INTO offline_register VALUES (?,?,?,?)",
            [(r["Company Name"], r["Bill No#"], r["Date"], json.dumps(r)) for r in rows])
    conn.close()
    return f"Imported {len(rows)} lines from {len(bills)} bills. Skipped {skipped} blank or total lines."

@router.get("")
def list_rows():
    conn = connect()
    data = conn.execute("SELECT data FROM offline_register ORDER BY date DESC").fetchall()
    conn.close()
    return [json.loads(row[0]) for row in data]

@router.post("/upload")
def upload(file: UploadFile = File(...)):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "register.xlsx"
        path.write_bytes(file.file.read())
        try:
            return {"message": import_register(path)}
        except Exception as error:
            raise HTTPException(400, f"Import failed: {error}")


# ---- Store stock ----
def stock_table():
    conn = get_connection()
    conn.execute("""CREATE TABLE IF NOT EXISTS offline_stock (
        store TEXT, item TEXT, stock REAL, reorder REAL, PRIMARY KEY (store, item))""")
    return conn

def import_stock(path):
    df = pd.read_excel(path, dtype=object)
    df.columns = [key(c) for c in df.columns]
    missing = {"storename", "itemname", "closingstock"} - set(df.columns)
    if missing:
        raise ValueError("Columns needed: Store Name, Item Name, Closing Stock")
    df = df.dropna(subset=["storename", "itemname", "closingstock"])
    rows = []
    for r in df.to_dict("records"):
        level = r.get("reorderlevel")
        rows.append((str(r["storename"]).strip(), str(r["itemname"]).strip(),
                     float(r["closingstock"]), 10.0 if pd.isna(level) else float(level)))
    conn = stock_table()
    with conn:  # a new file replaces the old stock of the stores it lists
        conn.executemany("DELETE FROM offline_stock WHERE store=?", {(r[0],) for r in rows})
        conn.executemany("INSERT OR REPLACE INTO offline_stock VALUES (?,?,?,?)", rows)
    conn.close()
    return f"Imported stock for {len(rows)} items."

@router.get("/stock")
def list_stock():
    conn = stock_table()
    data = conn.execute("SELECT store, item, stock, reorder FROM offline_stock "
                        "ORDER BY stock - reorder").fetchall()
    conn.close()
    return [{"Store Name": s, "Item Name": i, "Closing Stock": q, "Reorder Level": r,
             "Status": "Out of stock" if q <= 0 else "Low stock" if q <= r else "OK"}
            for s, i, q, r in data]

@router.post("/stock/upload")
def upload_stock(file: UploadFile = File(...)):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "stock.xlsx"
        path.write_bytes(file.file.read())
        try:
            return {"message": import_stock(path)}
        except Exception as error:
            raise HTTPException(400, f"Import failed: {error}")
