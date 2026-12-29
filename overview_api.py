"""Combined Blinkit + offline numbers for the overview dashboard."""
import json
from fastapi import APIRouter
from marketplace.database.database import get_connection

router = APIRouter(tags=["Overview"])

def read_lines():
    conn = get_connection()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    lines = []  # (channel, date, bill or order, product, units, sale)
    if "blinkit_sales" in tables:
        for row in conn.execute("SELECT order_date, order_id, product, qty, gross "
                                "FROM blinkit_sales WHERE status='DELIVERED'"):
            lines.append(("blinkit", *row))
    if "offline_register" in tables:
        for (data,) in conn.execute("SELECT data FROM offline_register"):
            r = json.loads(data)
            bill = (r["Company Name"], r["Bill No#"], r["Date"])
            lines.append(("offline", r["Date"], bill, r["Item Name"], r["Qty"], r["Amount"]))
    conn.close()
    return lines

@router.get("/overview")
def overview(start: str | None = None, end: str | None = None):
    lines = [l for l in read_lines()
             if (not start or l[1] >= start) and (not end or l[1] <= end)]
    products = {}
    sales_by_date = {}
    for channel, _, _, name, units, sale in lines:
        p = products.setdefault(name, {"product": name, "units": 0, "sale": 0,
                                     "blinkit": 0, "offline": 0,
                                     "blinkit_units": 0, "offline_units": 0})
        p["units"] += units
        p["sale"] += sale
        p[channel] += sale
        p[channel + "_units"] += units
    for channel, date, _, _, _, sale in lines:
        sales_by_date.setdefault(date, {"blinkit": 0, "offline": 0})[channel] += sale
    ranked = sorted(products.values(), key=lambda p: p["sale"], reverse=True)
    return {
        "total_sale": round(sum(l[5] for l in lines), 2),
        "blinkit_sale": round(sum(l[5] for l in lines if l[0] == "blinkit"), 2),
        "offline_sale": round(sum(l[5] for l in lines if l[0] == "offline"), 2),
        "units": sum(l[4] for l in lines),
        "orders": len({l[2] for l in lines if l[0] == "blinkit"}),
        "bills": len({l[2] for l in lines if l[0] == "offline"}),
        "best": max(ranked, key=lambda p: p["units"], default=None),
        "products": ranked,
        "trend": [
            {"date": date, **{channel: round(sales[channel], 2) for channel in ("blinkit", "offline")}}
            for date, sales in sorted(sales_by_date.items())
        ],
    }
