import tempfile
from pathlib import Path
from fastapi import FastAPI, File, HTTPException, UploadFile
from marketplace.database.database import init_db
from marketplace.importers import import_offline
from marketplace.metrics import load_sales, summary, breakdown, low_stock
from marketplace.blinkit_api import router as blinkit_router
from marketplace.metrics import product_margins
from marketplace.offline_register import router as offline_register_router
from marketplace.overview_api import router as overview_router
from marketplace.settlement_api import router as settlement_router

app = FastAPI(title="Pet Sales API")
app.include_router(blinkit_router)
app.include_router(offline_register_router)
app.include_router(overview_router)
app.include_router(settlement_router)
init_db()

@app.post("/upload/offline")
def upload_offline(file: UploadFile = File(...)):
    name = Path(file.filename).name
    if not name.lower().endswith(".xlsx"):
        raise HTTPException(400, "Please upload an .xlsx file")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / name
        path.write_bytes(file.file.read())
        try:
            return {"message": import_offline(path)}
        except Exception as error:
            raise HTTPException(400, f"Import failed: {error}")

@app.get("/summary")
def get_summary(start: str | None = None, end: str | None = None, store: str | None = None):
    return summary(load_sales(start, end, store=store))

@app.get("/stores")
def by_store(start: str | None = None, end: str | None = None):
    return breakdown(load_sales(start, end), "store_or_city").reset_index().to_dict("records")

@app.get("/products")
def by_product(start: str | None = None, end: str | None = None):
    return breakdown(load_sales(start, end), "product").reset_index().to_dict("records")

@app.get("/low-stock")
def get_low_stock():
    return low_stock().to_dict("records")

@app.get("/products/margins")
def margins(start: str | None = None, end: str | None = None):
    df = product_margins(load_sales(start, end))
    return df.astype(object).where(df.notna(), None).to_dict("records")

@app.get("/dashboard/offline")
def dashboard_offline(start: str | None = None, end: str | None = None, store: str | None = None):
    sales = load_sales(start, end, store=store)
    stores = sorted(
        load_sales(start, end)["store_or_city"].dropna().astype(str).unique().tolist()
    )
    margins_df = product_margins(sales)
    by_store_df = breakdown(sales, "store_or_city").reset_index()
    return {
        "summary": summary(sales),
        "margins": margins_df.astype(object).where(margins_df.notna(), None).to_dict("records"),
        "by_store": by_store_df.astype(object).where(by_store_df.notna(), None).to_dict("records"),
        "low_stock": low_stock().to_dict("records"),
        "store_list": stores,
    }