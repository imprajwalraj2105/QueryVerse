"""Signing in to databases and the AI service from the app itself.

Logins live in memory and are gone when QueryVerse closes, unless the person ticks
"Remember", which puts them in the computer's password store (see vault.py).
"""
import re
import socket

import openai
import pymysql
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from sqlalchemy import URL

from . import vault
from .config import GROQ_URL, MYSQL_HOST, TIMEOUT, env
from .sources import MongoSource, SQLSource, demo_sources

SYSTEM = {"mysql", "sys", "information_schema", "performance_schema"}


class ConnectError(Exception):
    """A message that is safe and useful to show."""


class Connections:
    def __init__(self, demos=None):
        self.sources = demo_sources() if demos is None else demos
        self.login = None          # {"user", "password", "port", "remember"} once MySQL accepts it
        self.key = ""

    # ------------------------------------------------------------ MySQL

    def _mysql(self, user, password, port):
        try:
            return pymysql.connect(host=MYSQL_HOST, port=port, user=user, password=password,
                                   connect_timeout=5, read_timeout=TIMEOUT)
        except pymysql.err.OperationalError as e:
            code = e.args[0] if e.args else 0
            if code in (1045, 1698):
                raise ConnectError("MySQL didn't accept that username and password.")
            if code in (2003, 2013):
                raise ConnectError(f"MySQL isn't answering on port {port}. Check that it's installed and "
                                   "running on this computer, or use the demo shop for now.")
            raise ConnectError(f"MySQL refused the connection (error {code}).")
        except Exception as e:
            raise ConnectError(f"Couldn't sign in to MySQL ({type(e).__name__}).")

    def mysql_login(self, user, password, port, remember=False):
        self._mysql(user, password, port).close()
        self.sources.pop("mysql", None)
        self.login = {"user": user, "password": password, "port": port, "remember": remember}
        self._remember_mysql()

    def mysql_databases(self):
        if not self.login:
            return []
        con = self._mysql(self.login["user"], self.login["password"], self.login["port"])
        try:
            cur = con.cursor()
            cur.execute("SHOW DATABASES")
            return [r[0] for r in cur.fetchall() if r[0].lower() not in SYSTEM]
        finally:
            con.close()

    def mysql_open(self, database, allow_changes):
        if not self.login:
            raise ConnectError("Sign in to MySQL first.")
        if database not in self.mysql_databases():
            raise ConnectError(f"This MySQL account can't see a database named {database}.")
        url = URL.create("mysql+pymysql", self.login["user"], self.login["password"], MYSQL_HOST,
                         self.login["port"], database, {"charset": "utf8mb4"})
        source = SQLSource("mysql", database, url, "mysql", allow_changes=allow_changes)
        source.schema()
        self.sources = {"mysql": source, **{k: v for k, v in self.sources.items() if k != "mysql"}}
        self._remember_mysql()

    def _remember_mysql(self):
        if not self.login["remember"]:
            return vault.forget("mysql")
        s = self.sources.get("mysql")
        vault.save("mysql", {**self.login, "database": s.label if s else "",
                             "allow_changes": s.allow_changes if s else False})

    def mysql_logout(self):
        self.login = None
        self.sources.pop("mysql", None)
        vault.forget("mysql")

    # ------------------------------------------------------------ AI key

    def ai_key(self):
        return self.key or env("GROQ_API_KEY")

    def set_ai_key(self, key, remember=False):
        if not re.fullmatch(r"gsk_[A-Za-z0-9_-]+", key):     # don't send another service's key to Groq
            raise ConnectError("That isn't a Groq key. Groq keys start with gsk_.")
        try:
            openai.OpenAI(api_key=key, base_url=GROQ_URL, timeout=15, max_retries=0).models.list()
        except (openai.AuthenticationError, openai.PermissionDeniedError):
            raise ConnectError("Groq didn't accept that key. Copy it again from console.groq.com/keys.")
        except openai.OpenAIError as e:
            raise ConnectError(f"Couldn't reach Groq to check the key ({type(e).__name__}).")
        self.key = key
        vault.save("groq", key) if remember else vault.forget("groq")

    def forget_ai_key(self):
        self.key = ""
        vault.forget("groq")

    # ------------------------------------------------------------ MongoDB

    def mongo_connect(self, uri, database, allow_changes, remember=False):
        try:
            client = MongoClient(uri, timeoutMS=TIMEOUT * 1000, serverSelectionTimeoutMS=5000)
            source = MongoSource("mongo", database, client[database], allow_changes=allow_changes)
            source.schema()
        except (PyMongoError, ValueError, TypeError) as e:   # never show the address: it can hold a password
            raise ConnectError(f"Couldn't connect to MongoDB ({type(e).__name__}). Check the address and login.")
        if not source.schema():
            raise ConnectError(f"The MongoDB database {database} is empty or doesn't exist.")
        self.sources["mongo"] = source
        if remember:
            vault.save("mongo", {"uri": uri, "database": database, "allow_changes": allow_changes})
        else:
            vault.forget("mongo")

    def mongo_disconnect(self):
        self.sources.pop("mongo", None)
        vault.forget("mongo")

    # ------------------------------------------------------------ start-up and status

    def restore(self):
        """Reconnect whatever was remembered. A failure just means asking again."""
        self.key = vault.load("groq") or ""
        m = vault.load("mysql")
        if m:
            try:
                self._mysql(m["user"], m["password"], m["port"]).close()
                self.login = {k: m[k] for k in ("user", "password", "port", "remember")}
                if m.get("database"):
                    self.mysql_open(m["database"], m.get("allow_changes", False))
            except Exception:
                pass
        m = vault.load("mongo")
        if m:
            try:
                self.mongo_connect(m["uri"], m["database"], m.get("allow_changes", False), True)
            except Exception:
                pass

    def status(self):
        port = self.login["port"] if self.login else int(env("MYSQL_PORT", "3306"))
        s = self.sources.get("mysql")
        try:
            databases = self.mysql_databases()
        except ConnectError:
            databases = []
        return {
            "mysql": {"found": bool(self.login) or listening(port), "port": port, "signed_in": bool(self.login),
                      "user": self.login["user"] if self.login else env("MYSQL_USER"),
                      "databases": databases, "database": s.label if s else env("MYSQL_DATABASE"),
                      "open": bool(s), "allow_changes": bool(s and s.allow_changes)},
            "ai": {"ready": bool(self.ai_key()), "own": bool(self.key)},
            "mongo": {"open": "mongo" in self.sources},
            "can_remember": vault.available(),
        }


def listening(port):
    try:
        with socket.create_connection((MYSQL_HOST, port), 0.5):
            return True
    except OSError:
        return False
