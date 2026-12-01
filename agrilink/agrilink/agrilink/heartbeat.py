"""TCP heartbeat monitoring using the socket module and threads.

Protocol (one line each way, over a fresh TCP connection):
    ->  PING <sender_node_id> <cluster_token>
    <-  PONG <node_id> <STATE>          STATE = UP | RECOVERING
"""
import os
import socket
import socketserver
import threading
import time
from collections import deque

from . import config


class _Handler(socketserver.StreamRequestHandler):
    timeout = config.HEARTBEAT_TIMEOUT

    def handle(self):
        try:
            parts = self.rfile.readline(200).decode("ascii", "replace").split()
            if len(parts) == 3 and parts[0] == "PING" and parts[2] == self.server.node.token:
                self.wfile.write(f"PONG {self.server.node.node_id} {self.server.node.state}\n".encode())
        except OSError:
            pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows this would allow two listeners


class Heartbeat:
    def __init__(self, node):
        self.node = node
        self.recent = deque(maxlen=20)  # in-memory feed shown on the status page

    def start(self):
        server = _Server((config.HOST, config.NODES[self.node.node_id]["tcp_port"]), _Handler)
        server.node = self.node
        threading.Thread(target=server.serve_forever, daemon=True).start()
        # One sender thread per peer, so a slow peer never delays the other one.
        for peer_id in self.node.peer_ids:
            threading.Thread(target=self._loop, args=(peer_id,), daemon=True).start()

    def ping(self, peer_id):
        """Return the peer's reported state, or None if no valid PONG arrived."""
        try:
            address = (config.HOST, config.NODES[peer_id]["tcp_port"])
            with socket.create_connection(address, timeout=config.HEARTBEAT_TIMEOUT) as sock:
                sock.sendall(f"PING {self.node.node_id} {self.node.token}\n".encode())
                parts = sock.makefile("r").readline(100).split()
            if len(parts) == 3 and parts[0] == "PONG" and parts[1] == str(peer_id):
                return parts[2]
        except OSError:
            pass
        return None

    def _loop(self, peer_id):
        while True:
            started = time.monotonic()
            try:
                state = self.ping(peer_id)
                rtt = round((time.monotonic() - started) * 1000, 1)
                self.recent.appendleft({"ts": config.now(), "from": self.node.node_id, "to": peer_id,
                                        "result": f"PONG ({state})" if state else "MISSED",
                                        "rtt_ms": rtt if state else None})
                self._record(peer_id, state)
            except Exception as err:  # a monitoring thread must never die silently
                print(f"heartbeat error: {err}", flush=True)
            time.sleep(max(0.1, config.HEARTBEAT_INTERVAL - (time.monotonic() - started)))

    def _record(self, peer_id, state):
        db, peer = self.node.db, config.NODES[peer_id]
        label = f"{peer['name']} ({peer['coop']})"
        with db.connect(write=True) as con:
            row = con.execute("SELECT status, missed FROM nodes WHERE node_id=?", (peer_id,)).fetchone()
            old = row["status"]
            if state:
                new = "UP" if state == "UP" else "RECOVERING"
                con.execute("UPDATE nodes SET status=?, missed=0, last_heartbeat=? WHERE node_id=?",
                            (new, config.now(), peer_id))
                if new == "RECOVERING" and old != new:
                    db.log_event("RECOVERY", f"{label} is reconnecting (RECOVERING).", con)
                elif new == "UP" and old in ("DOWN", "RECOVERING"):
                    db.log_event("RECOVERY", f"{label} is UP again.", con)
                    db.log_event("DNS", f"SIMULATED DNS: restored {peer['domain']} in {config.MAIN_DOMAIN} pool.", con)
            else:
                missed = row["missed"] + 1
                new = "DOWN" if missed >= config.HEARTBEAT_MAX_MISSES else old
                con.execute("UPDATE nodes SET status=?, missed=? WHERE node_id=?", (new, missed, peer_id))
                db.log_event("HEARTBEAT", f"Missed heartbeat #{missed} from {label}.", con)
                if new == "DOWN" and old != "DOWN":
                    db.log_event("FAILURE", f"{label} marked DOWN after {missed} missed heartbeats. "
                                            "Its products are now Node Offline.", con)
                    db.log_event("DNS", f"SIMULATED DNS: removed {peer['domain']} from {config.MAIN_DOMAIN} pool.", con)
            con.execute("DELETE FROM event_logs WHERE id <= (SELECT MAX(id) FROM event_logs) - 500")
