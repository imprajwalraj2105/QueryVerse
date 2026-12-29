"""Creates a MySQL account that can only use one database on this computer.

Run: python -m scripts.create_limited_account   (with the project's Python, see README)
Passwords are hidden while you type and aren't saved anywhere.
"""
import getpass
import re
import sys

import pymysql

from app.config import MYSQL_HOST, env

LOOK = "SELECT, SHOW VIEW"
CHANGE = LOOK + ", INSERT, UPDATE, DELETE, CREATE, DROP, ALTER, INDEX, REFERENCES, CREATE VIEW"


def connect(user, password, database=None):
    return pymysql.connect(host=MYSQL_HOST, port=int(env("MYSQL_PORT", "3306")),
                           user=user, password=password, database=database, connect_timeout=5)


def ask_password():
    while True:
        first = getpass.getpass("Password for the new account (12+ characters, hidden): ")
        if len(first) < 12:
            print("Use at least 12 characters.")
        elif first != getpass.getpass("Type it again: "):
            print("Those didn't match.")
        else:
            return first


def main():
    admin = input("MySQL admin username [root]: ").strip() or "root"
    con = connect(admin, getpass.getpass(f"Password for {admin} (hidden): "))
    cur = con.cursor()
    database = input("Database it may use: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", database):
        sys.exit("The database name may only contain letters, numbers and underscores.")
    cur.execute("SELECT 1 FROM information_schema.schemata WHERE schema_name=%s", (database,))
    if not cur.fetchone():
        sys.exit(f"There is no database named {database}. Nothing was changed.")
    user = input("Name for the new account [queryverse]: ").strip() or "queryverse"
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", user):
        sys.exit("The account name may only contain letters, numbers and underscores.")
    cur.execute("SELECT 1 FROM mysql.user WHERE user=%s", (user,))
    if cur.fetchone():
        sys.exit(f"The account {user} already exists. Nothing was changed.")
    rights = CHANGE if input("Allow changes? Type yes, or press Enter for look only: ").strip().lower() == "yes" else LOOK
    password = ask_password()

    cur.execute("CREATE USER %s@'localhost' IDENTIFIED BY %s", (user, password))
    try:
        # _ is a wildcard in GRANT, so escape it: my_db must not also match myXdb
        cur.execute(f"GRANT {rights} ON `{database.replace('_', chr(92) + '_')}`.* TO '{user}'@'localhost'")
        connect(user, password, database).close()
    except Exception as e:
        cur.execute(f"DROP USER '{user}'@'localhost'")
        sys.exit(f"That failed, so the new account was removed again: {e}")
    print(f"Done. Sign in to QueryVerse as {user}.")


if __name__ == "__main__":
    main()
