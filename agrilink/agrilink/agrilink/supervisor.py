"""Starts and stops the node processes. 'Stop Node' really terminates a process."""
import os
import subprocess
import sys
import threading
import time

from . import config, http


class Supervisor:
    def __init__(self, token):
        self.token = token
        self.processes = {}
        self.lock = threading.Lock()

    def running(self, node_id):
        process = self.processes.get(node_id)
        return process is not None and process.poll() is None

    def start(self, node_id):
        with self.lock:
            if self.running(node_id):
                return False
            os.makedirs(config.DATA_DIR, exist_ok=True)
            env = dict(os.environ, AGRILINK_CLUSTER_TOKEN=self.token, AGRILINK_DATA_DIR=config.DATA_DIR)
            with open(os.path.join(config.DATA_DIR, f"node{node_id}.log"), "a") as log:
                process = subprocess.Popen(
                    [sys.executable, "-m", "agrilink.node", "--id", str(node_id), "--supervised"],
                    cwd=config.BASE_DIR, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log)
            self.processes[node_id] = process
        # Wait until its REST API answers so the caller gets a truthful result.
        for _ in range(100):
            if process.poll() is not None:
                break
            try:
                _, body = http.call(config.NODES[node_id]["http_port"], "GET", "/api/health", timeout=1)
                if body.get("node_id") == node_id:
                    return True
            except (http.Unreachable, http.Unknown):
                pass
            time.sleep(0.1)
        self.stop(node_id)
        raise RuntimeError(f"Node {node_id} failed to start (is port {config.NODES[node_id]['http_port']} "
                           f"in use?). See data/node{node_id}.log")

    def stop(self, node_id):
        with self.lock:
            if not self.running(node_id):
                return False
            process = self.processes[node_id]
            process.kill()  # abrupt, like a real crash
            process.wait(timeout=5)
            process.stdin.close()
            return True

    def stop_all(self):
        for node_id in list(self.processes):
            self.stop(node_id)
