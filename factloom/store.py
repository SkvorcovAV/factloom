"""Small single-host exchange. Serialize writes before testing any balance."""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from .core import Fact, digest

DDL = """
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS claims(
 n INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, slot TEXT NOT NULL,
 owner INTEGER NOT NULL REFERENCES users, doc TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')));
CREATE INDEX IF NOT EXISTS by_slot ON claims(slot);
CREATE TABLE IF NOT EXISTS ledger(
 uid INTEGER REFERENCES users, reason TEXT NOT NULL, ref TEXT NOT NULL,
 delta INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(uid,reason,ref));
CREATE TABLE IF NOT EXISTS orders(
 session TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users,
 amount INTEGER NOT NULL, credits INTEGER NOT NULL, live INTEGER NOT NULL,
 paid INTEGER NOT NULL DEFAULT 0);
"""


class Store:
    def __init__(self, path):
        self.path = path
        with self.tx() as db:
            db.executescript(DDL)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()  # uncommitted changes roll back

    def register(self):
        token = secrets.token_urlsafe(32)
        with self.tx() as db:
            db.execute("INSERT INTO users(token) VALUES(?)", (digest(token),))
        return token

    def identify(self, token):
        with self.tx() as db:
            row = db.execute("SELECT id FROM users WHERE token=?", (digest(token),)).fetchone()
            return row[0] if row else None

    @staticmethod
    def balance(db, uid):
        return db.execute("SELECT coalesce(sum(delta),0) FROM ledger WHERE uid=?", (uid,)).fetchone()[0]

    def account(self, uid):
        with self.tx() as db:
            counts = dict(db.execute("SELECT status,count(*) FROM claims WHERE owner=? GROUP BY status",
                                     (uid,)).fetchall())
            return dict(balance=self.balance(db, uid), claims=counts,
                        available=db.execute("SELECT count(*) FROM claims c WHERE " + NEW, (uid, uid)).fetchone()[0])

    def submit(self, uid, facts):
        result = []
        with self.tx() as db:
            for f in facts:
                cursor = db.execute("""INSERT INTO claims(id, slot, owner, doc, status)
                    VALUES(?,?,?,?,'pending') ON CONFLICT(id) DO NOTHING""",
                                    (f.id, f.slot, uid, f.model_dump_json()))
                result.append({"id": f.id, "status": "pending" if cursor.rowcount else "duplicate"})
        return result

    def pending(self):
        with self.tx() as db:
            for row in db.execute("SELECT * FROM claims WHERE status='pending' ORDER BY n LIMIT 100"):
                similar = db.execute("""SELECT id,doc,status FROM claims
                    WHERE slot=? AND id<>? AND status<>'rejected' LIMIT 10""",
                                     (row["slot"], row["id"]))
                yield {"id": row["id"], "fact": json.loads(row["doc"]),
                       "same_slot": [dict(id=r["id"], status=r["status"], fact=json.loads(r["doc"]))
                                     for r in similar]}

    def review(self, fid, approve):
        with self.tx() as db:
            row = db.execute("""UPDATE claims SET status=? WHERE id=? AND status='pending'
                               RETURNING owner""", ("accepted" if approve else "rejected", fid)).fetchone()
            if row and approve:
                db.execute("INSERT INTO ledger(uid,reason,ref,delta) VALUES(?,'earn',?,1)", (row[0], fid))
            return bool(row)

    def download(self, uid, limit, history=False, offset=0):
        with self.tx() as db:
            if history:
                rows = db.execute("""SELECT doc FROM claims JOIN ledger ON claims.id=ledger.ref
                    WHERE uid=? AND reason='get' ORDER BY ledger.rowid LIMIT ? OFFSET ?""",
                                  (uid, limit, offset)).fetchall()
            else:
                limit = min(limit, self.balance(db, uid))
                rows = db.execute("SELECT id,doc FROM claims c WHERE " + NEW + " ORDER BY n LIMIT ?",
                                  (uid, uid, limit)).fetchall()
                db.executemany("INSERT INTO ledger(uid,reason,ref,delta) VALUES(?,'get',?,-1)",
                               ((uid, row["id"]) for row in rows))
            return {"balance": self.balance(db, uid), "facts": [json.loads(r["doc"]) for r in rows]}

    def order(self, session, uid, amount, credits, live):
        with self.tx() as db:
            db.execute("INSERT INTO orders(session,uid,amount,credits,live) VALUES(?,?,?,?,?)",
                       (session, uid, amount, credits, live))

    def settle(self, session, live):
        with self.tx() as db:
            row = db.execute("SELECT * FROM orders WHERE session=?", (session["id"],)).fetchone()
            if not row:
                return False
            if (session["mode"] != "payment" or session["currency"] != "usd"
                    or session["amount_total"] != row["amount"] or live != bool(row["live"])
                    or session["client_reference_id"] != str(row["uid"])):
                raise ValueError("Order mismatch")
            if row["paid"] or session["payment_status"] != "paid":
                return False
            db.execute("UPDATE orders SET paid=1 WHERE session=?", (session["id"],))
            db.execute("INSERT INTO ledger(uid,reason,ref,delta) VALUES(?,'buy',?,?)",
                       (row["uid"], session["id"], row["credits"]))
            return True


NEW = """c.status='accepted' AND c.owner<>? AND NOT EXISTS
    (SELECT 1 FROM ledger WHERE uid=? AND reason='get' AND ref=c.id)"""
