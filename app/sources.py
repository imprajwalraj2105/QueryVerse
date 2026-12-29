"""Databases: reading their structure, counting impact and running checked queries."""
import random
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

import mongomock
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.pool import NullPool

from . import guard
from .config import MAX_ROWS, ROOT, TIMEOUT


class ImpactChanged(Exception):
    pass


def plain(v):
    """Make a database value safe to send as JSON."""
    if isinstance(v, bool) or v is None or isinstance(v, (float, str)):
        return v
    if isinstance(v, int):
        return v if abs(v) < 2**53 else str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return "0x" + bytes(v[:32]).hex() + ("..." if len(v) > 32 else "")
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [plain(x) for x in v]
    if isinstance(v, Decimal):
        return str(v)
    return str(v)


def table_result(columns, rows):
    return {"columns": columns, "rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}


class SQLSource:
    kind = "sql"

    def __init__(self, id, label, url, dialect, demo=False, allow_changes=True):
        self.allow_changes = allow_changes
        self.id, self.label, self.dialect, self.demo = id, label, dialect, demo
        args = {"connect_timeout": 5, "read_timeout": TIMEOUT + 5} if dialect == "mysql" else {}
        self.engine = create_engine(url, poolclass=NullPool, connect_args=args)
        self._schema = None
        if dialect == "sqlite":
            event.listen(self.engine, "connect",
                         lambda c, _: c.execute("PRAGMA foreign_keys=ON"))

    def schema(self, refresh=False):
        if self._schema is None or refresh:
            insp = inspect(self.engine)
            views = set(insp.get_view_names())
            result = {}
            for name in insp.get_table_names() + sorted(views):
                pk = set() if name in views else set(insp.get_pk_constraint(name)["constrained_columns"])
                result[name] = {
                    "view": name in views,
                    "fields": [{"name": c["name"], "type": str(c["type"]), "key": c["name"] in pk}
                               for c in insp.get_columns(name)],
                    "links": [] if name in views else [
                        {"fields": f["constrained_columns"], "to": f["referred_table"],
                         "to_fields": f["referred_columns"],
                         "cascade": (f.get("options") or {}).get("ondelete", "").upper()}
                        for f in insp.get_foreign_keys(name)],
                }
            self._schema = result
        return self._schema

    def _run(self, conn, sql):
        # no_parameters stops the driver from treating % in LIKE as a placeholder
        return conn.execution_options(no_parameters=True).exec_driver_sql(sql)

    def _read(self, sql):
        with self.engine.connect() as conn:
            raw = conn.connection.driver_connection
            # Second lock: even if the guard missed something, the database refuses writes.
            if self.dialect == "mysql":
                self._run(conn, "SET SESSION TRANSACTION READ ONLY")
                self._run(conn, f"SET SESSION MAX_EXECUTION_TIME={TIMEOUT * 1000}")
                conn.commit()
            else:
                self._run(conn, "PRAGMA query_only=ON")
                stop = datetime.now() + timedelta(seconds=TIMEOUT)
                raw.set_progress_handler(lambda: int(datetime.now() > stop), 10000)
            res = self._run(conn, sql)
            columns = list(res.keys())
            return columns, [[plain(v) for v in r] for r in res.fetchmany(MAX_ROWS + 1)]

    def check(self, text):
        v = guard.check_sql(text, self.dialect, self.schema(), MAX_ROWS)
        if v.action in ("DELETE", "TRUNCATE", "DROP TABLE"):
            for name, info in self.schema().items():
                for link in info["links"]:
                    if link["to"].lower() == v.target.lower() and link["cascade"] in ("CASCADE", "SET NULL"):
                        what = "deleted" if link["cascade"] == "CASCADE" else "unlinked"
                        v.warnings.append(f"Linked rows in {name} will also be {what}. "
                                          "They aren't in the count.")
        return v

    def explain(self, v):
        """Ask the database to plan a read, which catches wrong column names."""
        if v.level == guard.READ:
            self._read(("EXPLAIN " if self.dialect == "mysql" else "EXPLAIN QUERY PLAN ") + v.query)

    def impact(self, v):
        return int(self._read(v.count)[1][0][0]) if v.count else None

    def execute(self, v, expected):
        if v.level == guard.READ:
            return table_result(*self._read(v.query))
        with self.engine.connect() as conn:
            if self.dialect == "mysql":
                self._run(conn, f"SET SESSION innodb_lock_wait_timeout={TIMEOUT}")
                self._run(conn, f"SET SESSION lock_wait_timeout={TIMEOUT}")
                conn.commit()
            res = self._run(conn, v.query)
            if expected is not None and res.rowcount > expected:
                conn.rollback()
                if v.action in ("UPDATE", "DELETE"):
                    raise ImpactChanged
            affected = res.rowcount
            conn.commit()
        self._schema = None
        return {"affected": affected if v.action in ("INSERT", "UPDATE", "DELETE") else expected}


class MongoSource:
    kind, dialect = "mongo", "mongodb"

    def __init__(self, id, label, db, demo=False, allow_changes=True):
        self.allow_changes = allow_changes
        self.id, self.label, self.db, self.demo = id, label, db, demo
        self._schema = None

    def schema(self, refresh=False):
        """MongoDB has no fixed schema, so infer one from up to 50 documents each."""
        if self._schema is None or refresh:
            result = {}
            for name in sorted(self.db.list_collection_names()):
                if name.startswith("system."):
                    continue
                types = defaultdict(set)
                for doc in self.db[name].find().limit(50):
                    self._walk(doc, "", types)
                result[name] = {"view": False, "links": [], "fields": [
                    {"name": k, "type": " or ".join(sorted(t)), "key": k == "_id"}
                    for k, t in types.items()]}
            self._schema = result
        return self._schema

    def _walk(self, value, path, types):
        if isinstance(value, dict):
            if path:
                types[path].add("object")
            for k, v in value.items():
                self._walk(v, f"{path}.{k}" if path else k, types)
        elif isinstance(value, list):
            types[path].add("array")
            for item in value[:5]:
                if isinstance(item, dict):
                    for k, v in item.items():
                        self._walk(v, f"{path}.{k}", types)
                else:
                    types[path].add(f"array of {type(item).__name__}")
        else:
            types[path].add({"datetime": "date", "str": "string", "NoneType": "null"}
                            .get(type(value).__name__, type(value).__name__))

    def check(self, text):
        v = guard.check_mongo(text, self.schema(), MAX_ROWS)
        guard.decode(v.query)
        return v

    def explain(self, v):
        if v.level == guard.READ:
            self.execute(v, None)

    def impact(self, v):
        if not v.count:
            return None
        n = self.db[v.count["collection"]].count_documents(guard.decode(v.count["filter"]))
        return min(n, v.count_cap) if v.count_cap else n

    def execute(self, v, expected):
        q = guard.decode(v.query)
        op, coll, where = q["operation"], self.db[q["collection"]], q.get("filter", {})
        cap = MAX_ROWS + 1
        if op == "find":
            cur = coll.find(where, q.get("projection"))
            if q.get("sort"):
                cur = cur.sort(list(q["sort"].items()))
            return self._docs(cur.skip(q.get("skip", 0)).limit(min(q.get("limit") or cap, cap)))
        if op == "aggregate":
            return self._docs(coll.aggregate(q["pipeline"] + [{"$limit": cap}]))
        if op == "count_documents":
            return table_result(["count"], [[coll.count_documents(where)]])
        if op == "distinct":
            values = coll.distinct(q["field"], where)
            return table_result([q["field"]], [[plain(x)] for x in values[:cap]])

        if op == "insert_one":
            coll.insert_one(q["document"])
            n = 1
        elif op == "insert_many":
            n = len(coll.insert_many(q["documents"]).inserted_ids)
        elif op.startswith("update"):
            n = getattr(coll, op)(where, q["update"]).matched_count
        elif op.startswith("delete"):
            n = getattr(coll, op)(where).deleted_count
        else:
            coll.drop()
            n = expected
        self._schema = None
        return {"affected": n}

    def _docs(self, docs):
        docs = [plain(d) for d in docs]
        columns = list(dict.fromkeys(k for d in docs for k in d))
        return table_result(columns, [[d.get(c) for c in columns] for d in docs])


# ---------------------------------------------------------------- demo data

DEMO_SQL = ROOT / "data" / "demo.sqlite"
NAMES = ["Aarav Shah", "Diya Rao", "Kabir Nair", "Meera Iyer", "Rohan Das", "Sara Khan",
         "Vikram Joshi", "Ananya Gupta", "Ishaan Reddy", "Priya Menon", "Neha Patil", "Arjun Singh"]
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Chennai", "Pune"]
PRODUCTS = [("Mechanical keyboard", "Accessories", 4500), ("Wireless mouse", "Accessories", 1200),
            ("27 inch monitor", "Displays", 18500), ("USB-C dock", "Accessories", 6900),
            ("Laptop stand", "Furniture", 2100), ("Desk lamp", "Furniture", 1600),
            ("Webcam", "Video", 3800), ("Headphones", "Audio", 7200)]
STATUSES = ["delivered", "delivered", "delivered", "shipped", "pending", "cancelled"]


def demo_orders():
    r = random.Random(7)
    today = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    for i in range(1, 61):
        yield (i, r.randint(1, len(NAMES)), today - timedelta(days=r.randint(0, 180)), r.choice(STATUSES),
               [(p, r.randint(1, 3)) for p in r.sample(range(1, len(PRODUCTS) + 1), r.randint(1, 3))])


def seed_sql(path=DEMO_SQL):
    path.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
        PRAGMA foreign_keys=OFF;
        DROP TABLE IF EXISTS order_items; DROP TABLE IF EXISTS orders;
        DROP TABLE IF EXISTS products; DROP TABLE IF EXISTS customers;
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, email TEXT, city TEXT);
        CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, category TEXT, price REAL);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id),
                             order_date DATE, status TEXT);
        CREATE TABLE order_items (order_id INTEGER, product_id INTEGER, quantity INTEGER, unit_price REAL,
                                  PRIMARY KEY (order_id, product_id),
                                  FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
                                  FOREIGN KEY (product_id) REFERENCES products(id));
    """)
    for i, n in enumerate(NAMES, 1):
        con.execute("INSERT INTO customers VALUES (?,?,?,?)",
                    (i, n, n.split()[0].lower() + "@example.com", CITIES[i % len(CITIES)]))
    for i, p in enumerate(PRODUCTS, 1):
        con.execute("INSERT INTO products VALUES (?,?,?,?)", (i, *p))
    for i, c, d, s, items in demo_orders():
        con.execute("INSERT INTO orders VALUES (?,?,?,?)", (i, c, d.date().isoformat(), s))
        for p, q in items:
            con.execute("INSERT INTO order_items VALUES (?,?,?,?)", (i, p, q, PRODUCTS[p - 1][2]))
    con.commit()
    con.close()


def seed_mongo(db):
    for name in db.list_collection_names():
        db.drop_collection(name)
    db.customers.insert_many([
        {"_id": i, "name": n, "email": n.split()[0].lower() + "@example.com",
         "address": {"city": CITIES[i % len(CITIES)], "country": "India"}}
        for i, n in enumerate(NAMES, 1)])
    db.products.insert_many([{"_id": i, "name": n, "category": c, "price": p}
                             for i, (n, c, p) in enumerate(PRODUCTS, 1)])
    orders = []
    for i, c, d, s, items in demo_orders():
        lines = [{"product": PRODUCTS[p - 1][0], "quantity": q, "price": PRODUCTS[p - 1][2]} for p, q in items]
        orders.append({"_id": i, "customer_id": c, "order_date": d, "status": s, "items": lines,
                       "total": sum(x["quantity"] * x["price"] for x in lines)})
    db.orders.insert_many(orders)


def reset_demo(source):
    seed_sql() if source.kind == "sql" else seed_mongo(source.db)
    source.schema(refresh=True)


def demo_sources():
    if not DEMO_SQL.exists():
        seed_sql()
    demo = mongomock.MongoClient().shop
    seed_mongo(demo)
    return {"demo_sql": SQLSource("demo_sql", "Demo shop (SQL)", f"sqlite:///{DEMO_SQL.as_posix()}", "sqlite", True),
            "demo_mongo": MongoSource("demo_mongo", "Demo shop (MongoDB)", demo, True)}
