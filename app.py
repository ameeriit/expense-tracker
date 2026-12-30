"""Local expense recorder. Run: python3 app.py  (standard library only)."""
import base64
import binascii
import csv
import io
import json
import os
import re
import sqlite3
import sys
import threading
import uuid
import webbrowser
from datetime import date
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("EXPENSES_DATA", HERE / "data"))
BILLS = DATA / "bills"
PORT = int(os.environ.get("EXPENSES_PORT", "8791"))
HOST = os.environ.get("EXPENSES_HOST", "127.0.0.1")
MAX_BILL = 25 * 1024 * 1024
MAX_NOTE = 100_000  # characters; index.html has the same limit
MAX_TITLE = 200  # same
BILL_TYPES = {
    ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg", ".webp": "image/webp", ".heic": "image/heic",
}


def db():
    con = sqlite3.connect(DATA / "expenses.db")
    con.row_factory = sqlite3.Row
    return con


def init():
    BILLS.mkdir(parents=True, exist_ok=True)
    con = db()
    con.execute("""CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL,
        description TEXT NOT NULL,
        category TEXT NOT NULL,
        currency TEXT NOT NULL,
        amount_cents INTEGER NOT NULL,
        notes TEXT NOT NULL DEFAULT '',
        bill_file TEXT,
        bill_name TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    con.execute("""CREATE TABLE IF NOT EXISTS notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))""")
    if "title" not in [c["name"] for c in con.execute("PRAGMA table_info(notes)")]:
        con.execute("ALTER TABLE notes ADD COLUMN title TEXT NOT NULL DEFAULT ''")  # made before notes had titles
    con.commit()
    con.close()


def money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def all_expenses():
    con = db()
    rows = [dict(r) for r in con.execute("SELECT * FROM expenses ORDER BY date DESC, id DESC")]
    con.close()
    return rows


def add_expense(d):
    """Validate and store one expense. Raises ValueError with a readable message."""
    def text(key, limit):
        return str(d.get(key) or "").strip()[:limit]

    description = text("description", 300)
    if not description:
        raise ValueError("Say what the expense was for.")
    try:
        day = date.fromisoformat(text("date", 10)).isoformat()
    except ValueError:
        raise ValueError("Enter a valid date.")
    try:
        amount = Decimal(text("amount", 30).replace(",", ""))
        if not amount.is_finite() or not 0 < amount < 10**12:
            raise ValueError
        if amount != amount.quantize(Decimal("0.01")):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ValueError("Enter an amount above 0, with at most 2 decimals.")
    currency = text("currency", 10).upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Use a 3-letter currency code, such as USD.")

    bill_file = bill_name = None
    bill = d.get("bill")
    if bill:
        bill_name = Path(str(bill.get("name", ""))).name[:200]
        ext = Path(bill_name).suffix.lower()
        if ext not in BILL_TYPES:
            raise ValueError("The bill must be a PDF or an image (PNG, JPG, WEBP, HEIC).")
        try:
            raw = base64.b64decode(bill.get("data", ""), validate=True)
        except (binascii.Error, TypeError, ValueError):
            raise ValueError("The bill could not be read. Try attaching it again.")
        if not raw or len(raw) > MAX_BILL:
            raise ValueError("The bill must not be empty or larger than 25 MB.")
        bill_file = f"{day}_{uuid.uuid4().hex[:10]}{ext}"
        (BILLS / bill_file).write_bytes(raw)

    con = db()
    try:
        with con:
            con.execute(
                "INSERT INTO expenses (date, description, category, currency, amount_cents,"
                " notes, bill_file, bill_name) VALUES (?,?,?,?,?,?,?,?)",
                (day, description, text("category", 60) or "Other", currency,
                 int(amount * 100), text("notes", 2000), bill_file, bill_name))
    except Exception:
        if bill_file:
            (BILLS / bill_file).unlink()
        raise
    finally:
        con.close()


def delete_expense(expense_id):
    con = db()
    row = con.execute("SELECT bill_file FROM expenses WHERE id=?", (expense_id,)).fetchone()
    with con:
        con.execute("DELETE FROM expenses WHERE id=?", (expense_id,))
    con.close()
    if row and row["bill_file"]:
        path = BILLS / row["bill_file"]
        if path.exists():
            path.unlink()


def all_notes():
    con = db()
    rows = [dict(r) for r in con.execute("SELECT * FROM notes ORDER BY updated_at DESC, id DESC")]
    con.close()
    return rows


def save_note(d, note_id=None):
    """Create a note, or update one. Returns the stored note, or None if it no longer exists."""
    body = d.get("body") if isinstance(d, dict) else None
    title = d.get("title") if isinstance(d, dict) else None  # None leaves a stored title as it is
    if not isinstance(body, str) or not isinstance(title, (str, type(None))):
        raise ValueError("The note could not be read.")
    if title and len(title) > MAX_TITLE:
        raise ValueError(f"A title can have at most {MAX_TITLE} characters.")
    if len(body) > MAX_NOTE:
        raise ValueError(f"A note can have at most {MAX_NOTE:,} characters.")
    if note_id is None and not (body.strip() or (title or "").strip()):
        raise ValueError("Write something first.")
    con = db()
    try:
        with con:
            if note_id is None:
                note_id = con.execute("INSERT INTO notes (title, body) VALUES (?,?)", (title or "", body)).lastrowid
            else:
                con.execute("UPDATE notes SET title=COALESCE(?, title), body=?,"
                            " updated_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id=?",
                            (title, body, note_id))
        row = con.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def delete_note(note_id):
    con = db()
    with con:
        con.execute("DELETE FROM notes WHERE id=?", (note_id,))
    con.close()


def as_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Description", "Category", "Currency", "Amount", "Notes", "Bill file"])
    for r in reversed(all_expenses()):
        w.writerow([r["date"], r["description"], r["category"], r["currency"],
                    money(r["amount_cents"]), r["notes"], r["bill_file"] or ""])
    return "\ufeff" + out.getvalue()  # BOM so Excel reads UTF-8


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, ctype="application/json", headers=None):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        """Only this app's own page may talk to the server, not other websites."""
        hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = self.headers.get("Origin")
        ok = self.headers.get("Host") in hosts and (
            origin is None or origin in {"http://" + h for h in hosts})
        if not ok:
            self.close_connection = True
            self.send(403, {"error": "Not allowed."})
        return ok

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/":
            self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/expenses":
            self.send(200, all_expenses())
        elif self.path == "/api/notes":
            self.send(200, all_notes())
        elif self.path == "/expenses.csv":
            self.send(200, as_csv(), "text/csv; charset=utf-8",
                      {"Content-Disposition": f'attachment; filename="expenses-{date.today()}.csv"'})
        elif re.fullmatch(r"/bills/\d+", self.path):
            con = db()
            row = con.execute("SELECT bill_file, bill_name FROM expenses WHERE id=?",
                              (int(self.path.split("/")[-1]),)).fetchone()
            con.close()
            path = BILLS / row["bill_file"] if row and row["bill_file"] else None
            if not path or not path.exists():
                return self.send(404, "Bill not found.", "text/plain")
            self.send(200, path.read_bytes(), BILL_TYPES[path.suffix],
                      {"Content-Disposition": "inline; filename*=UTF-8''" + quote(row["bill_name"], safe="")})
        else:
            self.send(404, {"error": "Not found."})

    def do_POST(self):
        self.save({"/api/expenses": add_expense, "/api/notes": save_note}.get(self.path))

    def do_PUT(self):
        m = re.fullmatch(r"/api/notes/(\d+)", self.path)
        self.save(m and (lambda d: save_note(d, int(m.group(1))) or {"error": "This note was deleted."}))

    def save(self, store):
        """Read the JSON sent by the page and hand it to store()."""
        if not self.allowed():
            return
        if not store:
            self.close_connection = True
            return self.send(404, {"error": "Not found."})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BILL * 1.4 + 20000:
                self.close_connection = True
                raise ValueError("The bill must not be larger than 25 MB.")
            data = json.loads(self.rfile.read(length))
            result = store(data) or {"ok": True}
            self.send(404 if "error" in result else 200 if self.command == "PUT" else 201, result)
        except json.JSONDecodeError:
            self.send(400, {"error": "The form could not be read."})
        except ValueError as e:
            self.send(400, {"error": str(e)})
        except (OSError, sqlite3.Error) as e:
            self.send(500, {"error": f"Not saved: {e}"})

    def do_DELETE(self):
        if not self.allowed():
            return
        m = re.fullmatch(r"/api/(expenses|notes)/(\d+)", self.path)
        if not m:
            return self.send(404, {"error": "Not found."})
        delete = delete_expense if m.group(1) == "expenses" else delete_note
        delete(int(m.group(2)))
        self.send(200, {"ok": True})


if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}/"
    init()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        print(f"Port {PORT} is in use, so the app is probably already running. Opening {url}")
        webbrowser.open(url)
        sys.exit()
    print(f"Expenses is running at {url}\nKeep this window open while you use it. Press Ctrl+C to stop.")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.4, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
