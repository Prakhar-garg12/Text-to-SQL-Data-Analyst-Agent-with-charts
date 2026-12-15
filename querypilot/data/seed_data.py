"""Generates the sample 'FreshMart' wholesale database (deterministic, seed=42).

Run:  python -m data.seed_data
"""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "sales.db"

SCHEMA = """
CREATE TABLE categories (category_id INTEGER PRIMARY KEY, category_name TEXT NOT NULL);
CREATE TABLE products (
  product_id INTEGER PRIMARY KEY, product_name TEXT NOT NULL,
  category_id INTEGER NOT NULL REFERENCES categories(category_id),
  unit_price REAL NOT NULL, units_in_stock INTEGER NOT NULL, discontinued INTEGER NOT NULL DEFAULT 0);
CREATE TABLE customers (
  customer_id INTEGER PRIMARY KEY, company_name TEXT NOT NULL, country TEXT NOT NULL,
  city TEXT NOT NULL, segment TEXT NOT NULL);
CREATE TABLE employees (
  employee_id INTEGER PRIMARY KEY, name TEXT NOT NULL, title TEXT NOT NULL,
  hire_date TEXT NOT NULL, region TEXT NOT NULL);
CREATE TABLE orders (
  order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
  employee_id INTEGER NOT NULL REFERENCES employees(employee_id), order_date TEXT NOT NULL,
  ship_country TEXT NOT NULL, status TEXT NOT NULL, shipping_cost REAL NOT NULL);
CREATE TABLE order_items (
  order_item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(order_id),
  product_id INTEGER NOT NULL REFERENCES products(product_id), quantity INTEGER NOT NULL,
  unit_price REAL NOT NULL, discount REAL NOT NULL);
CREATE INDEX ix_orders_date ON orders(order_date);
CREATE INDEX ix_orders_cust ON orders(customer_id);
CREATE INDEX ix_items_order ON order_items(order_id);
CREATE INDEX ix_items_prod ON order_items(product_id);
"""

CATEGORY_ITEMS = {
    "Beverages": ["Cold Brew Coffee", "Green Tea", "Sparkling Water", "Orange Juice", "Ginger Beer", "Oat Milk", "Iced Tea", "Cocoa Mix"],
    "Dairy": ["Greek Yogurt", "Cheddar Cheese", "Butter", "Mozzarella", "Cream Cheese", "Whole Milk", "Paneer", "Ghee"],
    "Bakery": ["Sourdough Loaf", "Croissants", "Bagels", "Rye Bread", "Muffins", "Baguette", "Naan", "Brioche"],
    "Snacks": ["Sea Salt Chips", "Trail Mix", "Granola Bars", "Popcorn", "Pretzels", "Rice Crackers", "Dark Chocolate", "Roasted Almonds"],
    "Produce": ["Baby Spinach", "Roma Tomatoes", "Avocados", "Red Onions", "Bell Peppers", "Blueberries", "Carrots", "Lemons"],
    "Seafood": ["Atlantic Salmon", "Tiger Prawns", "Tuna Steaks", "Cod Fillets", "Smoked Trout", "Crab Meat", "Sardines", "Squid Rings"],
    "Meat & Poultry": ["Chicken Breast", "Beef Mince", "Lamb Chops", "Pork Sausages", "Turkey Slices", "Bacon", "Duck Breast", "Beef Ribeye"],
    "Pantry": ["Basmati Rice", "Olive Oil", "Penne Pasta", "Tomato Sauce", "Black Lentils", "Maple Syrup", "Soy Sauce", "Chickpeas"],
}
BRANDS = ["Northwind", "Golden Fields", "Blue Ridge", "Sunrise", "Alpine", "Coastal", "Heritage", "Evergreen"]
PRICE_RANGE = {"Beverages": (2, 9), "Dairy": (3, 14), "Bakery": (2, 8), "Snacks": (2, 12),
               "Produce": (1, 7), "Seafood": (9, 38), "Meat & Poultry": (7, 34), "Pantry": (2, 18)}

COUNTRIES = {  # country -> (weight, cities)
    "USA": (22, ["New York", "Chicago", "Austin", "Seattle"]),
    "Germany": (14, ["Berlin", "Munich", "Hamburg"]),
    "UK": (12, ["London", "Manchester", "Leeds"]),
    "France": (9, ["Paris", "Lyon", "Marseille"]),
    "India": (8, ["Mumbai", "Bhopal", "Delhi", "Pune"]),
    "Brazil": (6, ["Sao Paulo", "Rio de Janeiro"]),
    "Canada": (6, ["Toronto", "Vancouver"]),
    "Spain": (5, ["Madrid", "Barcelona"]),
    "Italy": (5, ["Milan", "Rome"]),
    "Australia": (4, ["Sydney", "Melbourne"]),
    "Japan": (3, ["Tokyo", "Osaka"]),
    "Mexico": (3, ["Mexico City", "Guadalajara"]),
}
COUNTRY_REGION = {"USA": "North America", "Canada": "North America", "Mexico": "Latin America",
                  "Brazil": "Latin America", "Germany": "Europe", "UK": "Europe", "France": "Europe",
                  "Spain": "Europe", "Italy": "Europe", "India": "Asia-Pacific",
                  "Australia": "Asia-Pacific", "Japan": "Asia-Pacific"}
SEGMENTS = ["Retail", "Wholesale", "Restaurant", "Online"]
COMPANY_A = ["Green", "Urban", "Prime", "Metro", "Fresh", "Royal", "Sunny", "Bright", "Grand", "Local"]
COMPANY_B = ["Grocers", "Foods", "Market", "Bistro", "Pantry", "Traders", "Kitchen", "Supply", "Mart", "Deli"]
EMPLOYEES = [("Aisha Khan", "Sales Manager", "Asia-Pacific"), ("Liam O'Connor", "Account Executive", "Europe"),
             ("Sofia Rossi", "Account Executive", "Europe"), ("Mateo Silva", "Account Executive", "Latin America"),
             ("Emma Johnson", "Senior Account Executive", "North America"),
             ("Noah Williams", "Account Executive", "North America"),
             ("Priya Sharma", "Account Executive", "Asia-Pacific"), ("Hans Becker", "Sales Representative", "Europe"),
             ("Olivia Brown", "Sales Representative", "North America")]


def build(path: Path = DB_PATH, seed: int = 42) -> Path:
    rnd = random.Random(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)

    cats = list(CATEGORY_ITEMS)
    conn.executemany("INSERT INTO categories VALUES (?,?)", [(i + 1, c) for i, c in enumerate(cats)])

    products = []
    pid = 0
    for ci, cat in enumerate(cats, start=1):
        for k, item in enumerate(CATEGORY_ITEMS[cat]):
            pid += 1
            lo, hi = PRICE_RANGE[cat]
            products.append([pid, f"{BRANDS[k]} {item}", ci, round(rnd.uniform(lo, hi), 2),
                             rnd.choice([0, 0, 12, 40, 85, 150, 320, 600]), 0])
    for p in rnd.sample(products[:-4], 5):  # a few more discontinued
        p[5] = 1
    for p in products[-4:]:                  # last 4 are discontinued and never ordered
        p[5], p[4] = 1, 0
    conn.executemany("INSERT INTO products VALUES (?,?,?,?,?,?)", products)

    weights = [COUNTRIES[c][0] for c in COUNTRIES]
    customers, used = [], set()
    for cid in range(1, 91):
        country = rnd.choices(list(COUNTRIES), weights)[0]
        while True:
            name = f"{rnd.choice(COMPANY_A)} {rnd.choice(COMPANY_B)}"
            if name not in used:
                used.add(name)
                break
        customers.append((cid, name, country, rnd.choice(COUNTRIES[country][1]),
                          rnd.choices(SEGMENTS, [40, 25, 20, 15])[0]))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    emps = []
    for i, (n, t, r) in enumerate(EMPLOYEES, start=1):
        emps.append((i, n, t, (dt.date(2018, 1, 1) + dt.timedelta(days=rnd.randint(0, 1800))).isoformat(), r))
    conn.executemany("INSERT INTO employees VALUES (?,?,?,?,?)", emps)
    emp_by_region = {}
    for e in emps:
        emp_by_region.setdefault(e[4], []).append(e[0])

    # customer propensity (Pareto-ish) and churn
    cust_w = {c[0]: rnd.paretovariate(1.4) for c in customers}
    churn_ids = set(rnd.sample([c[0] for c in customers], 12))
    churn_after = {cid: dt.date(2024, rnd.randint(5, 11), 28) for cid in churn_ids}
    sellable = [p for p in products if p[0] <= len(products) - 4]
    prod_w = [1 / (i + 1) ** 0.6 for i in range(len(sellable))]
    rnd.shuffle(prod_w)

    start, end = dt.date(2024, 1, 1), dt.date(2025, 12, 31)
    order_id, item_id = 0, 0
    orders, items = [], []
    day = start
    while day <= end:
        season = 1 + (0.35 if day.month in (11, 12) else 0) + (0.12 if day.month in (6, 7) else 0)
        growth = 1.0 if day.year == 2024 else 1.22
        n = max(0, round(rnd.gauss(3.6 * season * growth, 1.6)))
        active = [cid for cid in cust_w if cid not in churn_after or day <= churn_after[cid]]
        for _ in range(n):
            order_id += 1
            cid = rnd.choices(active, [cust_w[c] for c in active])[0]
            c = customers[cid - 1]
            emp = rnd.choice(emp_by_region.get(COUNTRY_REGION[c[2]], [1]))
            recent = (end - day).days < 18
            status = (rnd.choices(["Shipped", "Processing"], [70, 30])[0] if recent else
                      rnd.choices(["Delivered", "Cancelled", "Returned"], [89, 6, 5])[0])
            lines = rnd.sample(range(len(sellable)), k=rnd.randint(1, 5))
            line_total = 0
            for li in lines:
                p = sellable[li]
                item_id += 1
                qty = rnd.randint(1, 24)
                price = round(p[3] * rnd.choice([1, 1, 1, 0.97, 1.03]), 2)
                disc = rnd.choice([0, 0, 0, 0.05, 0.1, 0.15])
                items.append((item_id, order_id, p[0], qty, price, disc))
                line_total += qty * price
            ship = round(4 + line_total * rnd.uniform(0.01, 0.06), 2)
            orders.append((order_id, cid, emp, day.isoformat(), c[2], status, ship))
        day += dt.timedelta(days=1)
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?,?,?,?,?,?)", items)
    conn.commit()
    conn.close()
    return path


def ensure_db(path: Path = DB_PATH) -> Path:
    if not Path(path).exists():
        build(Path(path))
    return Path(path)


if __name__ == "__main__":
    p = build()
    c = sqlite3.connect(p)
    for t in ("categories", "products", "customers", "employees", "orders", "order_items"):
        print(f"{t:12s}", c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
    print("built", p)
