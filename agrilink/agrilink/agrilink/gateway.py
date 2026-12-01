"""Web portal: serves the pages and talks to the three nodes over REST.

It stands in for 'www.agrilink.example' (simulated DNS picks a healthy node for
each request) and as the demo controller that can stop and start node processes.
"""
import hmac
import os
import secrets
import threading
import uuid
from functools import wraps

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from . import config, http


def _secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    os.makedirs(config.DATA_DIR, exist_ok=True)
    path = os.path.join(config.DATA_DIR, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as handle:
            handle.write(secrets.token_hex(32))
    with open(path) as handle:
        return handle.read().strip()


def create_app(cluster):
    app = Flask(__name__, template_folder=os.path.join(config.BASE_DIR, "templates"),
                static_folder=os.path.join(config.BASE_DIR, "static"))
    app.secret_key = _secret_key()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      MAX_CONTENT_LENGTH=64 * 1024)
    if os.environ.get("REPL_ID"):  # Replit shows the app inside an HTTPS iframe
        app.config.update(SESSION_COOKIE_SAMESITE="None", SESSION_COOKIE_SECURE=True,
                          SESSION_COOKIE_PARTITIONED=True)

    # ---- security helpers --------------------------------------------------
    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    @app.before_request
    def check_csrf():
        if request.method in ("POST", "PUT", "DELETE"):
            sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
            if not session.get("csrf") or not hmac.compare_digest(sent, session["csrf"]):
                abort(400, "Your session expired or cookies are blocked. Reload the page "
                           "(on Replit, open the app in a new tab).")

    @app.context_processor
    def inject():
        return {"csrf_token": csrf_token, "coop": config.NODES.get(session.get("coop")),
                "NODES": config.NODES, "CATEGORIES": config.CATEGORIES}

    def coop_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if session.get("coop") not in config.NODES:
                if request.path.startswith("/ui/"):
                    abort(401, "Please log in again.")
                flash("Please log in to open the cooperative dashboard.", "warning")
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, "A JSON object is required.")
        return data

    @app.errorhandler(HTTPException)
    def http_error(err):
        if request.path.startswith(("/ui/", "/api/", "/node/")):
            return jsonify(error=err.description), err.code
        return render_template("error.html", code=err.code, message=err.description), err.code

    # ---- pages --------------------------------------------------------------
    @app.get("/")
    def home():
        return render_template("home.html")

    @app.get("/reserve/<int:product_id>")
    def reserve_page(product_id):
        catalogue = cluster.catalogue()
        if catalogue["served_by"] is None:
            return render_template("error.html", code=503, message="No cooperative node is available."), 503
        product = next((p for p in catalogue["products"] if p["product_id"] == product_id), None)
        if not product:
            abort(404, "That product does not exist.")
        return render_template("reserve.html", product=product, request_id=str(uuid.uuid4()),
                               today=config.today().isoformat())

    @app.get("/reservations")
    def reservations_page():
        return render_template("reservations.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html")
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        node_id = next((i for i, n in config.NODES.items() if n["username"] == username), None)
        error, code = "Invalid username or password.", 401
        if node_id:
            # Accounts live in each cooperative's own node database.
            try:
                status, _ = cluster.call(node_id, "POST", "/api/auth",
                                         {"username": username, "password": password})
                if status == 200:
                    session.clear()
                    session["coop"] = node_id
                    return redirect(url_for("dashboard"))
            except (http.Unreachable, http.Unknown):
                error, code = (f"{config.NODES[node_id]['coop']}'s node is offline. Start it on the "
                               "Node Status page, then log in.", 503)
        flash(error, "danger")
        return render_template("login.html", username=username), code

    @app.post("/logout")
    def logout():
        session.clear()
        flash("You have been logged out.", "success")
        return redirect(url_for("login"))

    @app.get("/coop/dashboard")
    @coop_required
    def dashboard():
        return render_template("dashboard.html")

    @app.get("/status")
    def status_page():
        return render_template("status.html")

    # ---- data used by the pages ---------------------------------------------
    @app.get("/ui/products")
    def ui_products():
        return jsonify(cluster.catalogue())

    @app.post("/ui/reserve")
    def ui_reserve():
        status, result = cluster.reserve(body())
        return jsonify(result), status

    def all_reservations(node_ids):
        rows, offline = [], []
        for node_id in node_ids:
            try:
                status, result = cluster.call(node_id, "GET", "/api/reservations")
                if status != 200:
                    raise http.Unknown("bad status")
                for row in result["reservations"]:
                    rows.append({**row, "coop": config.NODES[row["owner_node"]]["coop"]})
            except (http.Unreachable, http.Unknown):
                offline.append(config.NODES[node_id]["coop"])
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return rows, offline

    @app.get("/ui/reservations")
    def ui_reservations():
        rows, offline = all_reservations(config.NODES)
        return jsonify(reservations=rows, offline=offline)

    @app.get("/ui/coop/data")
    @coop_required
    def coop_data():
        me = session["coop"]
        nodes, views = cluster.snapshot()
        view = views.get(me)
        products, rows = [], []
        if view:
            _, listing = cluster.call(me, "GET", "/api/products")
            products = [p for p in listing["products"] if p["owner_node"] == me]
            rows, _ = all_reservations([me])
        return jsonify(online=bool(view), node=nodes[me], nodes=list(nodes.values()),
                       products=products, reservations=rows)

    def coop_write(method, path, data):
        me = session["coop"]
        try:
            status, result = cluster.call(me, method, path, data, headers={"X-Acting-Coop": me}, timeout=12)
        except http.Unreachable:
            return jsonify(error="Your cooperative's node is offline. Nothing was changed."), 503
        except http.Unknown:
            return jsonify(error="No reply from your node. Check the table before retrying."), 504
        return jsonify(result), status

    @app.post("/ui/coop/products")
    @coop_required
    def coop_create():
        return coop_write("POST", "/api/coop/products", body())

    @app.route("/ui/coop/products/<int:product_id>", methods=["PUT", "DELETE"])
    @coop_required
    def coop_change(product_id):
        return coop_write(request.method, f"/api/coop/products/{product_id}", body())

    # ---- status dashboard and simulation controls ---------------------------
    @app.get("/ui/status")
    def ui_status():
        nodes, views = cluster.snapshot()
        events, syncs, beats, peers = [], [], [], []
        replicas = {}
        for node_id, view in views.items():
            if not view:
                continue
            events += [{**e, "node_id": node_id} for e in view["events"]]
            syncs += [{**s, "node_id": node_id} for s in view["sync_logs"]]
            beats += view["heartbeats"][:8]
            peers += [{**p, "observer": node_id} for p in view["peers"] if p["node_id"] != node_id]
            for rec in view["replicas"]:
                entry = replicas.setdefault(rec["product_id"], {"product_id": rec["product_id"],
                                            "owner_node": rec["owner_node"], "copies": {}})
                if rec["owner_node"] == node_id or "name" not in entry:
                    entry["name"] = rec["name"]
                entry["copies"][node_id] = {k: rec[k] for k in ("version", "stock", "price", "deleted", "is_replica")}

        def newest(items, limit):
            return sorted(items, key=lambda x: (x["ts"], x.get("id", 0)), reverse=True)[:limit]

        return jsonify(
            nodes=list(nodes.values()), peers=peers, heartbeats=newest(beats, 18),
            events=newest(events, 150), sync_logs=newest(syncs, 80),
            replicas=[replicas[k] for k in sorted(replicas)],
            dns={"main_domain": config.MAIN_DOMAIN, "ttl": config.DNS_TTL, "records": cluster.dns(nodes)})

    @app.post("/ui/nodes/<int:node_id>/<action>")
    def node_action(node_id, action):
        if node_id not in config.NODES or action not in ("stop", "start"):
            abort(404, "Unknown node or action.")
        name = f"Node {node_id}"
        if action == "stop":
            changed = cluster.supervisor.stop(node_id)
            return jsonify(message=f"{name} process killed. Peers will mark it DOWN after 3 missed heartbeats "
                                   "(about 10-15 s)." if changed else f"{name} is already stopped.")
        try:
            changed = cluster.supervisor.start(node_id)
        except RuntimeError as err:
            return jsonify(error=str(err)), 500
        return jsonify(message=f"{name} started. It is now RECOVERING and synchronizing with its peers."
                       if changed else f"{name} is already running.")

    @app.post("/ui/synchronize")
    def synchronize():
        lines = []
        for node_id in config.NODES:
            try:
                status, result = cluster.call(node_id, "POST", "/api/sync/pull", {}, timeout=15)
                if status == 200:
                    applied = sum(v or 0 for v in result["results"].values())
                    lines.append(f"Node {node_id}: {applied} update(s) applied")
                else:
                    lines.append(f"Node {node_id}: {result.get('error')}")
            except (http.Unreachable, http.Unknown):
                lines.append(f"Node {node_id}: offline, skipped")
        return jsonify(message="Synchronization finished. " + "; ".join(lines) + ".")

    @app.post("/ui/oversell-test")
    def oversell_test():
        """Demo 3: two buyers press Confirm at the same instant via different nodes."""
        data = body()
        order = cluster.entry_order(cluster.snapshot()[0])
        barrier = threading.Barrier(2)
        results = [None, None]

        def buyer(index):
            payload = {"product_id": data.get("product_id"), "quantity": data.get("quantity"),
                       "buyer_name": f"Test Buyer {index + 1}", "contact": "09170000000",
                       "pickup_date": config.today().isoformat(), "request_id": str(uuid.uuid4())}
            route = order[index % len(order):] + order[:index % len(order)] if order else []
            barrier.wait()
            status, result = cluster.reserve(payload, route)
            results[index] = {"buyer": payload["buyer_name"], "success": status in (200, 201),
                              "entry_node": result.get("entry_node"), "error": result.get("error"),
                              "reference": (result.get("reservation") or {}).get("reference")}

        threads = [threading.Thread(target=buyer, args=(i,)) for i in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return jsonify(results=results)

    # Read-only window into each node's own database, for demonstrations.
    @app.get("/node/<int:node_id>/api/<any(health, products):what>")
    def node_proxy(node_id, what):
        if node_id not in config.NODES:
            abort(404, "Unknown node.")
        try:
            status, result = cluster.call(node_id, "GET", f"/api/{what}")
        except (http.Unreachable, http.Unknown):
            return jsonify(error=f"Node {node_id} is offline."), 503
        return jsonify(result), status

    return app
