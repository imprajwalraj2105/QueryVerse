"""Excel import: read the sheets, show what would be added, then add it all or nothing."""
import io
import json
import re
import unicodedata
import zipfile
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from itertools import zip_longest

import sqlalchemy as sa
from bson import ObjectId
from openpyxl import load_workbook

from .config import TIMEOUT
from .sources import plain

MAX_BYTES = 25 * 1024 * 1024
MAX_IMPORT_ROWS = 100_000
MAX_COLUMNS = 200
BATCH = 1000


class ImportProblem(Exception):
    """A message that is safe and useful to show."""


# ---------------------------------------------------------------- reading the file

def clean(text, fallback=""):
    """'Order Date' -> 'order_date', so names are easy to use in queries."""
    text = re.sub("[\u200b-\u200d\ufeff]", "", str(text if text is not None else ""))      # invisible joiners
    # Vowel signs in Hindi, Kannada and other scripts are marks, which \w leaves out.
    kept = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else "_" for c in text)
    name = re.sub("_+", "_", kept).strip("_").lower()
    if name[:1].isdigit():
        name = "n_" + name
    return name[:60].strip("_") or fallback


def unique(name, taken):
    result, n = name, 2
    while result.lower() in taken:
        result, n = f"{name}_{n}", n + 1
    return result


def read_workbook(data, filename):
    if filename.lower().endswith(".xls"):
        raise ImportProblem("This is the old .xls format. Open it in Excel, save it as .xlsx, and drop that file.")
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise ImportProblem("Only Excel files (.xlsx or .xlsm) can be added.")
    try:
        values = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        # Only a second read shows formulas with no saved result. It's slow, so skip it when there are none.
        formulas = load_workbook(io.BytesIO(data), read_only=True).worksheets if _has_formulas(data) else []
        sheets, total = [], 0
        for ws, fs in zip_longest(values.worksheets, formulas):
            sheet = _read_sheet(ws, fs, MAX_IMPORT_ROWS - total)
            if sheet:
                total += len(sheet["rows"])
                sheets.append(sheet)
    except ImportProblem:
        raise
    except Exception:
        raise ImportProblem("This file couldn't be read. It may be damaged or protected with a password.")
    if not sheets:
        raise ImportProblem("There are no rows to add. Each sheet needs headings with data under them.")
    return sheets


def _has_formulas(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                tail = b""
                with z.open(name) as f:
                    while chunk := f.read(1 << 20):
                        if re.search(rb"<(\w+:)?f[\s>/]", tail + chunk):
                            return True
                        tail = chunk[-64:]
    return False


def _read_sheet(ws, fs, room):
    ws.reset_dimensions()        # some programs save a wrong sheet size, which would hide rows
    if fs:
        fs.reset_dimensions()
    grid, missing, errors = [], 0, 0
    for number, (row, frow) in enumerate(zip_longest(ws.iter_rows(), fs.iter_rows() if fs else (), fillvalue=()), 1):
        cells = []
        for cell, f in zip_longest(row, frow):
            value = cell.value if cell is not None else None
            if cell is not None and cell.data_type == "e":
                value, errors = None, errors + 1
            elif value is None and f is not None and f.data_type == "f":
                missing += 1
            cells.append(None if isinstance(value, str) and not value.strip() else value)
        while cells and cells[-1] is None:
            cells.pop()
        if cells:
            if len(cells) > MAX_COLUMNS:
                raise ImportProblem(f"The sheet {ws.title} has more than {MAX_COLUMNS} columns.")
            grid.append((number, cells))
            if len(grid) > room + 12:
                raise ImportProblem(f"This file has more than {MAX_IMPORT_ROWS:,} rows. Split it into smaller files.")
    if not grid:
        return None

    # Headings are the first row that fills most of the width, so a title above them is skipped.
    filled = [sum(v is not None for v in cells) for _, cells in grid[:10]]
    top = next(i for i, n in enumerate(filled) if n > max(filled) / 2)
    header, body = grid[top][1], grid[top + 1:]
    if not body:
        return None
    if len(body) > room:
        raise ImportProblem(f"This file has more than {MAX_IMPORT_ROWS:,} rows. Split it into smaller files.")

    width = max(len(header), *(len(cells) for _, cells in body))
    pad = lambda cells: cells + [None] * (width - len(cells))
    header, rows = pad(header), [pad(cells) for _, cells in body]
    keep = [i for i in range(width) if header[i] is not None or any(r[i] is not None for r in rows)]
    names = []
    for i in keep:
        names.append(unique(clean(header[i], f"column_{i + 1}"), set(names)))

    warnings = []
    if ws.sheet_state != "visible":
        warnings.append("This sheet is hidden in Excel.")
    if top:
        warnings.append(f"Headings were found on row {grid[top][0]}. What's above them is left out.")
    if missing:
        warnings.append(f"{missing:,} formula cells have no saved result and will be empty. "
                        "Opening the file in Excel and saving it fixes this.")
    if errors:
        warnings.append(f"{errors:,} cells contain an Excel error such as #N/A and will be empty.")
    return {"name": ws.title, "columns": names, "rows": [[r[i] for i in keep] for r in rows],
            "numbers": [n for n, _ in body], "warnings": warnings}


# ---------------------------------------------------------------- what would happen

def targets(source):
    return {name: info for name, info in source.schema().items() if not info["view"]}


def match(source, sheet, info):
    """Pair each sheet column with a field of an existing table. None means there's no place for it."""
    fields = {clean(f["name"]): f["name"] for f in info["fields"]
              if source.kind == "sql" or ("." not in f["name"] and f["name"] != "_id")}
    # MongoDB documents can take new fields; tables can't.
    return [fields.get(c, c if source.kind == "mongo" else None) for c in sheet["columns"]]


def preview(source, sheets, filename):
    existing, result = targets(source), []
    taken = {name.lower() for name in source.schema()}
    stem = clean(re.sub(r"\.\w+$", "", filename), "imported")
    for sheet in sheets:
        name = clean(sheet["name"], stem)
        if re.fullmatch(r"sheet_?\d*", name):       # Excel's default name says nothing
            name = stem
        matches = {t: match(source, sheet, info) for t, info in existing.items()}
        same = next((t for t in existing if clean(t) == name and any(matches[t])), "")
        fresh = unique(name, taken)
        taken.add(fresh.lower())
        result.append({"name": sheet["name"], "count": len(sheet["rows"]), "columns": sheet["columns"],
                       "rows": [[plain(as_text(v) if isinstance(v, (date, time, timedelta)) else v) for v in r]
                                for r in sheet["rows"][:5]],
                       "warnings": sheet["warnings"], "new_name": fresh, "table": same, "matches": matches})
    return result


# ---------------------------------------------------------------- values

def as_text(v):
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time() else v.isoformat(sep=" ")
    if isinstance(v, (date, time)):
        return v.isoformat()
    return str(v)


def column_type(values):
    """The narrowest type that holds every value unchanged. Anything mixed becomes text."""
    values = [v for v in values if v is not None]
    kinds = {type(v) for v in values}
    if kinds == {bool}:
        return sa.Boolean()
    if kinds == {int} and all(abs(v) < 2**63 for v in values):
        return sa.BigInteger()
    if kinds and kinds <= {int, float} and all(abs(v) < 2**53 for v in values if type(v) is int):
        return sa.Double()
    if kinds and kinds <= {datetime, date}:
        whole = all(type(v) is date or v.time() == time() for v in values)
        return sa.Date() if whole else sa.DateTime()
    if kinds == {time}:
        return sa.Time()
    longest = max((len(as_text(v)) for v in values), default=0)
    return sa.Text() if longest <= 16000 else sa.Text(16_777_215)      # MySQL's TEXT stops at 64 KB


def fit(v, kind):
    """Convert a cell to what the column holds. Raises ValueError instead of losing anything."""
    if v is None:
        return None
    if kind is str:
        return as_text(v)
    if kind is bool:
        words = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}
        if as_text(v).lower() not in words:
            raise ValueError
        return words[as_text(v).lower()]
    if kind in (int, float, Decimal):
        if isinstance(v, (datetime, date, time, timedelta)):
            raise ValueError
        number = Decimal(int(v)) if isinstance(v, bool) else Decimal(str(v).strip())
        if not number.is_finite() or (kind is int and number != number.to_integral_value()):
            raise ValueError
        return kind(number)
    if kind in (date, datetime):
        if isinstance(v, str):
            v = datetime.fromisoformat(v.strip())
        if not isinstance(v, date):
            raise ValueError
        if kind is datetime:
            return v if isinstance(v, datetime) else datetime.combine(v, time())
        if isinstance(v, datetime):
            if v.time() != time():
                raise ValueError
            return v.date()
        return v
    if kind is time:
        v = time.fromisoformat(v.strip()) if isinstance(v, str) else v
        if not isinstance(v, time):
            raise ValueError
        return v
    if kind is dict:
        return json.loads(as_text(v))
    if kind is bytes:
        raise ValueError
    return v


def _python_type(column):
    try:
        return column.type.python_type
    except NotImplementedError:
        return None


WANTED = {int: "a whole number", float: "a number", Decimal: "a number", bool: "true or false",
          date: "a date", datetime: "a date and time", time: "a time"}


# ---------------------------------------------------------------- adding the rows

def save(source, jobs):
    """jobs: [(sheet, table, is_new)]. Returns the rows added to each table. A failure leaves nothing behind."""
    schema = source.schema(refresh=True)
    taken = {name.lower() for name in schema}
    for sheet, table, is_new in jobs:
        if is_new:
            if table.lower() in taken:
                raise ImportProblem(f"The name {table} is already used. Choose another one.")
            if table.startswith("sqlite_"):
                raise ImportProblem("Names can't start with sqlite_. Choose another one.")
            taken.add(table.lower())
        elif table not in targets(source):
            raise ImportProblem(f"{table} doesn't exist any more.")
        elif not any(match(source, sheet, schema[table])):
            raise ImportProblem(f"None of the columns in {sheet['name']} match {table}.")
    try:
        (_save_sql if source.kind == "sql" else _save_mongo)(source, jobs)
    finally:
        source._schema = None
    return [{"table": table, "rows": len(sheet["rows"]), "new": is_new} for sheet, table, is_new in jobs]


def _save_sql(source, jobs):
    meta, work = sa.MetaData(), []
    for sheet, name, is_new in jobs:         # convert everything before touching the database
        if is_new:
            table = sa.Table(name, meta, *(sa.Column(c, column_type([r[i] for r in sheet["rows"]]))
                                           for i, c in enumerate(sheet["columns"])))
            fields = sheet["columns"]
        else:
            table = sa.Table(name, sa.MetaData(), autoload_with=source.engine, resolve_fks=False)
            fields = match(source, sheet, source.schema()[name])
        pairs = [(i, table.c[f], _python_type(table.c[f])) for i, f in enumerate(fields) if f]
        rows = []
        for number, row in zip(sheet["numbers"], sheet["rows"]):
            record = {}
            for i, column, kind in pairs:
                try:
                    record[column.name] = fit(row[i], kind)
                except (ValueError, InvalidOperation):
                    raise ImportProblem(f"Nothing was added. In {sheet['name']}, row {number}, {sheet['columns'][i]} is "
                                        f"“{as_text(row[i])[:60]}”, but {name} needs {WANTED.get(kind, 'something else')} there.")
            rows.append(record)
        work.append((table, is_new, rows))

    created = []
    try:
        with source.engine.connect() as conn:
            if source.dialect == "mysql":
                conn.exec_driver_sql(f"SET SESSION innodb_lock_wait_timeout={TIMEOUT}")
                conn.exec_driver_sql(f"SET SESSION lock_wait_timeout={TIMEOUT}")
            for table, is_new, _ in work:
                if is_new:
                    table.create(conn, checkfirst=False)
                    created.append(table)
            conn.commit()
            for table, _, rows in work:
                for i in range(0, len(rows), BATCH):
                    conn.execute(table.insert(), rows[i:i + BATCH])
            conn.commit()                    # rows from every sheet land together
    except Exception:
        for table in created:                # MySQL can't roll back CREATE TABLE
            table.drop(source.engine, checkfirst=True)
        raise


def _save_mongo(source, jobs):
    work = []
    for sheet, name, is_new in jobs:
        fields = sheet["columns"] if is_new else match(source, sheet, source.schema()[name])
        docs = []
        for row in sheet["rows"]:
            doc = {"_id": ObjectId()}        # our own ids, so a failed import can be taken back exactly
            for field, v in zip(fields, row):
                if v is not None:
                    odd = isinstance(v, (time, timedelta)) or (type(v) is int and abs(v) >= 2**63)
                    doc[field] = as_text(v) if odd else v
            docs.append(doc)
        work.append((name, docs))
    try:
        for name, docs in work:
            for i in range(0, len(docs), BATCH):
                source.db[name].insert_many(docs[i:i + BATCH])
    except Exception:
        for name, docs in work:
            for i in range(0, len(docs), BATCH):
                source.db[name].delete_many({"_id": {"$in": [d["_id"] for d in docs[i:i + BATCH]]}})
        raise
