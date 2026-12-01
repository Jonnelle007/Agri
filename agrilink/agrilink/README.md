# AgriLink

A distributed web-based produce listing and reservation network for farmer cooperatives.

> **Local prototype simulation.** The three cooperative nodes are three separate processes on one
> machine, each with its own SQLite database and ports. This is not a three-server cloud deployment.
> DNS is **simulated**; no real DNS record is created or changed.

## Run it

Tested on Linux with Python 3.13. Replit (configured for 3.12), Windows and macOS have not been tested.

**Replit:** create a Python Repl, upload the contents of this folder (including the hidden `.replit`
file), run `pip install -r requirements.txt` in the Shell if Flask is not installed automatically,
then press **Run**. If login or reservation is refused inside the preview pane, open the app in a new
tab. To publish, use a Reserved VM deployment (background threads need an always-on machine).

**Your own computer:**

    python -m venv .venv
    source .venv/bin/activate        # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    python main.py                   # add --reset for fresh demo data

Open http://localhost:5000. Stop with Ctrl+C.

| Account | Password |
|---|---|
| coop_a, coop_b, coop_c | coop123 |

If port 5000 is busy (macOS AirPlay often uses it), run `PORT=8000 python main.py`.
Node ports are 5001-5003 (HTTP) and 6001-6003 (TCP); change them with `AGRILINK_HTTP_BASE` and
`AGRILINK_TCP_BASE`.

## Architecture

    Browser
       |
    Web portal :5000   pages, simulated DNS, Stop/Start controls. Holds no product data.
       |  REST + JSON
       +-- Node 1 (Coop A)  HTTP :5001  heartbeat TCP :6001  data/node1.db
       +-- Node 2 (Coop B)  HTTP :5002  heartbeat TCP :6002  data/node2.db
       +-- Node 3 (Coop C)  HTTP :5003  heartbeat TCP :6003  data/node3.db

| File | Responsibility |
|---|---|
| `main.py` | Starts the three nodes and the portal |
| `agrilink/node.py` | Node REST API, owner-only writes, recovery |
| `agrilink/reservations.py` | Transaction that prevents overselling |
| `agrilink/replication.py` | Version-based push and pull |
| `agrilink/heartbeat.py` | TCP PING/PONG and failure detection |
| `agrilink/db.py` | Database schema and seed data |
| `agrilink/gateway.py` | Web routes, login, CSRF protection |
| `agrilink/cluster.py` | Combined cluster status, entry-node selection |
| `agrilink/dns_sim.py` | Simulated DNS records |
| `agrilink/supervisor.py` | Starts and kills node processes |

## How the distributed parts work

**Ownership.** Each product has one `owner_node`. Only that node creates new versions. Other nodes
keep read-only copies (`is_replica = 1`). Each node seeds only its own products; the rest arrive by
replication.

**Reservation.** The portal picks a healthy node from the DNS pool (round robin). If that node is not
the owner, it forwards the request to the owner. The owner runs `BEGIN IMMEDIATE`, subtracts stock
with `... WHERE stock >= ?`, increases the version, saves the reservation and commits. Concurrent
requests are therefore processed one at a time. A `request_id` stops a retry or double click from
deducting twice. Dashboard edits must quote the version they were based on, so an old form cannot
overwrite a newer sale.

**Replication.** After a commit the owner pushes the record to both peers (`POST /api/sync`).
A receiver applies it only if the version is higher. Every 10 seconds, and on recovery, nodes also
pull `GET /api/sync/changes/<n>` to repair missed pushes. Here `<n>` is the serving node's change
sequence number (one number covering all its records), not a single product's version. Deletes are
kept as tombstones so they replicate too.

**Heartbeat.** Every 5 s each node sends `PING` to both peers over TCP and expects `PONG`. Three
consecutive misses (about 10-15 s) mark the peer DOWN. A restarted node answers `RECOVERING`, pulls
missed updates, then answers `UP`. It waits 6 s first so the state can be seen in a demo
(`AGRILINK_RECOVERY_DELAY`).

**Data version** on the status page is the sum of all record versions in that node's database.
Equal numbers mean the nodes are in step.

## REST API (each node)

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Node health |
| `GET /api/products` | Owned and replicated listings |
| `POST /api/reserve` * | Reserve, or forward to the owner |
| `POST /api/sync` * | Receive updates from the owner |
| `GET /api/sync/changes/<n>` * | Changes after sequence `n` |

\* Requires the `X-Cluster-Token` header, generated at each start. Node ports listen on 127.0.0.1
only. From the browser you can view `/node/1/api/health` and `/node/1/api/products` (also 2 and 3).

## Demonstration script

Start with `python main.py --reset`.

1. **Search:** open the home page; five products from three cooperatives.
2. **Reservation:** reserve 5 kg of Tomato. Stock goes 120 to 115. On Node Status, the replica
   comparison shows 115 kg and v2 on all three nodes.
3. **Overselling:** log in as `coop_a`, set Eggplant stock to 5. On Node Status, Overselling test:
   choose Eggplant, 5 kg, send. One succeeds, one is rejected.
4. **Failure:** on Node Status press Stop Node on Node 3. Within about 15 s it turns red, Banana
   shows Node Offline and Node 3's DNS records show Removed.
5. **Reservation during failure:** the Banana Reserve button is disabled. (A request sent anyway is
   rejected by the backend.)
6. **Recovery:** while Node 3 is stopped, change Tomato stock as `coop_a`. Press Start Node. Watch
   RECOVERING, then UP; Node 3's database catches up and DNS records are restored.
7. **Versions:** log in as `coop_b`, change White Rice stock. The version rises on all three nodes.

## Tests

    python -m unittest tests.test_demos -v

Starts a separate copy on other ports with temporary databases and checks all seven demos, plus
30 simultaneous buyers, security checks and a full restart. Takes about a minute.

## Limitations (worth stating in your report)

- Stop/Start kills and launches real processes, but network partitions are not simulated.
- If an owner node is down, its products cannot be sold. This favours consistency over availability.
- Reservations are stored only on the owner node, so they are hidden while it is down.
- Buyers have no accounts: My Reservations shows everyone's names and contact numbers.
- Node Status controls are open to any visitor, and demo passwords are public. Do not use real data.
- The web portal is a single point of failure.
- Flask's built-in server is used; this is not a production setup.
- Delete all three databases together (`--reset`). Deleting just one restarts its version numbers,
  and peers would ignore them as outdated.
