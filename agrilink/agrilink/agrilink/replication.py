"""Version-based replication between nodes.

Rules
  1. Only a product's owner node creates new versions of it.
  2. A receiver accepts a record only if its version is HIGHER than the local one.
  3. Duplicates and outdated updates are ignored.
Two mechanisms: push (right after a write) and pull (recovery + periodic repair).
"""
import threading

from . import config, http, validation

FIELDS = ("product_id", "name", "category", "price", "stock", "owner_node", "version", "updated_at", "deleted")


def public(row):
    return {key: row[key] for key in FIELDS}


class Replicator:
    def __init__(self, node):
        self.node = node
        self._pull_lock = threading.Lock()

    # ---- receiving --------------------------------------------------------
    def apply(self, record, source, direction):
        """Apply one replicated record. Returns 'applied', 'duplicate', 'outdated' or 'rejected'."""
        db = self.node.db
        try:
            rec = {
                "product_id": validation.integer(record["product_id"], "product_id"),
                "name": validation.text(record["name"], "name", 2, 60),
                "category": validation.text(record["category"], "category", 2, 30),
                "price": validation.number(record["price"], "price", 0.01),
                "stock": validation.number(record["stock"], "stock", 0),
                "owner_node": validation.integer(record["owner_node"], "owner_node"),
                "version": validation.integer(record["version"], "version"),
                "updated_at": str(record["updated_at"]),
                "deleted": 1 if record.get("deleted") else 0,
            }
        except (KeyError, TypeError, validation.Invalid):
            return "rejected"
        # Nobody may overwrite a record that this node owns.
        if rec["owner_node"] == self.node.node_id or rec["owner_node"] not in config.NODES:
            return "rejected"

        with db.connect(write=True) as con:
            local = con.execute("SELECT version, owner_node FROM products WHERE product_id=?",
                                (rec["product_id"],)).fetchone()
            if local and local["owner_node"] != rec["owner_node"]:
                return "rejected"
            if local and rec["version"] <= local["version"]:
                result = "duplicate" if rec["version"] == local["version"] else "outdated"
                if direction == "RECEIVE":  # don't flood the log with routine pull duplicates
                    db.log_sync(direction, source, rec["product_id"], rec["version"], f"ignored ({result})",
                                f"local version is {local['version']}", con)
                return result
            con.execute(
                "INSERT OR REPLACE INTO products (product_id,name,category,price,stock,owner_node,version,"
                "updated_at,is_replica,deleted,local_seq) VALUES (?,?,?,?,?,?,?,?,1,?,?)",
                (rec["product_id"], rec["name"], rec["category"], rec["price"], rec["stock"], rec["owner_node"],
                 rec["version"], rec["updated_at"], rec["deleted"], db.next_seq(con)))
            what = "deleted" if rec["deleted"] else f"stock {rec['stock']:g} kg"
            db.log_sync(direction, source, rec["product_id"], rec["version"], "applied",
                        f"{rec['name']}: {what}", con)
            db.log_event("SYNC", f"Synchronized {rec['name']} to v{rec['version']} from Node {source} ({what}).", con)
        return "applied"

    # ---- sending ----------------------------------------------------------
    def push(self, product_id):
        """Send an owned record to both peers in background threads."""
        with self.node.db.connect() as con:
            row = con.execute("SELECT * FROM products WHERE product_id=?", (product_id,)).fetchone()
        record = public(row)
        for peer_id in self.node.peer_ids:
            threading.Thread(target=self._send, args=(peer_id, record), daemon=True).start()

    def _send(self, peer_id, record):
        try:
            status, body = http.call(config.NODES[peer_id]["http_port"], "POST", "/api/sync",
                                     {"from_node": self.node.node_id, "products": [record]},
                                     token=self.node.token)
            result = body["results"][0]["result"] if status == 200 else f"failed (HTTP {status})"
        except (http.Unreachable, http.Unknown):
            result = "failed (peer unreachable)"
        self.node.db.log_sync("PUSH", peer_id, record["product_id"], record["version"], result,
                              f"{record['name']} -> Node {peer_id}")

    def pull(self, peer_id):
        """Ask one peer for everything changed since our cursor. Returns count applied, or None."""
        with self._pull_lock:
            db, port = self.node.db, config.NODES[peer_id]["http_port"]
            with db.connect() as con:
                cursor = con.execute("SELECT sync_cursor FROM nodes WHERE node_id=?", (peer_id,)).fetchone()[0]
            try:
                status, body = http.call(port, "GET", f"/api/sync/changes/{cursor}", token=self.node.token)
                if status == 200 and body["latest_version"] < cursor:  # peer database was reset
                    status, body = http.call(port, "GET", "/api/sync/changes/0", token=self.node.token)
            except (http.Unreachable, http.Unknown):
                return None
            if status != 200:
                return None
            applied = sum(self.apply(rec, peer_id, "PULL") == "applied"
                          for rec in body["changes"] if rec.get("owner_node") != self.node.node_id)
            with db.connect(write=True) as con:
                con.execute("UPDATE nodes SET sync_cursor=? WHERE node_id=?", (body["latest_version"], peer_id))
            return applied

    def pull_all(self):
        return {peer_id: self.pull(peer_id) for peer_id in self.node.peer_ids}
