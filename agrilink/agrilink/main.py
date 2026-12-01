"""Start AgriLink: three cooperative node processes plus the web portal.

    python main.py            run
    python main.py --reset    delete the databases first (fresh demo data)
"""
import atexit
import logging
import os
import secrets
import signal
import sys

from werkzeug.serving import make_server

from agrilink import config
from agrilink.cluster import Cluster
from agrilink.gateway import create_app
from agrilink.supervisor import Supervisor


def reset_data():
    for node_id in config.NODES:
        for suffix in (".db", ".db-wal", ".db-shm", ".log"):
            path = os.path.join(config.DATA_DIR, f"node{node_id}{suffix}")
            if os.path.exists(path):
                os.remove(path)


def main():
    token = secrets.token_hex(16)  # shared secret for node-to-node calls
    supervisor = Supervisor(token)
    app = create_app(Cluster(token, supervisor))
    # Bind the web port first: if another copy is running we stop before touching data.
    try:
        server = make_server("0.0.0.0", config.GATEWAY_PORT, app, threaded=True)
    except (OSError, SystemExit):
        sys.exit(f"Port {config.GATEWAY_PORT} is busy. Close the other program or set PORT=8000.")
    if "--reset" in sys.argv:
        reset_data()
        print("Databases reset.")

    atexit.register(supervisor.stop_all)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    try:
        for node_id in config.NODES:
            supervisor.start(node_id)
            print(f"{config.NODES[node_id]['name']} ({config.NODES[node_id]['coop']}) started.")
        print("\nAgriLink - LOCAL PROTOTYPE SIMULATION (3 node processes on one machine)")
        print(f"Open http://localhost:{config.GATEWAY_PORT}\n", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping AgriLink...")
    finally:
        supervisor.stop_all()


if __name__ == "__main__":
    main()
