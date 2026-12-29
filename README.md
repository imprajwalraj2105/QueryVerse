# QueryVerse

Ask your database a question in English, Hindi or Kannada. QueryVerse writes the SQL or MongoDB query, checks it, and shows you the answer. Anything that changes data waits for your approval.

It runs on your own computer and connects to the MySQL server on that same computer. If you don't have one, it comes with a demo shop.

## Install and start

You need [Python 3.10 or newer](https://www.python.org/downloads/) (on Windows, tick **Add python.exe to PATH**) and Git.

```
git clone <this repository's address> QueryVerse
cd QueryVerse
```

- **Windows:** double-click `start.bat`
- **macOS or Linux:** run `sh start.sh`

The first start installs what it needs, which takes a minute or two and an internet connection. Then QueryVerse opens in your browser. Use the same file to start it every time.

## Connect

The Connections screen asks for everything. There are no files to edit.

| What | Needed? | Notes |
|---|---|---|
| MySQL username and password | For your own data | Only MySQL on this computer (127.0.0.1). Then pick a database, and **Look only** or **Make changes** |
| Groq key | To ask your own questions | Free to create at [console.groq.com/keys](https://console.groq.com/keys) |
| MongoDB address | Optional | For your own MongoDB server |
| Nothing | Demo shop | Four ready-made questions work with no login and no key |

Logins are kept in memory and forgotten when you close QueryVerse. If you tick **Remember**, they go into your computer's password store (Windows Credential Manager, macOS Keychain or Linux Secret Service), never into this folder.

## Languages

Choose English, हिन्दी or ಕನ್ನಡ at the top of the page. The choice is remembered in your browser. You can ask questions in any of the three, whichever one the page is in, and the AI's explanation comes back in the page's language. Your data, table names and queries are never translated, and technical errors from the database itself stay in English.

All the text is in `app/static/words.js`, so a translation can be corrected without touching any code.

## What can run

| Query | What happens |
|---|---|
| Reading data | Runs straight away, limited to 200 rows |
| Adding rows, Excel files, updating chosen rows, creating tables | One click to approve |
| DELETE, TRUNCATE, DROP TABLE, ALTER TABLE, updating every row | You type the table name to approve. Row counts are shown where they apply |
| DROP DATABASE, permissions, server settings, file access, several statements at once, other databases | Always blocked |

These rules are ordinary code in `app/guard.py`. The AI can't change them. Reads also use a MySQL session that refuses writes.

## Add data from Excel

Open a database, then drop an `.xlsx` file anywhere on the page. QueryVerse shows each sheet and lets you choose: make a new table, add the rows to a table you already have, or leave the sheet out. Nothing is added until you approve it, and if anything fails, nothing from the file is kept.

- The first full row of each sheet is used for the column names. `Order Date` becomes `order_date`.
- When adding to an existing table, columns are matched by name. Any that have no match are listed before you approve.
- A MySQL database must be opened with **Make changes**.
- Up to 25 MB and 100,000 rows per file. The file is read on your computer and isn't sent to Groq.

## Use a limited MySQL account

Signing in as root works, but a limited account means MySQL itself protects your other databases. On Windows:

```
.venv\Scripts\python.exe -m scripts.create_limited_account
```

To get the demo shop inside your own MySQL, run `scripts.create_mysql_test_db` the same way. It never overwrites an existing database.

## Privacy

Your question, table and column names, column types and links go to Groq. If a query fails, that query and the database's error message are sent once so it can be fixed. The rows in your tables and your logins are not sent. Questions and queries are logged on your computer in `logs/audit.jsonl`.

## Good to know

- There is no user login for QueryVerse itself, so it only accepts connections from this computer.
- DROP, TRUNCATE and ALTER can't be undone. Keep backups.
- A query can be valid and still answer the wrong question. Open **See the query** when a number matters.
- MongoDB structure is worked out from up to 50 documents per collection. The MongoDB demo resets on restart.

## Development

```
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

Optional settings are listed in `.env.example`.
