"""Shared settings for the portal (gateway) and the three cooperative nodes.

LOCAL PROTOTYPE SIMULATION: the three "nodes" are three separate OS processes on
one machine, each with its own SQLite file and its own HTTP and TCP ports.
This is not a three-server cloud deployment.
"""
import os
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("AGRILINK_DATA_DIR", os.path.join(BASE_DIR, "data"))

HOST = "127.0.0.1"  # node ports are private to this machine
GATEWAY_PORT = int(os.environ.get("PORT", "5000"))
HTTP_BASE = int(os.environ.get("AGRILINK_HTTP_BASE", "5000"))  # nodes: 5001-5003
TCP_BASE = int(os.environ.get("AGRILINK_TCP_BASE", "6000"))    # heartbeat: 6001-6003

HEARTBEAT_INTERVAL = 5.0   # seconds between PINGs
HEARTBEAT_TIMEOUT = 2.0    # seconds to wait for a PONG
HEARTBEAT_MAX_MISSES = 3   # three misses (~10-15 s) => DOWN
SYNC_INTERVAL = 10.0       # periodic background pull that repairs missed pushes
RECOVERY_DELAY = float(os.environ.get("AGRILINK_RECOVERY_DELAY", "6"))  # so RECOVERING is visible in a demo

LOW_STOCK_KG = 20
MAIN_DOMAIN = "www.agrilink.example"
DNS_TTL = 60

NODES = {
    i: {
        "node_id": i,
        "letter": letter,
        "name": f"Node {i}",
        "coop": f"Cooperative {letter}",
        "short": f"Coop {letter}",
        "username": f"coop_{letter.lower()}",
        "domain": f"node{i}.agrilink.example",
        "sim_ip": f"10.10.0.{i}",  # documentation-only simulated address
        "http_port": HTTP_BASE + i,
        "tcp_port": TCP_BASE + i,
    }
    for i, letter in ((1, "A"), (2, "B"), (3, "C"))
}

DEMO_PASSWORD = "coop123"
CATEGORIES = ["Vegetables", "Fruits", "Grains", "Root Crops", "Others"]

# Each node seeds ONLY the products it owns; the others arrive by replication.
SEED = {
    1: [(10001, "Tomato", "Vegetables", 60, 120), (10002, "Eggplant", "Vegetables", 70, 15)],
    2: [(20001, "White Rice", "Grains", 52, 300), (20002, "Cabbage", "Vegetables", 40, 60)],
    3: [(30001, "Banana", "Fruits", 45, 80)],
}

PH_TZ = timezone(timedelta(hours=8))  # Philippine time


def now():
    return datetime.now(PH_TZ).isoformat(timespec="seconds")


def today():
    return datetime.now(PH_TZ).date()
