"""Blinkit settlements: import the payout workbook and check it."""
import json
import tempfile
from pathlib import Path

import openpyxl
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from marketplace.database.database import get_connection

router = APIRouter(prefix="/settlements", tags=["Settlements"])

def connect():
    conn = get_connection()
    conn.execute("""CREATE TABLE IF NOT EXISTS settlement_sheets (
        cycle TEXT, sheet TEXT, data TEXT, PRIMARY KEY (cycle, sheet))""")
    return conn

# personal or buyer details that the checks do not need
PRIVATE = ("customer name", "customer id", "gst name", "gst number", "irn")

# summary line -> (detail sheet, columns that should add up to it)
CHECKS = {
    "Customer Payable": ("Forward & Return Orders", ["Total Gross Bill Amount"]),
    "Commission Charge": ("Forward & Return Orders", ["Commission Charge (Rs)"]),
    "GST on Commission": ("Forward & Return Orders", ["Commission GST (Rs)"]),
    "Shipping Charge": ("Forward & Return Orders", ["Shipping Charge (Rs)"]),
    "GST on Shipping": ("Forward & Return Orders", ["Shipping GST (Rs)"]),
    "TDS Charge (194O & Q)": ("Forward & Return Orders", ["TDS 194O Amount", "TDS 194Q Amount"]),
    "Upfront Storage Charge": ("Upfront Charge", ["Total Charge (Rs)"]),
    "Storage Charge": ("Aging Charge", ["Aging Amount (Rs)"]),
}

def reconcile(lines, tables):
    sheets = {t["name"]: t for t in tables}
    results = []
    for line in lines:
        sheet, columns = CHECKS.get(line["particular"].strip(), (None, []))
        if sheet not in sheets or any(c not in sheets[sheet]["columns"] for c in columns):
            continue
        detail = 0.0
        for row in sheets[sheet]["rows"]:
            for c in columns:
                try:
                    detail += number(row.get(c))
                except ValueError:
                    pass
        summary, detail = abs(line["net"]), round(abs(detail), 3)
        gap = round(detail - summary, 2)
        status = "Matched" if abs(gap) < 0.01 else "Small difference" if abs(gap) < 1 else "Mismatch"
        results.append({"item": line["particular"], "summary": summary, "detail": detail,
                        "difference": gap, "status": status})
    return results

def number(value):
    if value is None or str(value).strip() in ("", "-"):
        return 0.0
    return float(str(value).replace(",", ""))

def parse_breakup(rows):
    """Rows of the 'Payout Breakup' sheet -> charge lines and totals."""
    lines, totals, section = [], {}, "Sales"
    for row in rows:
        code, name, sale, back, net = (list(row) + [None] * 5)[:5]
        name = str(name or "").strip()
        if not name or name == "Particular":
            continue
        if name.startswith(("Amount calculated", "Unsettled", "Net Payout")):
            totals[name] = number(net)
        elif all(v in (None, "") for v in (sale, back, net)):
            section = name.replace(" (Rs)", "")
        else:
            lines.append({"code": code or "", "section": section,
                          "particular": name.replace(" (Rs)", "").replace("(Rs)", ""),
                          "charged": number(sale), "reversal": number(back), "net": number(net)})
    return {"lines": lines, "totals": totals}

def parse_table(rows):
    """Any other sheet: the first row with 3+ filled cells is the header."""
    rows = [r for r in rows if any(v not in (None, "") for v in r)]
    start = next((i for i, r in enumerate(rows)
                  if sum(v not in (None, "") for v in r) >= 3), None)
    if start is None:
        return {"columns": [], "rows": []}
    columns = [str(v).strip() if v not in (None, "") else f"Column {i + 1}"
               for i, v in enumerate(rows[start])]
    keep = [(i, c) for i, c in enumerate(columns) if not c.lower().startswith(PRIVATE)]
    return {"columns": [c for _, c in keep],
            "rows": [{c: "" if i >= len(r) or r[i] is None else str(r[i]) for i, c in keep}
                     for r in rows[start + 1:]]}

def import_payout(path, cycle):
    book = openpyxl.load_workbook(path, data_only=True)
    conn = connect()
    with conn:  # uploading the same file name again replaces that sheet
        for ws in book:
            rows = list(ws.iter_rows(values_only=True))
            is_breakup = ws.title.strip().lower() == "payout breakup"
            parsed = parse_breakup(rows) if is_breakup else parse_table(rows)
            conn.execute("INSERT OR REPLACE INTO settlement_sheets VALUES (?,?,?)",
                         (cycle, ws.title.strip(), json.dumps(parsed)))
    conn.close()
    return f"Imported {len(book.sheetnames)} sheet(s): {', '.join(book.sheetnames)}"

def analyse(breakup):
    lines, totals = breakup["lines"], breakup["totals"]
    sales = sum(l["net"] for l in lines if l["section"] == "Sales")
    charges = -sum(l["net"] for l in lines if l["section"] != "Sales" and l["net"] < 0)
    additions = sum(l["net"] for l in lines if l["section"] != "Sales" and l["net"] > 0)
    expected = round(sales - charges + additions + totals.get("Unsettled from previous cycle", 0), 3)
    payout = totals.get("Net Payout in this Cycle", 0)

    alerts = []
    if abs(expected - payout) > 0.05:
        alerts.append(f"Line items add up to ₹{expected:,.2f} but net payout is ₹{payout:,.2f} "
                      f"(difference ₹{expected - payout:,.2f}).")
    if payout < 0:
        alerts.append("Net payout is negative: charges are higher than sales in this cycle.")
    storage = -sum(l["net"] for l in lines if "Storage" in l["particular"])
    if sales and storage / sales > 0.3:
        alerts.append(f"Storage charges with GST are {storage / sales:.0%} of sales.")
    for i, line in enumerate(lines[1:], 1):
        if line["particular"].startswith("GST on") and line["net"]:
            base = lines[i - 1]["net"]
            if abs(line["net"] - base * 0.18) > 0.05:
                alerts.append(f"{line['particular']} is not 18% of the charge above it.")
    return {"sales": sales, "charges": round(charges, 2), "additions": round(additions, 2),
            "expected": round(expected, 2), "payout": payout, "alerts": alerts}

@router.get("")
def settlements():
    conn = connect()
    data = conn.execute("SELECT cycle, sheet, data FROM settlement_sheets ORDER BY cycle").fetchall()
    conn.close()
    cycles = {}
    for cycle, sheet, text in data:
        entry = cycles.setdefault(cycle, {"cycle": cycle, "summary": None, "lines": [],
                                          "tables": [], "checks": []})
        parsed = json.loads(text)
        if "lines" in parsed:
            entry["summary"], entry["lines"] = analyse(parsed), parsed["lines"]
        elif parsed["rows"]:  # empty templates are not listed
            entry["tables"].append({"name": sheet, **parsed})
    for entry in cycles.values():
        entry["checks"] = reconcile(entry["lines"], entry["tables"])
        for table in entry["tables"]:
            pending = sum(r.get("Settlement Status") == "PENDING" for r in table["rows"])
            if pending and entry["summary"]:
                entry["summary"]["alerts"].append(
                    f"{pending} rows in '{table['name']}' are still pending settlement.")
    return list(cycles.values())

@router.post("/upload")
def upload(file: UploadFile = File(...), cycle: str = Form(...)):
    if not cycle.strip():
        raise HTTPException(400, "Enter a cycle name")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "payout.xlsx"
        path.write_bytes(file.file.read())
        keep = Path(__file__).resolve().parent / "data" / "settlements"
        keep.mkdir(parents=True, exist_ok=True)
        (keep / Path(file.filename).name).write_bytes(path.read_bytes())
        try:
            return {"message": import_payout(path, cycle.strip())}
        except Exception as error:
            raise HTTPException(400, f"Import failed: {error}")

@router.delete("/{cycle}")
def delete_cycle(cycle: str):
    conn = connect()
    with conn:
        count = conn.execute("DELETE FROM settlement_sheets WHERE cycle=?", (cycle,)).rowcount
    conn.close()
    return {"message": f"Deleted {count} sheet(s)"}
