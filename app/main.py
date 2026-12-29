import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal
from urllib.parse import unquote

import openai
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import generator, guard, importer, samples
from .config import GROQ_MODEL, ROOT, SECURITY_MODE
from .connections import ConnectError, Connections
from .sources import ImpactChanged, reset_demo

log = logging.getLogger("queryverse")
STATIC = ROOT / "app" / "static"
CONN = Connections()


@asynccontextmanager
async def lifespan(_):
    CONN.restore()
    yield


app = FastAPI(title="QueryVerse", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
# Refuses requests aimed at this PC through another site's domain name.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

PENDING = {}          # id -> checked query waiting to run; each id works once
PENDING_SECONDS = 600
IMPORTS = {}          # id -> spreadsheet waiting for approval; only the latest is kept


def from_app(x_queryverse: str = Header(default="")):
    # Other websites can't send this header, so they can't trigger queries.
    if x_queryverse != "1":
        raise HTTPException(403, "Requests must come from the QueryVerse page.")


@app.middleware("http")
async def page_rules(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


def audit(event, source, **info):
    path = ROOT / "logs" / "audit.jsonl"
    path.parent.mkdir(exist_ok=True)
    line = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, "source": source.id, **info}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def get_source(id):
    if id not in CONN.sources:
        raise HTTPException(404, "That database isn't connected any more.")
    return CONN.sources[id]


def db_error(e):
    return str(getattr(e, "orig", None) or e).splitlines()[0][:400]


def plan(source, text, explanation=""):
    """Check a query and hold it for running. The browser only gets an id back."""
    v = source.check(text)
    if v.level != guard.READ and SECURITY_MODE == "read_only":
        raise guard.Blocked(f"{v.action} is blocked: QueryVerse is in read-only mode.")
    if v.level != guard.READ and not source.allow_changes:
        raise guard.Blocked(f"{v.action} is blocked: {source.label} was opened as look only. "
                            "You can change that in Connections.")
    source.explain(v)
    impact = source.impact(v)
    now = time.time()
    for key in [k for k, p in list(PENDING.items()) if now - p["at"] > PENDING_SECONDS]:
        PENDING.pop(key, None)
    id = secrets.token_urlsafe(16)
    PENDING[id] = {"source": source, "verdict": v, "impact": impact, "at": now}
    return {"id": id, "level": v.level, "action": v.action, "query": v.display, "shell": v.shell,
            "target": v.target, "impact": impact, "warnings": v.warnings, "explanation": explanation}


class Ask(BaseModel):
    source: str
    question: str = Field(min_length=1, max_length=2000)
    language: Literal["en", "hi", "kn"] = "en"     # for the explanation; questions can be in any of them


class Check(BaseModel):
    source: str
    query: str = Field(min_length=1, max_length=20000)


class Run(BaseModel):
    id: str
    confirm: str = ""


class Pick(BaseModel):
    source: str


class Sample(BaseModel):
    source: str
    index: int = Field(ge=0)


class SheetChoice(BaseModel):
    sheet: int = Field(ge=0)
    table: str = Field("", max_length=200)      # an existing table, or empty to make a new one
    new_name: str = Field("", max_length=200)


class Import(BaseModel):
    id: str
    sheets: list[SheetChoice] = Field(min_length=1, max_length=500)


class MySQLLogin(BaseModel):          # no host field: MySQL must be on this computer
    user: str = Field(min_length=1, max_length=80)
    password: str = Field(max_length=500)
    port: int = Field(3306, ge=1, le=65535)
    remember: bool = False


class MySQLOpen(BaseModel):
    database: str = Field(min_length=1, max_length=64)
    allow_changes: bool = False


class Key(BaseModel):
    key: str = Field(min_length=1, max_length=500)
    remember: bool = False


class MongoLogin(BaseModel):
    uri: str = Field(min_length=1, max_length=2000)
    database: str = Field(min_length=1, max_length=64)
    allow_changes: bool = False
    remember: bool = False


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


def state():
    return {**CONN.status(), "model": GROQ_MODEL, "read_only": SECURITY_MODE == "read_only", "sources": [
        {"id": s.id, "label": s.label, "kind": s.kind, "demo": s.demo,
         "changes": s.allow_changes and SECURITY_MODE != "read_only",
         "samples": [q for q, _, _ in samples.for_source(s.id)]} for s in CONN.sources.values()]}


@app.get("/api/state", dependencies=[Depends(from_app)])
def get_state():
    return state()


def connect(source_id, action, *args):
    """Run a sign-in step. Queries approved under the old connection stop being valid."""
    try:
        action(*args)
    except ConnectError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        log.warning("connection step failed: %s", type(e).__name__)
        raise HTTPException(400, f"That didn't work ({type(e).__name__}). Check the details and try again.")
    for key in [k for k, p in list(PENDING.items()) if p["source"].id == source_id]:
        PENDING.pop(key, None)
    return state()


@app.post("/api/mysql/login", dependencies=[Depends(from_app)])
def mysql_login(b: MySQLLogin):
    return connect("mysql", CONN.mysql_login, b.user, b.password, b.port, b.remember)


@app.post("/api/mysql/open", dependencies=[Depends(from_app)])
def mysql_open(b: MySQLOpen):
    return connect("mysql", CONN.mysql_open, b.database, b.allow_changes)


@app.post("/api/mysql/logout", dependencies=[Depends(from_app)])
def mysql_logout():
    return connect("mysql", CONN.mysql_logout)


@app.post("/api/ai/key", dependencies=[Depends(from_app)])
def ai_key(b: Key):
    return connect(None, CONN.set_ai_key, b.key.strip(), b.remember)


@app.post("/api/ai/forget", dependencies=[Depends(from_app)])
def ai_forget():
    return connect(None, CONN.forget_ai_key)


@app.post("/api/mongo/connect", dependencies=[Depends(from_app)])
def mongo_connect(b: MongoLogin):
    return connect("mongo", CONN.mongo_connect, b.uri.strip(), b.database.strip(), b.allow_changes, b.remember)


@app.post("/api/mongo/disconnect", dependencies=[Depends(from_app)])
def mongo_disconnect():
    return connect("mongo", CONN.mongo_disconnect)


@app.get("/api/schema/{id}", dependencies=[Depends(from_app)])
def schema(id: str):
    try:
        return get_source(id).schema(refresh=True)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Can't connect to this database: {db_error(e)}")


@app.post("/api/generate", dependencies=[Depends(from_app)])
def generate(body: Ask):
    source, failed = get_source(body.source), None
    for attempt in range(2):          # one repair attempt if the first query is wrong
        try:
            out = generator.generate(source, body.question, CONN.ai_key(), failed, body.language)
        except generator.MissingKey:
            raise HTTPException(503, "Add a Groq key in Connections to ask your own questions.")
        except openai.AuthenticationError:
            raise HTTPException(502, "Groq rejected the API key. Add a new one in Connections.")
        except openai.RateLimitError:
            raise HTTPException(502, "Groq's rate limit was reached. Wait a moment and try again, "
                                     "or write the query yourself.")
        except openai.NotFoundError:
            raise HTTPException(502, f"Groq doesn't offer {GROQ_MODEL} to this key. Change GROQ_MODEL in .env.")
        except (openai.OpenAIError, json.JSONDecodeError) as e:
            log.warning("model error: %s", e)
            raise HTTPException(502, f"The AI model didn't return a usable answer ({type(e).__name__}).")
        except Exception as e:
            raise HTTPException(502, f"Can't read this database: {db_error(e)}")
        if not out["query"]:
            return {"clarification": out["clarification"] or "Can you say that another way?"}
        try:
            result = plan(source, out["query"], out["explanation"])
            audit("generated", source, question=body.question, level=result["level"], query=result["query"])
            return result
        except Exception as e:
            failed = (out["query"], db_error(e))
            blocked = isinstance(e, guard.Blocked)
    audit("blocked" if blocked else "failed", source, question=body.question, query=failed[0], reason=failed[1])
    return {"blocked": failed[1], "query": failed[0]}


@app.post("/api/sample", dependencies=[Depends(from_app)])
def sample(body: Sample):
    source, ready = get_source(body.source), samples.for_source(body.source)
    if body.index >= len(ready):
        raise HTTPException(404, "No such sample.")
    question, query, explanation = ready[body.index]
    try:
        return {**plan(source, query, explanation), "sample": True}
    except Exception as e:
        return {"blocked": f"{db_error(e)} Restore the demo data and try again.", "query": query}


@app.post("/api/check", dependencies=[Depends(from_app)])
def check(body: Check):
    source = get_source(body.source)
    try:
        return plan(source, body.query)
    except Exception as e:
        audit("blocked" if isinstance(e, guard.Blocked) else "failed", source, query=body.query, reason=db_error(e))
        return {"blocked": db_error(e), "query": body.query}


@app.post("/api/run", dependencies=[Depends(from_app)])
def run(body: Run):
    held = PENDING.get(body.id)
    if not held or time.time() - held["at"] > PENDING_SECONDS:
        raise HTTPException(410, "This query expired or already ran. Check it again.")
    v, source = held["verdict"], held["source"]
    needed = {guard.READ: "", guard.WRITE: "confirm", guard.DESTRUCTIVE: v.target}[v.level]
    if v.level != guard.READ and body.confirm != needed:
        raise HTTPException(403, f"Type {v.target} to confirm." if v.level == guard.DESTRUCTIVE
                            else "This change needs your confirmation.")
    if PENDING.pop(body.id, None) is None:
        raise HTTPException(410, "This query already ran.")
    try:
        now = source.impact(v)
        if now is not None and now > held["impact"]:
            raise ImpactChanged
        result = source.execute(v, held["impact"])
    except ImpactChanged:
        audit("stopped", source, query=v.display, reason="impact grew")
        raise HTTPException(409, "Nothing was changed: more rows now match than you approved. Check the query again.")
    except Exception as e:
        audit("failed", source, query=v.display, reason=db_error(e))
        raise HTTPException(400, f"The database returned an error: {db_error(e)}")
    audit("ran", source, level=v.level, query=v.display, affected=result.get("affected"))
    return result


def can_import(source):
    if SECURITY_MODE == "read_only":
        raise HTTPException(403, "Adding data is blocked: QueryVerse is in read-only mode.")
    if not source.allow_changes:
        raise HTTPException(403, f"Adding data is blocked: {source.label} was opened as look only. "
                                 "You can change that in Connections.")


@app.post("/api/import/read", dependencies=[Depends(from_app)])
async def import_read(request: Request, source: str, x_filename: str = Header(max_length=1000)):
    """Read a spreadsheet and describe what it would add. Nothing is written yet."""
    target, filename = get_source(source), unquote(x_filename)
    can_import(target)
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > importer.MAX_BYTES:
            raise HTTPException(413, f"This file is larger than {importer.MAX_BYTES // 1024 // 1024} MB.")

    def work():
        sheets = importer.read_workbook(bytes(data), filename)
        target.schema(refresh=True)
        return sheets, importer.preview(target, sheets, filename)
    try:
        sheets, shown = await run_in_threadpool(work)
    except importer.ImportProblem as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Can't read this database: {db_error(e)}")
    id = secrets.token_urlsafe(16)
    IMPORTS.clear()
    IMPORTS[id] = {"source": target, "sheets": sheets, "file": filename, "at": time.time()}
    return {"id": id, "file": filename, "sheets": shown}


@app.post("/api/import/run", dependencies=[Depends(from_app)])
def import_run(body: Import):
    held = IMPORTS.pop(body.id, None)
    # Reopening a database makes a new source, so an import approved under the old access can't run.
    if (not held or time.time() - held["at"] > PENDING_SECONDS
            or CONN.sources.get(held["source"].id) is not held["source"]):
        raise HTTPException(410, "This import expired or already ran. Drop the file again.")
    source, sheets = held["source"], held["sheets"]
    try:
        can_import(source)
        picked = [c.sheet for c in body.sheets]
        if len(set(picked)) != len(picked) or max(picked) >= len(sheets):
            raise importer.ImportProblem("Those sheets aren't in this file.")
        jobs = []
        for c in body.sheets:
            name = c.table or importer.clean(c.new_name)
            if not name:
                raise importer.ImportProblem(f"Give {sheets[c.sheet]['name']} a name first.")
            jobs.append((sheets[c.sheet], name, not c.table))
        added = importer.save(source, jobs)
    except Exception as e:
        IMPORTS.setdefault(body.id, held)       # nothing was added, so it can be corrected and tried again
        if isinstance(e, HTTPException):
            raise
        audit("import failed", source, file=held["file"], reason=db_error(e))
        raise HTTPException(400, str(e) if isinstance(e, importer.ImportProblem)
                            else f"Nothing was added. The database returned an error: {db_error(e)}")
    audit("imported", source, file=held["file"], added=added)
    return {"added": added}


@app.post("/api/reset", dependencies=[Depends(from_app)])
def reset(body: Pick):
    source = get_source(body.source)
    if not source.demo:
        raise HTTPException(403, "Only demo databases can be reset.")
    reset_demo(source)
    audit("demo reset", source)
    return {"ok": True}
