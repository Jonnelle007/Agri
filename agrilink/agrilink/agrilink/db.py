"""Per-node SQLite database (node1.db, node2.db, node3.db)."""
import os
import sqlite3
from contextlib import contextmanager

from werkzeug.security import generate_password_hash

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    product_id INTEGER PRIMARY KEY,
    name       TEXT    NOT NULL,
    category   TEXT    NOT NULL,
    price      REAL    NOT NULL CHECK (price > 0),
    stock      REAL    NOT NULL CHECK (stock >= 0),   -- last line of defence against overselling
    owner_node INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    updated_at TEXT    NOT NULL,
    is_replica INTEGER NOT NULL,            -- 0 = owned (writable), 1 = read-only copy
    deleted    INTEGER NOT NULL DEFAULT 0,  -- tombstone so deletions replicate too
    local_seq  INTEGER NOT NULL             -- order of changes in THIS database
);
CREATE TABLE IF NOT EXISTS reservations (
    reference    TEXT PRIMARY KEY,
    request_id   TEXT NOT NULL UNIQUE,      -- makes retries / double clicks harmless
    product_id   INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    owner_node   INTEGER NOT NULL,
    buyer_name   TEXT NOT NULL,
    contact      TEXT NOT NULL,
    quantity     REAL NOT NULL,
    unit_price   REAL NOT NULL,
    total_price  REAL NOT NULL,
    pickup_date  TEXT NOT NULL,
    status       TEXT NOT NULL,
    entry_node   INTEGER NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes (
    node_id        INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    domain         TEXT NOT NULL,
    address        TEXT NOT NULL,
    status         TEXT NOT NULL,
    missed         INTEGER NOT NULL DEFAULT 0,
    last_heartbeat TEXT,
    sync_cursor    INTEGER NOT NULL DEFAULT 0  -- last change received from this peer
);
CREATE TABLE IF NOT EXISTS synchronization_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, direction TEXT, peer_node INTEGER,
    product_id INTEGER, version INTEGER, result TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS event_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, type TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def path_for(node_id):
    return os.path.join(config.DATA_DIR, f"node{node_id}.db")


class Database:
    def __init__(self, node_id):
        self.node_id = node_id
        self.path = path_for(node_id)

    @contextmanager
    def connect(self, write=False):
        """One connection per operation.

        write=True starts BEGIN IMMEDIATE, which takes SQLite's write lock BEFORE
        we read anything. Two simultaneous reservations are therefore serialised:
        the second one only reads the stock after the first has committed.
        """
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            if write:
                con.execute("BEGIN IMMEDIATE")
            yield con
            if con.in_transaction:
                con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def initialize(self):
        os.makedirs(config.DATA_DIR, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
        me = config.NODES[self.node_id]
        with self.connect(write=True) as con:
            for node in config.NODES.values():
                con.execute(
                    "INSERT OR IGNORE INTO nodes (node_id,name,domain,address,status) VALUES (?,?,?,?,'UNKNOWN')",
                    (node["node_id"], f"{node['name']} - {node['coop']}", node["domain"],
                     f"{node['sim_ip']} (local {config.HOST}:{node['http_port']})"))
            con.execute("UPDATE nodes SET status='UNKNOWN', missed=0")
            if not con.execute("SELECT 1 FROM users").fetchone():
                con.execute("INSERT INTO users VALUES (?,?)",
                            (me["username"], generate_password_hash(config.DEMO_PASSWORD)))
            if not con.execute("SELECT 1 FROM products WHERE owner_node=?", (self.node_id,)).fetchone():
                for pid, name, category, price, stock in config.SEED[self.node_id]:
                    con.execute("INSERT INTO products VALUES (?,?,?,?,?,?,1,?,0,0,?)",
                                (pid, name, category, price, stock, self.node_id, config.now(),
                                 self.next_seq(con)))

    @staticmethod
    def next_seq(con):
        return con.execute("SELECT COALESCE(MAX(local_seq),0)+1 FROM products").fetchone()[0]

    def log_event(self, kind, message, con=None):
        sql = "INSERT INTO event_logs (ts,type,message) VALUES (?,?,?)"
        args = (config.now(), kind, message)
        if con is not None:
            con.execute(sql, args)
            return
        with self.connect(write=True) as own:
            own.execute(sql, args)
            own.execute("DELETE FROM event_logs WHERE id <= (SELECT MAX(id) FROM event_logs) - 500")

    def log_sync(self, direction, peer, product_id, version, result, detail="", con=None):
        sql = ("INSERT INTO synchronization_logs (ts,direction,peer_node,product_id,version,result,detail) "
               "VALUES (?,?,?,?,?,?,?)")
        args = (config.now(), direction, peer, product_id, version, result, detail)
        if con is not None:
            con.execute(sql, args)
            return
        with self.connect(write=True) as own:
            own.execute(sql, args)
            own.execute("DELETE FROM synchronization_logs WHERE id <= (SELECT MAX(id) FROM synchronization_logs) - 500")
