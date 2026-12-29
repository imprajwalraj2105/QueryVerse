import io
from datetime import datetime, time

import openpyxl
import pytest

from app import importer, main
from tests.test_api import LOGIN, api, count, fake_mysql  # noqa: F401  (api is a fixture)


def book(**sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def read(api, data, source="s", name="My%20file.xlsx"):
    return api.post(f"/api/import/read?source={source}", content=data, headers={"X-Filename": name})


def add(api, plan, *sheets):
    return api.post("/api/import/run", json={"id": plan["id"], "sheets": list(sheets)})


def rows(sql):
    return main.CONN.sources["s"]._read(sql)[1]


STAFF = [["Full Name", "Joined", "Pay (%)", "Code", "Active", "Mixed", None],
         ["Zoë", datetime(2024, 1, 2), 10, "007", True, 1, "extra"],
         [None] * 7,
         ["Li", datetime(2024, 3, 4), 2.5, "010", False, "two", None]]


def test_new_table_keeps_every_value(api):
    p = read(api, book(Sheet1=STAFF)).json()
    s = p["sheets"][0]
    assert s["new_name"] == "my_file" and s["count"] == 2
    assert s["columns"] == ["full_name", "joined", "pay", "code", "active", "mixed", "column_7"]
    assert s["rows"][0][1] == "2024-01-02"
    assert "my_file" not in main.CONN.sources["s"].schema(refresh=True)      # reading writes nothing
    r = add(api, p, {"sheet": 0, "new_name": "Staff List"})
    assert r.json()["added"] == [{"table": "staff_list", "rows": 2, "new": True}]
    assert rows("SELECT * FROM staff_list") == [
        ["Zoë", "2024-01-02", 10.0, "007", 1, "1", "extra"], ["Li", "2024-03-04", 2.5, "010", 0, "two", None]]
    assert add(api, p, {"sheet": 0, "new_name": "again"}).status_code == 410


def test_all_sheets_and_existing_table(api):
    p = read(api, book(Customers=[["Name", "CITY", "Phone"], ["Zed", "Goa", 5]], Extra=[["a"], [1], [2]])).json()
    first = p["sheets"][0]
    assert first["table"] == "customers" and first["matches"]["customers"] == ["name", "city", None]
    assert add(api, p, {"sheet": 0, "table": "customers"}, {"sheet": 1, "new_name": "extra"}).status_code == 200
    assert count(api, "customers") == 13 and count(api, "extra") == 2


def test_failure_leaves_nothing_and_can_be_retried(api):
    p = read(api, book(New=[["a"], [1]], Customers=[["id", "name"], [100, "ok"], [1, "duplicate"]])).json()
    r = add(api, p, {"sheet": 0, "new_name": "fresh"}, {"sheet": 1, "table": "customers"})
    assert r.status_code == 400 and "Nothing was added" in r.json()["detail"]
    assert "fresh" not in main.CONN.sources["s"].schema(refresh=True) and count(api, "customers") == 12
    assert add(api, p, {"sheet": 0, "new_name": "customers"}).status_code == 400      # name in use
    assert add(api, p, {"sheet": 0, "new_name": "fresh"}).status_code == 200


def test_wrong_value_names_the_cell(api):
    p = read(api, book(products=[["name", "price"], ["ok", 5], [None, None], ["bad", "cheap"]])).json()
    detail = add(api, p, {"sheet": 0, "table": "products"}).json()["detail"]
    assert "row 4" in detail and "cheap" in detail and count(api, "products") == 8


def test_many_rows(api):
    p = read(api, book(big=[["n"]] + [[i] for i in range(2500)])).json()
    add(api, p, {"sheet": 0, "new_name": "big"})
    assert rows("SELECT COUNT(*), SUM(n) FROM big") == [[2500, sum(range(2500))]]


def test_mongo(api, monkeypatch):
    data = book(customers=[["Name", "Joined", "At", "VIP"], ["Zed", datetime(2024, 1, 2), time(9, 30), None]])
    p = read(api, data, "m").json()
    db = main.CONN.sources["m"].db
    assert p["sheets"][0]["matches"]["customers"][0] == "name"
    broken = importer.targets(main.CONN.sources["m"]) and type(db.orders).insert_many
    monkeypatch.setattr(type(db.orders), "insert_many", lambda self, docs: broken(self, docs) and 1 / 0)
    assert add(api, p, {"sheet": 0, "table": "customers"}).status_code == 400
    assert db.customers.count_documents({}) == 12
    monkeypatch.undo()
    # undo also restores main.CONN, so save directly
    source = importer.save
    from app.sources import MongoSource
    m = MongoSource("m", "m", db, True)
    assert source(m, [(importer.read_workbook(data, "a.xlsx")[0], "customers", False)])[0]["rows"] == 1
    doc = db.customers.find_one({"name": "Zed"})
    assert doc["joined"] == datetime(2024, 1, 2) and doc["at"] == "09:30:00" and "vip" not in doc


def test_look_only_and_read_only_are_respected(api, monkeypatch, tmp_path):
    fake_mysql(monkeypatch, tmp_path)
    api.post("/api/mysql/login", json=LOGIN)
    api.post("/api/mysql/open", json={"database": "shop"})
    data = book(a=[["x"], [1]])
    assert "look only" in read(api, data, "mysql").json()["detail"]
    api.post("/api/mysql/open", json={"database": "shop", "allow_changes": True})
    p = read(api, data, "mysql").json()
    api.post("/api/mysql/open", json={"database": "shop", "allow_changes": False})
    assert add(api, p, {"sheet": 0, "new_name": "x"}).status_code == 410
    p = read(api, data).json()
    monkeypatch.setattr(main, "SECURITY_MODE", "read_only")
    assert add(api, p, {"sheet": 0, "new_name": "x"}).status_code == 403
    assert read(api, data).status_code == 403


def test_bad_files(api, monkeypatch):
    assert "couldn't be read" in read(api, b"nonsense").json()["detail"]
    assert ".xlsx" in read(api, b"x", name="old.xls").json()["detail"]
    assert "no rows" in read(api, book(a=[["only headings"]])).json()["detail"]
    monkeypatch.setattr(importer, "MAX_BYTES", 10)
    assert read(api, book(a=[["x"], [1]])).status_code == 413


def test_title_formulas_and_errors_are_reported():
    sheet = importer.read_workbook(book(a=[["Sales report"], [], ["item", "total"], ["x", "=1+1"], ["#N/A", 3]]), "a.xlsx")[0]
    assert sheet["columns"] == ["item", "total"] and sheet["numbers"] == [4, 5]
    text = " ".join(sheet["warnings"])
    assert "row 3" in text and "1 formula" in text and "1 cells contain" in text


@pytest.mark.parametrize("value, kind", [(3.5, int), ("x", float), (5, importer.date), (datetime(2024, 1, 1, 9), importer.date)])
def test_values_are_refused_rather_than_changed(value, kind):
    with pytest.raises((ValueError, ArithmeticError)):
        importer.fit(value, kind)


def test_mysql_table_is_valid():
    import sqlalchemy as sa
    from sqlalchemy.dialects import mysql
    from sqlalchemy.schema import CreateTable
    values = [[1], [2.5], [True], ["a"], ["a" * 20000], [datetime(2024, 1, 1, 9)]]
    table = sa.Table("order", sa.MetaData(), *(sa.Column(f"c{i}", importer.column_type(v)) for i, v in enumerate(values)))
    sql = str(CreateTable(table).compile(dialect=mysql.dialect()))
    for part in ("`order`", "BIGINT", "DOUBLE", "BOOL", "TEXT", "TEXT(16777215)", "DATETIME"):
        assert part in sql
