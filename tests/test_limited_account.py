import pytest

from scripts import create_limited_account as script


class FakeMySQL:
    def __init__(self, exists=(), fail=""):
        self.ran, self.fail, self.rows = [], fail, [(1,), None if not exists else (1,)]

    def cursor(self):
        return self

    def close(self):
        pass

    def fetchone(self):
        return self.rows.pop(0)

    def execute(self, sql, args=None):
        self.ran.append(sql)
        if self.fail and sql.startswith(self.fail):
            raise RuntimeError("refused")


def start(monkeypatch, db, changes=""):
    answers = iter(["", "my_shop", "", changes])
    monkeypatch.setattr(script, "connect", lambda *a: db)
    monkeypatch.setattr(script.getpass, "getpass", lambda _: "abcdef123456")
    monkeypatch.setattr("builtins.input", lambda _: next(answers))


@pytest.mark.parametrize("answer,can_change", [("", False), ("yes", True)])
def test_grants_one_database_only(monkeypatch, answer, can_change):
    db = FakeMySQL()
    start(monkeypatch, db, answer)
    script.main()
    grants = [q for q in db.ran if q.startswith("GRANT")]
    assert len(grants) == 1 and r" ON `my\_shop`.* TO 'queryverse'@'localhost'" in grants[0]
    assert ("DELETE" in grants[0]) == can_change


def test_failure_removes_the_new_account(monkeypatch):
    db = FakeMySQL(fail="GRANT")
    start(monkeypatch, db)
    with pytest.raises(SystemExit, match="removed again"):
        script.main()
    assert db.ran[-1].startswith("DROP USER 'queryverse'")


def test_existing_account_is_left_alone(monkeypatch):
    db = FakeMySQL(exists=True)
    start(monkeypatch, db)
    with pytest.raises(SystemExit, match="already exists"):
        script.main()
    assert not any(q.startswith(("CREATE", "GRANT", "DROP")) for q in db.ran)
