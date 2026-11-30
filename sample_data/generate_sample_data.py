"""Create fake sales / inventory / customer data with planted errors.

Run:  python sample_data/generate_sample_data.py

Dates are relative to today, so the freshness checks behave the same
whenever you run it. All data is invented; no real company data.

Planted problems (what the checker should find):
  sales.csv
    - 3 duplicated order_ids              -> unique
    - 4 missing customer_ids              -> not_null
    - 2 negative quantities               -> in_range
    - 2 order dates in the future         -> not_in_future
    - 3 misspelled regions                -> allowed_values
    - 2 unknown product_ids (P999)        -> foreign_key -> inventory
    - 3 amounts != quantity * unit_price  -> expression
    - 1 customer not in customers         -> foreign_key -> customers
  inventory.csv
    - 2 negative stock levels             -> in_range
    - 1 missing product name              -> not_null
    - 1 unknown category                  -> allowed_values
    - last update 5 days ago              -> freshness (warning)
  customers.xlsx
    - 3 invalid emails                    -> regex
    - 2 missing names                     -> not_null
    - 1 duplicated customer_id            -> unique
    - 1 unknown country code              -> allowed_values
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent
rng = random.Random(42)
today = datetime.now().replace(minute=0, second=0, microsecond=0)

CATEGORIES = ["Dairy", "Bakery", "Beverages", "Frozen", "Produce", "Meat"]
REGIONS = ["North", "South", "East", "West"]
COUNTRIES = ["US", "GB", "IN", "DE", "FR", "CA"]
FIRST = ["Asha", "Ben", "Chloe", "Dev", "Ella", "Farhan", "Grace", "Hiro", "Isla", "Jai", "Kofi", "Lena"]
LAST = ["Rao", "Smith", "Muller", "Khan", "Dubois", "Lee", "Patel", "Brown", "Garcia", "Nair"]


def make_inventory() -> pd.DataFrame:
    rows = []
    for i in range(1, 61):
        rows.append({
            "product_id": f"P{i:03d}",
            "product_name": f"{rng.choice(CATEGORIES)} item {i}",
            "category": rng.choice(CATEGORIES),
            "stock_qty": rng.randint(0, 900),
            "unit_cost": round(rng.uniform(0.5, 40), 2),
            "warehouse": rng.choice(["WH-A", "WH-B", "WH-C"]),
            "last_updated": (today - timedelta(days=rng.randint(5, 20))).strftime("%Y-%m-%d %H:%M"),
        })
    df = pd.DataFrame(rows)
    df.loc[[7, 33], "stock_qty"] = [-15, -2]
    df.loc[12, "product_name"] = None
    df.loc[48, "category"] = "Snacks??"
    return df


def make_customers() -> pd.DataFrame:
    rows = []
    for i in range(1, 151):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        rows.append({
            "customer_id": f"C{i:04d}",
            "name": f"{first} {last}",
            "email": f"{first.lower()}.{last.lower()}{i}@example.com",
            "country": rng.choice(COUNTRIES),
            "signup_date": (today - timedelta(days=rng.randint(30, 900))).strftime("%Y-%m-%d"),
        })
    df = pd.DataFrame(rows)
    df.loc[[4, 60, 99], "email"] = ["not-an-email", "asha.rao@", "ben smith@example.com"]
    df.loc[[21, 87], "name"] = [None, "   "]
    df.loc[140, "customer_id"] = "C0010"
    df.loc[115, "country"] = "XX"
    return df


def make_sales(customer_ids: list[str], product_prices: dict[str, float]) -> pd.DataFrame:
    rows = []
    products = list(product_prices)
    for i in range(1, 501):
        pid = rng.choice(products)
        qty = rng.randint(1, 25)
        price = round(product_prices[pid] * rng.uniform(1.2, 1.8), 2)
        rows.append({
            "order_id": f"SO-{100000 + i}",
            "order_date": (today - timedelta(days=rng.randint(0, 29), hours=rng.randint(0, 23))).strftime("%Y-%m-%d"),
            "customer_id": rng.choice(customer_ids),
            "product_id": pid,
            "quantity": qty,
            "unit_price": price,
            "amount": round(qty * price, 2),
            "region": rng.choice(REGIONS),
            "status": rng.choice(["Delivered", "Delivered", "Delivered", "Shipped", "Pending", "Cancelled"]),
        })
    df = pd.DataFrame(rows)
    df.loc[[50, 51, 52], "order_id"] = ["SO-100010", "SO-100020", "SO-100020"]
    df.loc[[15, 140, 260, 410], "customer_id"] = None
    df.loc[[77, 301], "quantity"] = [-3, -1]
    df.loc[[77, 301], "amount"] = (df.loc[[77, 301], "quantity"] * df.loc[[77, 301], "unit_price"]).round(2)
    df.loc[[90, 455], "order_date"] = [(today + timedelta(days=d)).strftime("%Y-%m-%d") for d in (3, 40)]
    df.loc[[18, 222, 333], "region"] = ["Nrth", "south ", "Central"]
    df.loc[[123, 456], "product_id"] = "P999"
    df.loc[[30, 200, 370], "amount"] = df.loc[[30, 200, 370], "amount"] + [100.0, -12.5, 0.99]
    df.loc[250, "customer_id"] = "C9999"
    return df


def main() -> None:
    inventory = make_inventory()
    customers = make_customers()
    prices = dict(zip(inventory["product_id"], inventory["unit_cost"]))
    sales = make_sales(customers["customer_id"].tolist()[:140], prices)

    sales.to_csv(OUT / "sales.csv", index=False)
    inventory.to_csv(OUT / "inventory.csv", index=False)
    customers.to_excel(OUT / "customers.xlsx", index=False, sheet_name="customers")
    print(f"Wrote sales.csv ({len(sales)}), inventory.csv ({len(inventory)}), "
          f"customers.xlsx ({len(customers)}) to {OUT}")


if __name__ == "__main__":
    main()
