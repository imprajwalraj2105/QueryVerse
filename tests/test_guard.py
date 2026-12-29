import json

import pytest

from app.guard import Blocked, check_mongo, check_sql

TABLES = {"users", "orders"}


def sql(q, dialect="mysql"):
    return check_sql(q, dialect, TABLES, 200)


@pytest.mark.parametrize("q", [
    "SELECT * FROM users", "SELECT 1", "SELECT id FROM users UNION SELECT id FROM orders",
    "WITH x AS (SELECT * FROM users) SELECT * FROM x",
    "SELECT * FROM users WHERE note = 'DROP TABLE users; DELETE'",
])
def test_reads(q):
    assert sql(q).level == "read"


@pytest.mark.parametrize("q,level,action", [
    ("INSERT INTO users (id) VALUES (1)", "write", "INSERT"),
    ("UPDATE users SET a=1 WHERE id=1", "write", "UPDATE"),
    ("UPDATE users SET a=1", "destructive", "UPDATE"),
    ("DELETE FROM users WHERE id=1", "destructive", "DELETE"),
    ("delete from users", "destructive", "DELETE"),
    ("TRUNCATE TABLE users", "destructive", "TRUNCATE"),
    ("DROP TABLE users", "destructive", "DROP TABLE"),
    ("ALTER TABLE users DROP COLUMN a", "destructive", "ALTER TABLE"),
    ("CREATE TABLE t2 (id INT)", "write", "CREATE TABLE"),
])
def test_changes(q, level, action):
    v = sql(q)
    assert (v.level, v.action) == (level, action)


@pytest.mark.parametrize("q", [
    "SELECT 1; DROP TABLE users", "DROP DATABASE shop", "DROP TABLE users, orders", "DROP USER bob",
    "SELECT * FROM users INTO OUTFILE '/tmp/x'", "SELECT 1 /*! INTO OUTFILE '/tmp/x' */",
    "/*!50000 DROP TABLE users */", "SELECT SLEEP(100)", "SELECT LOAD_FILE('/etc/passwd')",
    "SELECT BENCHMARK(1e9, MD5('a'))", "SELECT * FROM mysql.user", "SELECT * FROM information_schema.tables",
    "SELECT * FROM missing", "GRANT ALL ON *.* TO bob", "SET GLOBAL general_log = 1", "CALL wipe()",
    "SELECT * FROM users FOR UPDATE", "LOAD DATA INFILE 'x' INTO TABLE users", "DELETE u FROM users u JOIN orders o",
    "DELETE FROM mysql.user", "CREATE TRIGGER t BEFORE INSERT ON users FOR EACH ROW SET @a=1",
    "EXPLAIN ANALYZE DELETE FROM users", "PREPARE s FROM 'DROP TABLE users'", "TRUNCATE TABLE users, orders", "", ";",
])
def test_blocked(q):
    with pytest.raises(Blocked):
        sql(q)


@pytest.mark.parametrize("q", [
    "PRAGMA writable_schema=1", "ATTACH DATABASE 'x' AS y", "SELECT * FROM pragma_table_info('users')",
    "SELECT load_extension('x')", "DELETE FROM users RETURNING id", "INSERT INTO users (id) VALUES (1) RETURNING id",
    "UPDATE users SET a=1 WHERE id=1 RETURNING id", "VACUUM INTO 'x'", "SELECT * FROM sqlite_master",
])
def test_blocked_sqlite(q):
    with pytest.raises(Blocked):
        sql(q, "sqlite")


def test_rows_are_capped():
    assert "LIMIT 201" in sql("SELECT * FROM users").query
    assert "LIMIT 201" in sql("SELECT * FROM users LIMIT 999999").query
    assert "LIMIT 5" in sql("SELECT * FROM users LIMIT 5").query


def test_count_uses_the_same_condition():
    assert sql("DELETE FROM users WHERE id > 5").count == "SELECT COUNT(*) AS n FROM users WHERE id > 5"


def mongo(**q):
    return check_mongo(json.dumps(q), TABLES)


def test_mongo_levels():
    assert mongo(operation="find", collection="users").level == "read"
    assert mongo(operation="update_many", collection="users", filter={"a": 1}, update={"$set": {"a": 2}}).level == "write"
    assert mongo(operation="update_many", collection="users", update={"$set": {"a": 2}}).level == "destructive"
    assert mongo(operation="delete_many", collection="users", filter={"a": 1}).level == "destructive"
    assert mongo(operation="drop", collection="users").level == "destructive"


@pytest.mark.parametrize("q", [
    dict(operation="find", collection="users", filter={"$where": "1"}),
    dict(operation="find", collection="users", filter={"$or": [{"$expr": {"$function": {}}}]}),
    dict(operation="aggregate", collection="users", pipeline=[{"$out": "x"}]),
    dict(operation="aggregate", collection="users", pipeline=[{"$lookup": {"from": "secret"}}]),
    dict(operation="aggregate", collection="users", pipeline=[{"$facet": {"a": [{"$merge": "x"}]}}]),
    dict(operation="aggregate", collection="users", pipeline=[{"$currentOp": {}}]),
    dict(operation="drop_database", collection="users"), dict(operation="find", collection="nope"),
    dict(operation="insert_one", collection="system.users", document={"a": 1}),
    dict(operation="update_many", collection="users", filter={}, update={"a": 1}),
])
def test_mongo_blocked(q):
    with pytest.raises(Blocked):
        mongo(**q)
