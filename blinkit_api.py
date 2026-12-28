import json
from fastapi import APIRouter, HTTPException, Query
from marketplace.blinkit import DEFAULT_COLUMNS, city_sales, raw_sales, stock_with_city,inventory_report

router = APIRouter(prefix="/blinkit", tags=["Blinkit"])

@router.get("/columns")
def columns():
    optional = [c for c in raw_sales().columns if c not in DEFAULT_COLUMNS]
    return {"default": DEFAULT_COLUMNS, "optional": optional}

@router.get("/sales")
def sales(extra: list[str] = Query(default=[]), all_columns: bool = False):
    df = raw_sales()
    unknown = [c for c in extra if c not in df.columns]
    if unknown:
        raise HTTPException(400, f"Unknown columns: {unknown}")
    if not all_columns:
        df = df[list(dict.fromkeys(DEFAULT_COLUMNS + extra))]
    return df.fillna("").to_dict("records")

@router.get("/cities")
def cities():
    sold = city_sales().rename(columns={"supply_city": "city"}).set_index("city")
    stock = stock_with_city().groupby("city")[["sellable", "unsellable", "sold_30"]].sum()
    df = sold.join(stock, how="outer").fillna(0).astype({"units": int})
    daily = df["sold_30"] / 30
    df["days_left"] = (df["sellable"] / daily.where(daily > 0)).round()
    return json.loads(df.reset_index().to_json(orient="records"))

@router.get("/cities/{city}")
def city_detail(city: str):
    name = city.strip().lower()
    summary = [c for c in cities() if c["city"].lower() == name]
    if not summary:
        raise HTTPException(404, f"No data for city: {city}")
    stock = stock_with_city()
    orders = raw_sales()
    stock = stock[stock["city"].str.lower() == name]
    orders = orders[orders["Supply City"].str.lower() == name]
    return {
        "summary": summary[0],
        "stock": json.loads(stock.to_json(orient="records")),
        "orders": json.loads(orders[DEFAULT_COLUMNS].to_json(orient="records")),
    }
    

@router.get("/inventory")
def inventory(city: str | None = None, lead_days: int = Query(7, ge=0),
              target_days: int = Query(30, ge=1), low_days: int = Query(15, ge=0),
              excess_days: int = Query(90, ge=1)):
    df = inventory_report(lead_days, target_days, low_days, excess_days)
    if city and not df.empty:
        df = df[df["City"].str.lower() == city.strip().lower()]
    return json.loads(df.to_json(orient="records"))