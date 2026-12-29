"""Decides what a query may do. Pure code: the AI model has no say here.

Every query becomes read, write or destructive, or raises Blocked. Anything
not recognised is blocked.
"""
import json
from dataclasses import dataclass, field
from datetime import datetime

import sqlglot
from bson import ObjectId
from sqlglot import exp

READ, WRITE, DESTRUCTIVE = "read", "write", "destructive"


class Blocked(Exception):
    pass


@dataclass
class Verdict:
    level: str
    action: str
    query: object            # canonical form; this is what gets executed
    display: str
    target: str | None = None
    count: object = None     # query that counts the affected rows
    count_cap: int | None = None
    warnings: list = field(default_factory=list)
    shell: str | None = None


# ---------------------------------------------------------------- SQL

BLOCKED_FUNCTIONS = {
    "sleep", "benchmark", "load_file", "get_lock", "release_lock",
    "release_all_locks", "is_free_lock", "is_used_lock", "master_pos_wait",
    "source_pos_wait", "load_extension", "readfile", "writefile", "edit",
    "fts3_tokenizer", "sys_exec", "sys_eval",
}
CHANGES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create,
           exp.Alter, exp.TruncateTable, exp.Command, exp.Into, exp.Lock)


def check_sql(text, dialect, tables, max_rows=200):
    if "/*!" in text or "/*+" in text:
        raise Blocked("Executable comments (/*! or /*+) aren't allowed.")
    try:
        statements = [s for s in sqlglot.parse(text, read=dialect) if s]
    except sqlglot.errors.SqlglotError as e:
        raise Blocked(f"This isn't valid {dialect} SQL: {str(e).splitlines()[0]}")
    if len(statements) != 1:
        raise Blocked("Only one statement can run at a time.")
    tree = statements[0]

    for fn in tree.find_all(exp.Func):
        name = (fn.name if isinstance(fn, exp.Anonymous) else fn.sql_name()).lower()
        if name in BLOCKED_FUNCTIONS:
            raise Blocked(f"The function {name.upper()}() isn't allowed.")

    if tree.find(exp.Returning):      # it makes the affected-row count unreliable
        raise Blocked("RETURNING isn't allowed. Read the rows first, then change them.")

    if isinstance(tree, exp.Query):
        if any(tree.find(kind) for kind in CHANGES):
            raise Blocked("This read query contains a write, file export or lock.")
        _known_tables(tree, tables)
        tree = _limit(tree, max_rows)
        return _sql_verdict(tree, dialect, READ, "SELECT")

    if isinstance(tree, exp.Insert):
        _known_tables(tree, tables)
        return _sql_verdict(tree, dialect, WRITE, "INSERT", _table_name(tree.this))

    if isinstance(tree, (exp.Update, exp.Delete)):
        _known_tables(tree, tables)
        action = "UPDATE" if isinstance(tree, exp.Update) else "DELETE"
        table = tree.this
        complex_args = ("with", "with_", "from", "from_", "using", "tables")
        if (not isinstance(table, exp.Table) or table.args.get("joins")
                or any(tree.args.get(a) for a in complex_args)):
            raise Blocked(f"{action} across several tables is blocked because the "
                          "affected rows can't be counted first. Use one table with a WHERE.")
        where = tree.args.get("where")
        count = exp.select(exp.alias_(exp.Count(this=exp.Star()), "n")).from_(table.copy())
        if where:
            count = count.where(where.this.copy())
        level = WRITE if action == "UPDATE" and where else DESTRUCTIVE
        v = _sql_verdict(tree, dialect, level, action, table.name)
        v.count = count.sql(dialect=dialect, comments=False)
        if not where:
            v.warnings.append(f"No WHERE condition: this affects every row in {table.name}.")
        return v

    if isinstance(tree, (exp.TruncateTable, exp.Drop)):
        found = list(tree.find_all(exp.Table))
        if isinstance(tree, exp.Drop):
            kind = str(tree.args.get("kind") or "").upper()
            if kind not in ("TABLE", "VIEW"):
                raise Blocked(f"DROP {kind or 'of this kind'} is always blocked.")
            action = f"DROP {kind}"
        else:
            if dialect == "sqlite":
                raise Blocked("SQLite has no TRUNCATE. Use DELETE without a WHERE.")
            action = "TRUNCATE"
        if len(found) != 1:
            raise Blocked(f"{action} works on one table at a time.")
        _known_tables(tree, tables)
        v = _sql_verdict(tree, dialect, DESTRUCTIVE, action, found[0].name)
        v.count = exp.select(exp.alias_(exp.Count(this=exp.Star()), "n")).from_(
            found[0].copy()).sql(dialect=dialect, comments=False)
        v.warnings.append(f"{action} can't be undone.")
        return v

    if isinstance(tree, exp.Alter):
        if str(tree.args.get("kind") or "").upper() != "TABLE":
            raise Blocked("Only ALTER TABLE is supported.")
        _known_tables(tree, tables)
        v = _sql_verdict(tree, dialect, DESTRUCTIVE, "ALTER TABLE", _table_name(tree.this))
        v.warnings.append("Changing a table's structure can lose data and can't be undone.")
        return v

    if isinstance(tree, exp.Create):
        kind = str(tree.args.get("kind") or "").upper()
        if kind not in ("TABLE", "VIEW", "INDEX") or tree.args.get("replace"):
            raise Blocked("Only plain CREATE TABLE, VIEW or INDEX is supported.")
        name = _table_name(tree.this)
        _known_tables(tree, set(tables) | ({name} if kind != "INDEX" else set()))
        return _sql_verdict(tree, dialect, WRITE, f"CREATE {kind}", name)

    word = text.strip().split()[0].upper() if text.strip() else "This"
    raise Blocked(f"{word} statements are always blocked.")


def _sql_verdict(tree, dialect, level, action, target=None):
    sql = tree.sql(dialect=dialect, comments=False)
    return Verdict(level, action, sql, tree.sql(dialect=dialect, pretty=True, comments=False), target)


def _table_name(node):
    table = node if isinstance(node, exp.Table) else node.find(exp.Table)
    if table is None or not table.name:
        raise Blocked("Couldn't tell which table this changes.")
    return table.name


def _known_tables(tree, tables):
    known = {t.lower() for t in tables}
    ctes = {c.alias.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if t.db or t.catalog:
            raise Blocked(f"Other databases are off limits: {t.sql()}.")
        if not t.name or not isinstance(t.this, exp.Identifier):
            raise Blocked("Table functions aren't allowed.")
        if t.name.lower() not in known | ctes:
            raise Blocked(f"There is no table named {t.name} in this database.")


def _limit(tree, max_rows):
    """Cap rows. One extra row is fetched so the UI can say there are more."""
    current = tree.args.get("limit")
    if current is not None:
        try:
            if int(current.expression.name) <= max_rows:
                return tree
        except (AttributeError, ValueError):
            pass
        inner = tree
        return exp.select("*").from_(inner.subquery("capped")).limit(max_rows + 1)
    return tree.limit(max_rows + 1)


# ---------------------------------------------------------------- MongoDB

FIELDS = {
    "find": {"filter", "projection", "sort", "limit", "skip"},
    "aggregate": {"pipeline"},
    "count_documents": {"filter"},
    "distinct": {"field", "filter"},
    "insert_one": {"document"},
    "insert_many": {"documents"},
    "update_one": {"filter", "update"},
    "update_many": {"filter", "update"},
    "delete_one": {"filter"},
    "delete_many": {"filter"},
    "drop": set(),
}
BLOCKED_OPERATORS = {"$where", "$function", "$accumulator", "$out", "$merge"}
STAGES = {
    "$match", "$project", "$group", "$sort", "$limit", "$skip", "$unwind",
    "$lookup", "$count", "$addFields", "$set", "$unset", "$sortByCount",
    "$facet", "$bucket", "$bucketAuto", "$replaceRoot", "$replaceWith",
    "$sample", "$unionWith", "$graphLookup",
}


def check_mongo(text, collections, max_rows=200):
    try:
        q = json.loads(text) if isinstance(text, str) else text
    except json.JSONDecodeError as e:
        raise Blocked(f"The query isn't valid JSON: {e.msg} (line {e.lineno}).")
    if not isinstance(q, dict):
        raise Blocked("The query must be a JSON object.")
    q = {k: v for k, v in q.items() if v is not None}
    op, coll = q.get("operation"), q.get("collection")
    if op not in FIELDS:
        raise Blocked(f"The operation {op!r} isn't allowed.")
    if not isinstance(coll, str) or (coll not in collections and not op.startswith("insert")):
        raise Blocked(f"There is no collection named {coll}.")
    if coll.startswith("system.") or "$" in coll or not coll:
        raise Blocked("System collections are off limits.")
    extra = set(q) - FIELDS[op] - {"operation", "collection"}
    if extra:
        raise Blocked(f"{op} doesn't accept: {', '.join(sorted(extra))}.")
    for name in ("filter", "projection", "sort", "update", "document"):
        if name in q and not isinstance(q[name], dict):
            raise Blocked(f"{name} must be a JSON object.")
    for name in ("limit", "skip"):
        if name in q and (type(q[name]) is not int or q[name] < 0):
            raise Blocked(f"{name} must be a whole number, zero or more.")
    _scan(q, collections)

    if op == "aggregate":
        _stages(q.get("pipeline"))
    if op == "distinct" and not isinstance(q.get("field"), str):
        raise Blocked("distinct needs a field name.")
    if op == "insert_one" and not q.get("document"):
        raise Blocked("insert_one needs a document.")
    if op == "insert_many":
        docs = q.get("documents")
        if not isinstance(docs, list) or not docs or not all(isinstance(d, dict) for d in docs):
            raise Blocked("insert_many needs a list of documents.")
    if op.startswith("update"):
        if not q.get("update") or not all(k.startswith("$") for k in q["update"]):
            raise Blocked("Updates must use operators such as $set.")

    level = (WRITE if op.startswith(("insert", "update")) else
             DESTRUCTIVE if op.startswith("delete") or op == "drop" else READ)
    v = Verdict(level, op, q, json.dumps(q, indent=2, ensure_ascii=False),
                None if level == READ else coll, shell=to_shell(q))
    if op.startswith(("update", "delete")) or op == "drop":
        v.count = {"operation": "count_documents", "collection": coll,
                   "filter": q.get("filter", {})}
        v.count_cap = 1 if op.endswith("_one") else None
        if op.endswith("_many") and not q.get("filter"):
            v.level = DESTRUCTIVE
            v.warnings.append(f"No filter: this affects every document in {coll}.")
    if op.startswith("delete") or op == "drop":
        v.warnings.append(f"{op} can't be undone.")
    return v


def _scan(value, collections):
    if isinstance(value, list):
        for item in value:
            _scan(item, collections)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in BLOCKED_OPERATORS:
                raise Blocked(f"The operator {key} isn't allowed.")
            if key in ("$lookup", "$graphLookup", "$unionWith"):
                source = item if isinstance(item, str) else (
                    item.get("from") or item.get("coll") if isinstance(item, dict) else None)
                if source not in collections:
                    raise Blocked(f"There is no collection named {source}.")
            _scan(item, collections)


def _stages(pipeline):
    if not isinstance(pipeline, list):
        raise Blocked("aggregate needs a pipeline list.")
    for stage in pipeline:
        if not isinstance(stage, dict) or len(stage) != 1 or next(iter(stage)) not in STAGES:
            raise Blocked(f"This pipeline stage isn't allowed: {json.dumps(stage)[:80]}")


def decode(value):
    """Turn {"$oid": ...} and {"$date": ...} into real values."""
    if isinstance(value, list):
        return [decode(v) for v in value]
    if isinstance(value, dict):
        try:
            if set(value) == {"$oid"}:
                return ObjectId(value["$oid"])
            if set(value) == {"$date"}:
                d = datetime.fromisoformat(value["$date"].replace("Z", "+00:00"))
                return (d - d.utcoffset()).replace(tzinfo=None) if d.tzinfo else d
        except Exception:
            raise Blocked(f"Bad value: {json.dumps(value)}")
        return {k: decode(v) for k, v in value.items()}
    return value


def to_shell(q):
    js = lambda v: json.dumps(v, ensure_ascii=False)
    op = q["operation"]
    base = f"db.getCollection({js(q['collection'])})"
    names = {"count_documents": "countDocuments"}
    camel = names.get(op, op.split("_")[0] + "".join(p.title() for p in op.split("_")[1:]))
    args = {
        "find": [q.get("filter", {})] + ([q["projection"]] if q.get("projection") else []),
        "aggregate": [q.get("pipeline", [])],
        "distinct": [q.get("field"), q.get("filter", {})],
        "insert_one": [q.get("document")], "insert_many": [q.get("documents")],
        "update_one": [q.get("filter", {}), q.get("update")],
        "update_many": [q.get("filter", {}), q.get("update")],
        "drop": [],
    }.get(op, [q.get("filter", {})])
    out = f"{base}.{camel}({', '.join(js(a) for a in args)})"
    for extra in ("sort", "skip", "limit"):
        if op == "find" and q.get(extra):
            out += f".{extra}({js(q[extra])})"
    return out
