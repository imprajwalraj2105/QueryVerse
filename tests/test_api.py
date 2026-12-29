import json

import pytest
from fastapi.testclient import TestClient

from app import connections, generator, main, sources, vault

H = {"X-QueryVerse": "1"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Runs against throwaway databases and logs, never the real ones."""
    path = tmp_path / "demo.sqlite"
    sources.seed_sql(path)
    import mongomock
    db = mongomock.MongoClient().shop
    sources.seed_mongo(db)
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(main, "SECURITY_MODE", "confirm")
    saved = {}
    monkeypatch.setattr(vault, "available", lambda: True)
    monkeypatch.setattr(vault, "load", saved.get)
    monkeypatch.setattr(vault, "save", lambda k, v: saved.__setitem__(k, v) or True)
    monkeypatch.setattr(vault, "forget", lambda k: saved.pop(k, None))
    conn = connections.Connections({
        "s": sources.SQLSource("s", "s", f"sqlite:///{path.as_posix()}", "sqlite", True),
        "m": sources.MongoSource("m", "m", db, True)})
    conn.key, conn.saved = "gsk_test", saved
    monkeypatch.setattr(main, "CONN", conn)
    return TestClient(main.app, base_url="http://localhost", headers=H)


def check(api, query, source="s"):
    return api.post("/api/check", json={"source": source, "query": query}).json()


def run(api, plan, confirm=""):
    return api.post("/api/run", json={"id": plan["id"], "confirm": confirm})


def count(api, table):
    return run(api, check(api, f"SELECT COUNT(*) FROM {table}")).json()["rows"][0][0]


def test_read_with_percent(api):
    assert run(api, check(api, "SELECT name FROM customers WHERE name LIKE 'A%'")).json()["rows"]


def test_destructive_needs_exact_name_and_runs_once(api):
    p = check(api, "DELETE FROM orders WHERE id <= 5")
    assert p["impact"] == 5 and any("order_items" in w for w in p["warnings"])
    assert run(api, p).status_code == 403
    assert run(api, p, "confirm").status_code == 403
    assert count(api, "orders") == 60
    assert run(api, p, "orders").json()["affected"] == 5
    assert run(api, p, "orders").status_code == 410
    assert count(api, "orders") == 55


def test_drop(api):
    p = check(api, "DROP TABLE order_items")
    assert run(api, p, "order_items").status_code == 200
    assert "blocked" in check(api, "SELECT * FROM order_items")


def test_stops_if_more_rows_match(api):
    p = check(api, "DELETE FROM customers WHERE city = 'Atlantis'")
    assert p["impact"] == 0
    run(api, check(api, "INSERT INTO customers (name, city) VALUES ('X', 'Atlantis')"), "confirm")
    assert run(api, p, "customers").status_code == 409
    assert count(api, "customers") == 13


def test_read_connection_refuses_writes(api):
    with pytest.raises(Exception, match="readonly"):
        main.CONN.sources["s"]._read("DELETE FROM order_items")


def test_read_only_mode(api, monkeypatch):
    monkeypatch.setattr(main, "SECURITY_MODE", "read_only")
    assert "read-only" in check(api, "DELETE FROM orders")["blocked"]


def test_other_sites_are_refused(api):
    assert TestClient(main.app, base_url="http://localhost").post(
        "/api/check", json={"source": "s", "query": "SELECT 1"}).status_code == 403
    assert TestClient(main.app, base_url="http://evil.test", headers=H).get("/api/state").status_code == 400


def test_mongo_delete(api):
    p = check(api, json.dumps({"operation": "delete_many", "collection": "orders", "filter": {"_id": {"$lte": 5}}}), "m")
    assert p["impact"] == 5
    assert run(api, p).status_code == 403
    assert run(api, p, "orders").json()["affected"] == 5


def test_repairs_wrong_column_once(api, monkeypatch):
    seen = []

    def fake(source, question, key, failed=None, language="en"):
        seen.append(failed)
        return {"query": "SELECT name FROM customers" if failed else "SELECT nme FROM customers",
                "explanation": "", "clarification": None}
    monkeypatch.setattr(generator, "generate", fake)
    r = api.post("/api/generate", json={"source": "s", "question": "names"}).json()
    assert r["level"] == "read" and "nme" in seen[1][1]


def test_prompt_has_structure_but_no_rows(api):
    for s in main.CONN.sources.values():
        text = json.dumps(generator.build_messages(s, "hi"))
        assert "customer_id" in text and "Aarav" not in text and "Bengaluru" not in text


def fake_groq(monkeypatch, handler):
    """The real client, with only the network replaced."""
    import httpx
    import openai
    monkeypatch.setattr(generator, "OpenAI", lambda **k: openai.OpenAI(
        api_key=k["api_key"], base_url=k["base_url"], max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler))))


def test_mongo_answer_from_model(api, monkeypatch):
    import httpx
    answer = {"query": {"operation": "aggregate", "collection": "orders", "pipeline": [
        {"$match": {"order_date": {"$gte": {"$date": "2000-01-01T00:00:00Z"}}}},
        {"$group": {"_id": "$status", "n": {"$sum": 1}}}]}, "explanation": "ok", "clarification": None}
    fake_groq(monkeypatch, lambda r: httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": [{
            "index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(answer)}}]}))
    p = api.post("/api/generate", json={"source": "m", "question": "orders per status"}).json()
    assert p["level"] == "read"
    result = run(api, p).json()
    n = result["columns"].index("n")
    assert sum(row[n] for row in result["rows"]) == 60


def test_only_the_groq_key_goes_to_groq(api, monkeypatch):
    import httpx
    seen = []
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")

    def handler(request):
        seen.append((request.url.host, request.headers["authorization"]))
        return httpx.Response(429, json={"error": {"message": "x"}})
    fake_groq(monkeypatch, handler)
    r = api.post("/api/generate", json={"source": "s", "question": "hi"})
    assert "Groq's rate limit" in r.json()["detail"]
    assert seen == [("api.groq.com", "Bearer gsk_test")]


def test_missing_key_says_what_to_do(api, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    main.CONN.key = ""
    r = api.post("/api/generate", json={"source": "s", "question": "hi"})
    assert r.status_code == 503 and "Groq key" in r.json()["detail"]


# ---------------------------------------------------------------- signing in

def fake_mysql(monkeypatch, tmp_path, good="right"):
    """MySQL that accepts one password. Opened databases are backed by SQLite."""
    import pymysql
    hosts = []

    class Con:
        def cursor(self): return self
        def execute(self, _): pass
        def fetchall(self): return [("shop",), ("mysql",), ("sys",)]
        def close(self): pass

    def connect(host, password, **_):
        hosts.append(host)
        if password != good:
            raise pymysql.err.OperationalError(1045, "Access denied for user 'bob' (using password: YES)")
        return Con()
    monkeypatch.setattr(connections.pymysql, "connect", connect)
    path = tmp_path / "mysql.sqlite"
    sources.seed_sql(path)
    real = sources.SQLSource
    monkeypatch.setattr(connections, "SQLSource", lambda id, label, url, dialect, **k: real(
        id, label, f"sqlite:///{path.as_posix()}", "sqlite", **k))
    return hosts


LOGIN = {"user": "bob", "password": "right", "port": 3306}


def test_mysql_sign_in_open_and_sign_out(api, monkeypatch, tmp_path):
    hosts = fake_mysql(monkeypatch, tmp_path)
    assert api.post("/api/mysql/open", json={"database": "shop"}).status_code == 400
    bad = api.post("/api/mysql/login", json={**LOGIN, "password": "wrong"})
    assert bad.status_code == 400 and "username and password" in bad.json()["detail"]
    r = api.post("/api/mysql/login", json=LOGIN)
    assert r.json()["mysql"]["databases"] == ["shop"] and "right" not in r.text
    assert api.post("/api/mysql/open", json={"database": "mysql"}).status_code == 400
    assert api.post("/api/mysql/open", json={"database": "shop"}).json()["sources"][0]["id"] == "mysql"
    p = check(api, "SELECT 1", "mysql")
    assert "look only" in check(api, "DELETE FROM orders", "mysql")["blocked"]
    assert main.CONN.saved == {}
    assert not api.post("/api/mysql/logout", json={}).json()["mysql"]["signed_in"]
    assert run(api, p).status_code == 410
    assert api.get("/api/schema/mysql").status_code == 404
    assert set(hosts) == {"127.0.0.1"}


def test_approval_ends_when_access_changes(api, monkeypatch, tmp_path):
    fake_mysql(monkeypatch, tmp_path)
    api.post("/api/mysql/login", json=LOGIN)
    api.post("/api/mysql/open", json={"database": "shop", "allow_changes": True})
    p = check(api, "DELETE FROM orders WHERE id = 1", "mysql")
    assert p["impact"] == 1
    api.post("/api/mysql/open", json={"database": "shop", "allow_changes": False})
    assert run(api, p, "orders").status_code == 410


def test_another_computer_cannot_be_chosen(api, monkeypatch, tmp_path):
    hosts = fake_mysql(monkeypatch, tmp_path)
    api.post("/api/mysql/login", json={**LOGIN, "host": "10.0.0.9"})
    assert set(hosts) == {"127.0.0.1"}


def test_remember_restores_and_sign_out_forgets(api, monkeypatch, tmp_path):
    fake_mysql(monkeypatch, tmp_path)
    api.post("/api/mysql/login", json={**LOGIN, "remember": True})
    api.post("/api/mysql/open", json={"database": "shop"})
    again = connections.Connections({})
    again.restore()
    assert "mysql" in again.sources and not again.sources["mysql"].allow_changes
    api.post("/api/mysql/logout", json={})
    assert "mysql" not in main.CONN.saved


def test_wrong_kind_of_ai_key_is_never_sent(api, monkeypatch):
    monkeypatch.setattr(connections.openai, "OpenAI", lambda **k: pytest.fail("sent"))
    assert "gsk_" in api.post("/api/ai/key", json={"key": "sk-openai"}).json()["detail"]


def test_mongo_error_hides_the_address(api, monkeypatch):
    r = api.post("/api/mongo/connect", json={"uri": "mongodb://bob:hunter2@bad:port", "database": "x"})
    assert r.status_code == 400 and "hunter2" not in r.text


def test_demo_samples_work_without_a_key(api, monkeypatch):
    main.CONN.key = ""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    for id, old in (("demo_sql", "s"), ("demo_mongo", "m")):
        main.CONN.sources[id] = main.CONN.sources[old]
        main.CONN.sources[id].id = id
        levels = []
        for i in range(4):
            p = api.post("/api/sample", json={"source": id, "index": i}).json()
            levels.append(p["level"])
            if p["level"] == "read":
                assert run(api, p).json()["rows"]
        assert levels == ["read", "read", "write", "destructive"]
