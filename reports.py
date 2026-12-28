import io
from decimal import Decimal

from openpyxl import Workbook


def _decimal(value, default="0"):
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def summary(sales):
    revenue = Decimal("0")
    cost = Decimal("0")
    units = 0

    for sale in sales:
        quantity = int(sale.get("qty") or 0)
        price = _decimal(sale.get("unit_price"))
        unit_cost = _decimal(sale.get("unit_cost"))
        discount = _decimal(sale.get("discount"))
        units += quantity
        revenue += quantity * price - discount
        cost += quantity * unit_cost

    profit = revenue - cost
    return {
        "units": units,
        "revenue": float(revenue),
        "cost": float(cost),
        "profit": float(profit),
        "sales_count": len(sales),
    }


def to_xlsx(sales, report_summary):
    output = io.BytesIO()
    wb = Workbook()
    sales_ws = wb.active
    sales_ws.title = "Sales"

    headers = ["sale_id", "date", "channel", "sku", "qty", "unit_price", "discount", "unit_cost", "city"]
    sales_ws.append(headers)
    for sale in sales:
        sales_ws.append([sale.get(header) for header in headers])

    summary_ws = wb.create_sheet("Summary")
    summary_ws.append(["metric", "value"])
    for key, value in report_summary.items():
        summary_ws.append([key, value])

    wb.save(output)
    return output.getvalue()