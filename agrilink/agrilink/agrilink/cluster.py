"""The portal's view of the cluster. The portal stores NO product or reservation data."""
import itertools
from concurrent.futures import ThreadPoolExecutor

from . import config, dns_sim, http


class Cluster:
    def __init__(self, token, supervisor):
        self.token = token
        self.supervisor = supervisor
        self._turn = itertools.count()
        self._pool = ThreadPoolExecutor(max_workers=12)
        self._last_health = {}

    def call(self, node_id, method, path, body=None, **kwargs):
        return http.call(config.NODES[node_id]["http_port"], method, path, body, token=self.token, **kwargs)

    def _view(self, node_id):
        try:
            status, body = self.call(node_id, "GET", "/api/cluster", timeout=2)
            return body if status == 200 else None
        except (http.Unreachable, http.Unknown):
            return None

    def snapshot(self):
        """Combine each node's heartbeat view into one status per node."""
        views = dict(zip(config.NODES, self._pool.map(self._view, config.NODES)))
        nodes = {}
        for node_id, info in config.NODES.items():
            opinions, misses, seen = [], [], []
            for observer, view in views.items():
                if observer == node_id or not view:
                    continue
                peer = next(p for p in view["peers"] if p["node_id"] == node_id)
                if peer["last_heartbeat"]:
                    seen.append(peer["last_heartbeat"])
                if view["health"]["state"] == "UP" and peer["status"] != "UNKNOWN":
                    opinions.append(peer["status"])
                    misses.append(peer["missed"])
            own = views[node_id]
            # Status comes from the peers' TCP heartbeats, not from the portal.
            if "DOWN" in opinions:
                status = "DOWN"
            elif "RECOVERING" in opinions:
                status = "RECOVERING"
            elif opinions:
                status = "UP"
            else:  # no healthy peer can judge: fall back to the node itself
                status = own["health"]["state"] if own else "DOWN"
            if own:
                self._last_health[node_id] = own["health"]
            health = self._last_health.get(node_id, {})
            nodes[node_id] = {
                **info, "status": status, "missed": max(misses, default=0),
                "last_heartbeat": max(seen, default=None),
                "process_running": self.supervisor.running(node_id),
                "reachable": own is not None, "self_state": own["health"]["state"] if own else None,
                "data_version": health.get("data_version"),
                "owned_products": health.get("owned_products"),
            }
        return nodes, views

    def dns_pool(self, nodes):
        pool = [i for i, n in nodes.items() if n["status"] == "UP" and n["self_state"] == "UP"]
        # During the few seconds after a restart peers may lag; fall back to any ready node.
        return pool or [i for i, n in nodes.items() if n["self_state"] == "UP"]

    def entry_order(self, nodes):
        """Round-robin over the healthy pool, like DNS load distribution."""
        pool = self.dns_pool(nodes)
        if not pool:
            return []
        start = next(self._turn) % len(pool)
        return pool[start:] + pool[:start]

    def catalogue(self):
        """Product list read from one healthy node's database (owned + replicas)."""
        nodes, _ = self.snapshot()
        for node_id in self.entry_order(nodes):
            try:
                status, body = self.call(node_id, "GET", "/api/products")
            except (http.Unreachable, http.Unknown):
                continue
            if status != 200:
                continue
            for item in body["products"]:
                owner = nodes[item["owner_node"]]
                item["coop"] = owner["coop"]
                item["node_status"] = owner["status"]
                if owner["status"] != "UP":
                    item["availability"] = "Node Offline"
                elif item["stock"] <= 0:
                    item["availability"] = "Out of Stock"
                elif item["stock"] <= config.LOW_STOCK_KG:
                    item["availability"] = "Low Stock"
                else:
                    item["availability"] = "Available"
                item["reservable"] = item["availability"] in ("Available", "Low Stock")
            return {"served_by": node_id, "products": body["products"]}
        return {"served_by": None, "products": []}

    def reserve(self, data, order=None):
        """Send a reservation to an entry node; it forwards to the owner if needed."""
        if order is None:
            order = self.entry_order(self.snapshot()[0])
        for node_id in order:
            try:
                status, body = self.call(node_id, "POST", "/api/reserve", data, timeout=15)
                return status, {**body, "entry_node": node_id}
            except http.Unreachable:
                continue  # never delivered, so trying the next node is safe
            except http.Unknown:
                return 504, {"error": "No reply from the node. Check My Reservations, or press Confirm "
                                      "again: you will not be charged twice.", "unknown": True}
        return 503, {"error": "No cooperative node is available right now."}

    def dns(self, nodes):
        return dns_sim.records({i: n["status"] for i, n in nodes.items()})
