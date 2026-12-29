"""Creates a new MySQL database on this computer and fills it with the demo shop.

Run: .\\.venv\\Scripts\\python.exe -m scripts.create_mysql_test_db
Stops without changing anything if that database already exists.
"""
import getpass
import re
import sys

import pymysql

from app.config import MYSQL_HOST, env
from app.sources import CITIES, NAMES, PRODUCTS, demo_orders

TABLES = {
    "customers": "id INT PRIMARY KEY AUTO_INCREMENT, name VARCHAR(100), email VARCHAR(200), city VARCHAR(100)",
    "products": "id INT PRIMARY KEY AUTO_INCREMENT, name VARCHAR(100), category VARCHAR(50), price DECIMAL(10,2)",
    "orders": "id INT PRIMARY KEY AUTO_INCREMENT, customer_id INT, order_date DATE, status VARCHAR(20), "
              "FOREIGN KEY (customer_id) REFERENCES customers(id)",
    "order_items": "order_id INT, product_id INT, quantity INT, unit_price DECIMAL(10,2), "
                   "PRIMARY KEY (order_id, product_id), "
                   "FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE, "
                   "FOREIGN KEY (product_id) REFERENCES products(id)",
}


def main():
    name = input("Name for the new database: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        sys.exit("The name may only contain letters, numbers and underscores.")
    user = input("MySQL username that can create databases [root]: ").strip() or "root"
    con = pymysql.connect(host=MYSQL_HOST, port=int(env("MYSQL_PORT", "3306")), user=user,
                          password=getpass.getpass("Its password (hidden): "), charset="utf8mb4")
    cur = con.cursor()
    try:
        cur.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
    except pymysql.err.ProgrammingError as e:
        if e.args[0] == 1007:
            sys.exit(f"{name} already exists. Nothing was changed.")
        raise
    con.select_db(name)
    for table, columns in TABLES.items():
        cur.execute(f"CREATE TABLE {table} ({columns})")
    cur.executemany("INSERT INTO customers VALUES (%s,%s,%s,%s)", [
        (i, n, n.split()[0].lower() + "@example.com", CITIES[i % len(CITIES)]) for i, n in enumerate(NAMES, 1)])
    cur.executemany("INSERT INTO products VALUES (%s,%s,%s,%s)", [(i, *p) for i, p in enumerate(PRODUCTS, 1)])
    for i, c, d, s, items in demo_orders():
        cur.execute("INSERT INTO orders VALUES (%s,%s,%s,%s)", (i, c, d.date(), s))
        cur.executemany("INSERT INTO order_items VALUES (%s,%s,%s,%s)",
                        [(i, p, q, PRODUCTS[p - 1][2]) for p, q in items])
    con.commit()
    print(f"Created {name} with {len(TABLES)} tables.")


if __name__ == "__main__":
    main()
