"""End-to-end tests of the seven demonstrations against real processes.

    python -m unittest tests.test_demos -v

Uses its own temporary databases and ports, so it does not touch your demo data.
Takes about 1-2 minutes because it waits for real heartbeat timeouts.
"""
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT, HTTP_BASE, TCP_BASE = 18000, 18100, 18200
BASE = f"http://127.0.0.1:{PORT}"
TODAY = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
TOMATO, EGGPLANT, RICE, CABBAGE, BANANA = 10001, 10002, 20001, 20002, 30001


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        _, page = self.raw("GET", "/login")
        self.csrf = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)

    def raw(self, method, path, data=None, headers=None):
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
        try:
            with self.opener.open(req, timeout=40) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode()

    def json(self, method, path, body=None, csrf=True):
        headers = {"Content-Type": "application/json"}
        if csrf:
            headers["X-CSRF-Token"] = self.csrf
        status, text = self.raw(method, path, None if body is None else json.dumps(body).encode(), headers)
        return status, json.loads(text)

    def login(self, username, password="coop123"):
        form = urllib.parse.urlencode({"username": username, "password": password, "csrf_token": self.csrf})
        status, page = self.raw("POST", "/login", form.encode())
        found = re.search(r'name="csrf-token" content="([^"]+)"', page)
        self.csrf = found.group(1)
        return status, page

    def reserve(self, product_id, quantity, **extra):
        body = {"product_id": product_id, "quantity": quantity, "buyer_name": "Juan Dela Cruz",
                "contact": "0917 123 4567", "pickup_date": TODAY, "request_id": str(uuid.uuid4()), **extra}
        return self.json("POST", "/ui/reserve", body)


def wait_for(check, timeout=40, message="condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            value = check()
            if value:
                return value
        except (OSError, KeyError, ValueError):
            pass
        time.sleep(0.25)
    raise AssertionError(f"Timed out waiting for {message}")


class AgriLinkDemos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = tempfile.mkdtemp(prefix="agrilink-test-")
        env = dict(os.environ, PORT=str(PORT), AGRILINK_HTTP_BASE=str(HTTP_BASE),
                   AGRILINK_TCP_BASE=str(TCP_BASE), AGRILINK_DATA_DIR=cls.data)
        cls.server = subprocess.Popen([sys.executable, "main.py"], cwd=ROOT, env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        wait_for(lambda: urllib.request.urlopen(BASE + "/login", timeout=2).status == 200, message="web server")
        cls.client = Client()
        cls().wait_all_up()

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        shutil.rmtree(cls.data, ignore_errors=True)

    # ---- helpers -----------------------------------------------------------
    def status(self):
        return self.client.json("GET", "/ui/status")[1]

    def node(self, node_id):
        return self.status()["nodes"][node_id - 1]

    def record(self, node_id, product_id):
        con = sqlite3.connect(os.path.join(self.data, f"node{node_id}.db"), timeout=5)
        try:
            con.row_factory = sqlite3.Row
            row = con.execute("SELECT * FROM products WHERE product_id=?", (product_id,)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def wait_replicated(self, product_id, **expected):
        wait_for(lambda: all(all(self.record(n, product_id)[k] == v for k, v in expected.items())
                             for n in (1, 2, 3)), message=f"replication of {product_id} {expected}")

    def wait_all_up(self):
        def ready():
            s = self.status()
            return (all(n["status"] == "UP" and n["self_state"] == "UP" for n in s["nodes"])
                    and all(p["status"] == "UP" for p in s["peers"]) and len(s["peers"]) == 6
                    and len({n["data_version"] for n in s["nodes"]}) == 1
                    and len(s["replicas"]) >= 5 and all(len(r["copies"]) == 3 for r in s["replicas"]))
        wait_for(ready, message="all nodes UP and in step")

    def coop(self, letter):
        client = Client()
        self.assertEqual(client.login(f"coop_{letter}")[0], 200)
        return client

    def set_stock(self, client, product_id, stock):
        products = client.json("GET", "/ui/coop/data")[1]["products"]
        p = next(p for p in products if p["product_id"] == product_id)
        status, out = client.json("PUT", f"/ui/coop/products/{product_id}",
                                  {**{k: p[k] for k in ("name", "category", "price", "version")}, "stock": stock})
        self.assertEqual(status, 200, out)
        return p["version"], out["version"]

    # ---- the demos, in order ------------------------------------------------
    def test_0_pages_and_seed(self):
        for path in ("/", "/reservations", "/login", "/status", f"/reserve/{TOMATO}"):
            self.assertEqual(self.client.raw("GET", path)[0], 200, path)
        self.assertEqual(self.client.raw("GET", "/reserve/999")[0], 404)
        for node_id in (1, 2, 3):
            for product_id in (TOMATO, EGGPLANT, RICE, CABBAGE, BANANA):
                rec = self.record(node_id, product_id)
                self.assertEqual(rec["is_replica"], int(rec["owner_node"] != node_id))

    def test_1_search(self):
        products = self.client.json("GET", "/ui/products")[1]["products"]
        self.assertEqual({p["name"] for p in products}, {"Tomato", "Eggplant", "White Rice", "Cabbage", "Banana"})
        self.assertEqual({p["coop"] for p in products}, {"Cooperative A", "Cooperative B", "Cooperative C"})
        self.assertEqual(next(p for p in products if p["name"] == "Eggplant")["availability"], "Low Stock")

    def test_2_reservation(self):
        entries = set()
        status, out = self.client.reserve(TOMATO, 5)
        self.assertEqual(status, 201, out)
        self.assertRegex(out["reservation"]["reference"], r"^AGL-A-\d{8}-[0-9A-F]{6}$")
        self.assertEqual(out["reservation"]["total_price"], 300)
        self.wait_replicated(TOMATO, stock=115.0, version=2)
        rows = self.client.json("GET", "/ui/reservations")[1]["reservations"]
        self.assertIn(out["reservation"]["reference"], [r["reference"] for r in rows])
        # Entry node rotates, so some requests must be forwarded to the owner.
        for _ in range(3):
            entries.add(self.client.reserve(CABBAGE, 1)[1]["entry_node"])
        self.assertEqual(entries, {1, 2, 3})
        self.wait_replicated(CABBAGE, stock=57.0, version=4)

    def test_2b_retry_is_not_charged_twice(self):
        request_id = str(uuid.uuid4())
        first = self.client.reserve(RICE, 2, request_id=request_id)
        again = self.client.reserve(RICE, 2, request_id=request_id)
        self.assertEqual((first[0], again[0]), (201, 200))
        self.assertEqual(first[1]["reservation"]["reference"], again[1]["reservation"]["reference"])
        self.assertEqual(self.record(2, RICE)["stock"], 298)

    def test_2c_validation_and_security(self):
        for bad in ({"quantity": -1}, {"quantity": 0}, {"quantity": "nan"}, {"quantity": "abc"},
                    {"buyer_name": ""}, {"contact": "hello"}, {"pickup_date": "2000-01-01"}):
            self.assertEqual(self.client.reserve(RICE, **{"quantity": 1, **bad})[0], 400, bad)
        self.assertEqual(self.client.json("POST", "/ui/synchronize", {}, csrf=False)[0], 400)
        self.assertEqual(Client().json("GET", "/ui/coop/data")[0], 401)
        self.assertEqual(Client().login("coop_a", "wrong")[0], 401)
        a = self.coop("a")
        body = {"name": "Hacked", "category": "Fruits", "price": 1, "stock": 1, "version": 1}
        self.assertEqual(a.json("PUT", f"/ui/coop/products/{BANANA}", body)[0], 403)
        self.assertEqual(a.json("DELETE", f"/ui/coop/products/{BANANA}", {"version": 1})[0], 403)
        # Node APIs refuse callers without the cluster token.
        req = urllib.request.Request(f"http://127.0.0.1:{HTTP_BASE + 1}/api/sync", data=b"{}", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()
        con = sqlite3.connect(os.path.join(self.data, "node1.db"))
        self.assertNotIn("coop123", con.execute("SELECT password_hash FROM users").fetchone()[0])
        con.close()

    def test_3_overselling(self):
        self.set_stock(self.coop("a"), EGGPLANT, 5)
        self.wait_replicated(EGGPLANT, stock=5.0)
        status, out = self.client.json("POST", "/ui/oversell-test", {"product_id": EGGPLANT, "quantity": 5})
        self.assertEqual(status, 200)
        self.assertEqual(sorted(r["success"] for r in out["results"]), [False, True], out)
        self.assertIn("Insufficient stock", next(r["error"] for r in out["results"] if not r["success"]))
        self.wait_replicated(EGGPLANT, stock=0.0)

    def test_3b_many_simultaneous_buyers(self):
        self.set_stock(self.coop("b"), CABBAGE, 10)
        self.wait_replicated(CABBAGE, stock=10.0)
        codes = []
        threads = [threading.Thread(target=lambda: codes.append(Client().reserve(CABBAGE, 1)[0])) for _ in range(30)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((codes.count(201), codes.count(409)), (10, 20), codes)
        self.wait_replicated(CABBAGE, stock=0.0)

    def test_3c_stale_edit_cannot_restore_sold_stock(self):
        a = self.coop("a")
        stale = next(p for p in a.json("GET", "/ui/coop/data")[1]["products"] if p["product_id"] == TOMATO)
        self.assertEqual(self.client.reserve(TOMATO, 1)[0], 201)
        status, out = a.json("PUT", f"/ui/coop/products/{TOMATO}", stale)
        self.assertEqual(status, 409, out)

    def test_4_to_6_failure_and_recovery(self):
        self.wait_all_up()
        # DEMO 4: failure
        started = time.monotonic()
        self.assertEqual(self.client.json("POST", "/ui/nodes/3/stop")[0], 200)
        wait_for(lambda: self.node(3)["status"] == "DOWN"
                 and all(p["status"] == "DOWN" for p in self.status()["peers"] if p["node_id"] == 3),
                 message="Node 3 DOWN")
        elapsed = time.monotonic() - started
        self.assertTrue(9 <= elapsed <= 22, f"detected after {elapsed:.1f}s")
        banana = next(p for p in self.client.json("GET", "/ui/products")[1]["products"] if p["name"] == "Banana")
        self.assertEqual((banana["availability"], banana["reservable"]), ("Node Offline", False))
        s = self.status()
        self.assertEqual({r["node_id"] for r in s["dns"]["records"] if not r["active"]}, {3})
        messages = [e["message"] for e in s["events"]]
        self.assertTrue(any("Missed heartbeat #3" in m for m in messages))
        self.assertTrue(any("removed node3" in m for m in messages))

        # DEMO 5: reservation during failure
        before = self.record(1, BANANA)["stock"]
        status, out = self.client.reserve(BANANA, 2)
        self.assertEqual(status, 503, out)
        self.assertIn("offline", out["error"])
        self.assertEqual(self.record(1, BANANA)["stock"], before)
        self.assertEqual(Client().login("coop_c")[0], 503)

        # Updates that Node 3 will miss (including a delete and a new product)
        a = self.coop("a")
        _, version = self.set_stock(a, TOMATO, 90)
        status, made = a.json("POST", "/ui/coop/products",
                              {"name": "Okra", "category": "Vegetables", "price": 55, "stock": 25})
        self.assertEqual(status, 201, made)
        wait_for(lambda: self.record(2, made["product_id"]), message="Okra on Node 2")
        self.assertEqual(a.json("DELETE", f"/ui/coop/products/{EGGPLANT}",
                                {"version": self.record(1, EGGPLANT)["version"]})[0], 200)
        wait_for(lambda: self.record(2, EGGPLANT)["deleted"], message="delete on Node 2")
        self.assertNotEqual(self.record(3, TOMATO)["stock"], 90)
        self.assertIsNone(self.record(3, made["product_id"]))

        # DEMO 6: recovery
        self.assertEqual(self.client.json("POST", "/ui/nodes/3/start")[0], 200)
        wait_for(lambda: self.node(3)["status"] == "RECOVERING", message="RECOVERING to be visible")
        self.wait_all_up()
        self.assertEqual((self.record(3, TOMATO)["stock"], self.record(3, TOMATO)["version"]), (90.0, version))
        self.assertEqual(self.record(3, made["product_id"])["name"], "Okra")
        self.assertEqual(self.record(3, EGGPLANT)["deleted"], 1)
        s = self.status()
        self.assertTrue(all(r["active"] for r in s["dns"]["records"]))
        self.assertTrue(any("restored node3" in e["message"] for e in s["events"]))
        self.assertEqual(self.client.reserve(BANANA, 2)[0], 201)

    def test_7_version_sync(self):
        self.wait_all_up()
        old, new = self.set_stock(self.coop("b"), RICE, 250)
        self.assertEqual(new, old + 1)
        self.wait_replicated(RICE, stock=250.0, version=new)

    def test_8_old_and_duplicate_updates_ignored(self):
        # Talk to Node 1 directly, as Node 2 would, with an outdated record.
        sys.path.insert(0, ROOT)
        from agrilink.db import Database
        from agrilink.replication import Replicator, public

        scratch = os.path.join(self.data, "copy.db")
        source = sqlite3.connect(os.path.join(self.data, "node1.db"))
        target = sqlite3.connect(scratch)
        source.backup(target)
        source.close()
        target.close()
        db = Database(1)
        db.path = scratch
        replicator = Replicator(type("FakeNode", (), {"node_id": 1, "db": db})())
        with db.connect() as con:
            rice = public(con.execute("SELECT * FROM products WHERE product_id=?", (RICE,)).fetchone())
            tomato = public(con.execute("SELECT * FROM products WHERE product_id=?", (TOMATO,)).fetchone())
        self.assertEqual(replicator.apply(rice, 2, "RECEIVE"), "duplicate")
        self.assertEqual(replicator.apply({**rice, "version": 1, "stock": 999}, 2, "RECEIVE"), "outdated")
        self.assertEqual(replicator.apply({**tomato, "version": 999}, 2, "RECEIVE"), "rejected")
        self.assertEqual(replicator.apply({**rice, "version": rice["version"] + 1}, 2, "RECEIVE"), "applied")

    def test_9_synchronize_button_and_restart_of_all(self):
        status, out = self.client.json("POST", "/ui/synchronize")
        self.assertEqual(status, 200)
        self.assertIn("Node 3", out["message"])
        for node_id in (1, 2, 3):
            self.client.json("POST", f"/ui/nodes/{node_id}/stop")
        self.assertIsNone(self.client.json("GET", "/ui/products")[1]["served_by"])
        self.assertEqual(self.client.reserve(RICE, 1)[0], 503)
        self.assertEqual(self.client.raw("GET", f"/reserve/{RICE}")[0], 503)
        for node_id in (1, 2, 3):
            self.client.json("POST", f"/ui/nodes/{node_id}/start")
        self.wait_all_up()
        self.assertEqual(self.record(2, RICE)["stock"], 250)


if __name__ == "__main__":
    unittest.main()
