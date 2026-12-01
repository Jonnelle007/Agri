"""A cooperative node: its own process, SQLite database, REST API and TCP heartbeat.

Run by the portal as:  python -m agrilink.node --id 1 --supervised
"""
import argparse
import hmac
import logging
import os
import sys
import threading
import time
from functools import wraps

from flask import Flask, abort, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash
from werkzeug.serving import make_server

from . import config, http, reservations, validation
from .db import Database
from .heartbeat import Heartbeat
from .replication import Replicator, public


class Node:
    def __init__(self, node_id, token):
        self.node_id = node_id
        self.token = token
        self.peer_ids = [i for i in config.NODES if i != node_id]
        self.state = "RECOVERING"  # not UP until synchronized with peers
        self.db = Database(node_id)
        self.db.initialize()
        self.replicator = Replicator(self)
        self.heartbeat = Heartbeat(self)

    def peer_status(self, peer_id):
        with self.db.connect() as con:
            return con.execute("SELECT status FROM nodes WHERE node_id=?", (peer_id,)).fetchone()[0]

    # ---- start-up / recovery ---------------------------------------------
    def join_cluster(self):
        with self.db.connect(write=True) as con:
            row = con.execute("SELECT value FROM meta WHERE key='boots'").fetchone()
            boots = int(row[0]) if row else 0
            con.execute("INSERT OR REPLACE INTO meta VALUES ('boots',?)", (str(boots + 1),))
        if boots:
            self.db.log_event("RECOVERY", f"Node {self.node_id} restarted: RECOVERING, "
                                          "requesting missed updates from peers.")
            time.sleep(config.RECOVERY_DELAY)
            results = self.replicator.pull_all()
        else:
            self.db.log_event("START", f"Node {self.node_id} first start with seed data.")
            results = {}
            for _ in range(20):  # peers are booting at the same time
                time.sleep(0.5)
                results = self.replicator.pull_all()
                if None not in results.values():
                    break
        applied = sum(v or 0 for v in results.values())
        reached = [f"Node {k}" for k, v in results.items() if v is not None]
        self.state = "UP"
        self.db.log_event("RECOVERY" if boots else "START",
                          f"Node {self.node_id} is UP. Applied {applied} update(s) from "
                          f"{', '.join(reached) or 'no reachable peers'}.")
        if boots:
            self.db.log_event("DNS", f"SIMULATED DNS: {config.NODES[self.node_id]['domain']} record restored.")

    def periodic_sync(self):
        while True:
            time.sleep(config.SYNC_INTERVAL)
            if self.state != "UP":
                continue
            try:
                for peer_id in self.peer_ids:
                    if self.peer_status(peer_id) != "DOWN":
                        self.replicator.pull(peer_id)
            except Exception as err:
                print(f"sync error: {err}", flush=True)

    # ---- queries ----------------------------------------------------------
    def products(self):
        with self.db.connect() as con:
            statuses = {r["node_id"]: r["status"] for r in con.execute("SELECT node_id,status FROM nodes")}
            rows = con.execute("SELECT * FROM products WHERE deleted=0 ORDER BY product_id").fetchall()
        statuses[self.node_id] = self.state
        return [dict(public(r), record_type="replica" if r["is_replica"] else "owned",
                     owner_status=statuses[r["owner_node"]]) for r in rows]

    def health(self):
        with self.db.connect() as con:
            # Sum of record versions: equal on all nodes exactly when they are in step.
            version = con.execute("SELECT COALESCE(SUM(version),0) FROM products").fetchone()[0]
            owned = con.execute("SELECT COUNT(*) FROM products WHERE owner_node=? AND deleted=0",
                                (self.node_id,)).fetchone()[0]
        return {"node_id": self.node_id, "state": self.state, "data_version": version,
                "owned_products": owned, "pid": os.getpid()}


def create_app(node):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024

    def cluster_only(view):
        """Only the portal and peer nodes know the cluster token."""
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not hmac.compare_digest(request.headers.get("X-Cluster-Token", ""), node.token):
                abort(403, "Cluster token required.")
            return view(*args, **kwargs)
        return wrapped

    def payload():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, "A JSON object is required.")
        return data

    def require_up():
        if node.state != "UP":
            abort(503, f"Node {node.node_id} is still recovering. Try again in a few seconds.")

    @app.errorhandler(validation.Invalid)
    def invalid(err):
        return jsonify(error=str(err)), 400

    @app.errorhandler(reservations.Rejected)
    def rejected(err):
        return jsonify(error=str(err)), err.status

    @app.errorhandler(HTTPException)
    def http_error(err):
        return jsonify(error=err.description), err.code

    @app.get("/api/health")
    def health():
        return jsonify(node.health())

    @app.get("/api/products")
    def products():
        return jsonify(served_by=node.node_id, products=node.products())

    @app.post("/api/sync")
    @cluster_only
    def sync():
        data = payload()
        source, records = data.get("from_node"), data.get("products")
        if source not in node.peer_ids or not isinstance(records, list):
            abort(400, "from_node and products are required.")
        results = []
        for rec in records:
            # A push may only carry records that the sender itself owns.
            ok = isinstance(rec, dict) and rec.get("owner_node") == source
            results.append({"product_id": rec.get("product_id") if isinstance(rec, dict) else None,
                            "result": node.replicator.apply(rec, source, "RECEIVE") if ok else "rejected"})
        return jsonify(results=results)

    @app.get("/api/sync/changes/<int:version>")
    @cluster_only
    def changes(version):
        """Records changed after `version`, this node's local change sequence number."""
        with node.db.connect() as con:
            con.execute("BEGIN")  # one consistent snapshot for both queries
            rows = con.execute("SELECT * FROM products WHERE local_seq>? ORDER BY local_seq", (version,)).fetchall()
            latest = con.execute("SELECT COALESCE(MAX(local_seq),0) FROM products").fetchone()[0]
        return jsonify(node_id=node.node_id, latest_version=latest, changes=[public(r) for r in rows])

    @app.post("/api/sync/pull")
    @cluster_only
    def pull_now():
        require_up()
        results = node.replicator.pull_all()
        summary = ", ".join(f"Node {k}: {'unreachable' if v is None else f'{v} applied'}" for k, v in results.items())
        node.db.log_event("SYNC", f"Manual synchronization - {summary}.")
        return jsonify(results={str(k): v for k, v in results.items()})

    @app.post("/api/reserve")
    @cluster_only
    def reserve():
        require_up()
        raw = payload()
        data = validation.reservation(raw)
        forwarded_by = request.headers.get("X-Forwarded-By", type=int)
        product = next((p for p in node.products() if p["product_id"] == data["product_id"]), None)
        if not product:
            abort(404, "Product not found.")
        owner = product["owner_node"]

        if owner == node.node_id:
            saved, replayed = reservations.process(node, data, forwarded_by or node.node_id)
            return jsonify(reservation=saved, replayed=replayed), 200 if replayed else 201

        # Not the owner: forward. A replica is NEVER modified by a reservation.
        if forwarded_by:
            abort(409, "Forwarding loop prevented.")
        coop = config.NODES[owner]["coop"]
        offline = f"Reservation rejected: {coop} (Node {owner}) is offline. Only the owner can change its stock."
        if node.peer_status(owner) in ("DOWN", "RECOVERING"):
            node.db.log_event("REJECTED", offline)
            return jsonify(error=offline), 503
        node.db.log_event("FORWARD", f"Forwarding reservation for {product['name']} to owner Node {owner}.")
        try:
            status, body = http.call(config.NODES[owner]["http_port"], "POST", "/api/reserve", data,
                                     token=node.token, headers={"X-Forwarded-By": node.node_id}, timeout=12)
        except http.Unreachable:
            node.db.log_event("REJECTED", offline)
            return jsonify(error=offline), 503
        except http.Unknown:
            return jsonify(error="The owner node did not reply in time. Check My Reservations, or press "
                                 "Confirm again: you will not be charged twice.", unknown=True), 504
        return jsonify(body), status

    @app.get("/api/reservations")
    @cluster_only
    def list_reservations():
        with node.db.connect() as con:
            rows = con.execute("SELECT * FROM reservations ORDER BY created_at DESC, rowid DESC").fetchall()
        return jsonify(reservations=[{k: r[k] for k in r.keys() if k != "request_id"} for r in rows])

    @app.post("/api/auth")
    @cluster_only
    def auth():
        data = payload()
        with node.db.connect() as con:
            user = con.execute("SELECT * FROM users WHERE username=?", (str(data.get("username")),)).fetchone()
        if not user or not check_password_hash(user["password_hash"], str(data.get("password"))):
            abort(401, "Invalid username or password.")
        return jsonify(node_id=node.node_id)

    # ---- owner-only product management ------------------------------------
    def acting_owner():
        require_up()
        if request.headers.get("X-Acting-Coop", type=int) != node.node_id:
            abort(403, "You may only manage your own cooperative's products.")

    def owned_row(con, product_id, expected_version):
        row = con.execute("SELECT * FROM products WHERE product_id=? AND deleted=0", (product_id,)).fetchone()
        if not row:
            abort(404, "Product not found.")
        if row["owner_node"] != node.node_id:
            abort(403, "This record is a read-only replica. Only its owner may change it.")
        # Optimistic locking: don't overwrite stock that a reservation just changed.
        if validation.integer(expected_version, "version") != row["version"]:
            abort(409, f"{row['name']} changed since you opened it (now v{row['version']}, "
                       f"{row['stock']:g} kg). Review the latest values and try again.")
        return row

    @app.post("/api/coop/products")
    @cluster_only
    def create_product():
        acting_owner()
        item = validation.product(payload())
        with node.db.connect(write=True) as con:
            product_id = con.execute("SELECT COALESCE(MAX(product_id),?)+1 FROM products WHERE owner_node=?",
                                     (node.node_id * 10000, node.node_id)).fetchone()[0]
            con.execute("INSERT INTO products VALUES (?,?,?,?,?,?,1,?,0,0,?)",
                        (product_id, item["name"], item["category"], item["price"], item["stock"],
                         node.node_id, config.now(), node.db.next_seq(con)))
            node.db.log_event("PRODUCT", f"Added {item['name']} (v1).", con)
        node.replicator.push(product_id)
        return jsonify(product_id=product_id, version=1), 201

    @app.put("/api/coop/products/<int:product_id>")
    @cluster_only
    def update_product(product_id):
        acting_owner()
        data = payload()
        item = validation.product(data)
        with node.db.connect(write=True) as con:
            row = owned_row(con, product_id, data.get("version"))
            version = row["version"] + 1
            con.execute("UPDATE products SET name=?,category=?,price=?,stock=?,version=?,updated_at=?,local_seq=? "
                        "WHERE product_id=? AND owner_node=?",
                        (item["name"], item["category"], item["price"], item["stock"], version, config.now(),
                         node.db.next_seq(con), product_id, node.node_id))
            node.db.log_event("PRODUCT", f"Updated {item['name']} to v{version}: PHP {item['price']:g}/kg, "
                                         f"{item['stock']:g} kg.", con)
        node.replicator.push(product_id)
        return jsonify(product_id=product_id, version=version)

    @app.delete("/api/coop/products/<int:product_id>")
    @cluster_only
    def delete_product(product_id):
        acting_owner()
        with node.db.connect(write=True) as con:
            row = owned_row(con, product_id, payload().get("version"))
            con.execute("UPDATE products SET deleted=1,stock=0,version=version+1,updated_at=?,local_seq=? "
                        "WHERE product_id=? AND owner_node=?",
                        (config.now(), node.db.next_seq(con), product_id, node.node_id))
            node.db.log_event("PRODUCT", f"Deleted {row['name']} (v{row['version'] + 1}).", con)
        node.replicator.push(product_id)
        return jsonify(product_id=product_id)

    @app.get("/api/cluster")
    @cluster_only
    def cluster():
        """This node's view of the cluster, for the status dashboard."""
        with node.db.connect() as con:
            def rows(sql):
                return [dict(r) for r in con.execute(sql)]
            peers = rows("SELECT node_id,status,missed,last_heartbeat FROM nodes")
            events = rows("SELECT * FROM event_logs ORDER BY id DESC LIMIT 80")
            syncs = rows("SELECT * FROM synchronization_logs ORDER BY id DESC LIMIT 60")
            replicas = rows("SELECT product_id,name,owner_node,version,stock,price,deleted,is_replica FROM products")
        return jsonify(health=node.health(), peers=peers, events=events, sync_logs=syncs,
                       replicas=replicas, heartbeats=list(node.heartbeat.recent))

    return app


def main():
    parser = argparse.ArgumentParser(description="AgriLink cooperative node")
    parser.add_argument("--id", type=int, choices=sorted(config.NODES), required=True)
    parser.add_argument("--supervised", action="store_true", help="exit when the parent process goes away")
    args = parser.parse_args()
    token = os.environ.get("AGRILINK_CLUSTER_TOKEN")
    if not token:
        sys.exit("AGRILINK_CLUSTER_TOKEN is not set. Start the system with: python main.py")

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    if args.supervised:  # the portal holds our stdin open; EOF means it has exited
        def watch_parent():
            sys.stdin.buffer.read()
            os._exit(0)
        threading.Thread(target=watch_parent, daemon=True).start()

    node = Node(args.id, token)
    server = make_server(config.HOST, config.NODES[args.id]["http_port"], create_app(node), threaded=True)
    node.heartbeat.start()
    threading.Thread(target=node.join_cluster, daemon=True).start()
    threading.Thread(target=node.periodic_sync, daemon=True).start()
    print(f"Node {args.id} listening: HTTP {config.NODES[args.id]['http_port']}, "
          f"TCP heartbeat {config.NODES[args.id]['tcp_port']}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
