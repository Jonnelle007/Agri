"""Reservation processing. Runs ONLY on the node that owns the product."""
import secrets
import sqlite3

from . import config


class Rejected(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def process(node, data, entry_node):
    """Atomically check stock, subtract it, bump the version and record the reservation.

    Returns (reservation_dict, replayed).
    """
    db = node.db
    try:
        with db.connect(write=True) as con:  # exclusive writer from here to COMMIT
            previous = con.execute("SELECT * FROM reservations WHERE request_id=?",
                                   (data["request_id"],)).fetchone()
            if previous:  # same request retried: return the original, don't deduct twice
                if (previous["product_id"], previous["quantity"], previous["buyer_name"]) != (
                        data["product_id"], data["quantity"], data["buyer_name"]):
                    raise Rejected("This form was already used. Reload the page for a new reservation.")
                return dict(previous), True

            product = con.execute("SELECT * FROM products WHERE product_id=? AND owner_node=? AND deleted=0",
                                  (data["product_id"], node.node_id)).fetchone()
            if not product:
                raise Rejected("This product is no longer available.", 404)

            quantity = data["quantity"]
            # The WHERE clause re-checks stock inside the UPDATE itself (belt and braces).
            updated = con.execute(
                "UPDATE products SET stock=ROUND(stock-?,2), version=version+1, updated_at=?, local_seq=? "
                "WHERE product_id=? AND owner_node=? AND stock>=?",
                (quantity, config.now(), db.next_seq(con), data["product_id"], node.node_id, quantity))
            if updated.rowcount != 1:
                raise Rejected(f"Insufficient stock: you asked for {quantity:g} kg of {product['name']} "
                               f"but only {product['stock']:g} kg is available.")

            reference = (f"AGL-{config.NODES[node.node_id]['letter']}-{config.today():%Y%m%d}-"
                         f"{secrets.token_hex(3).upper()}")
            row = (reference, data["request_id"], data["product_id"], product["name"], node.node_id,
                   data["buyer_name"], data["contact"], quantity, product["price"],
                   round(product["price"] * quantity, 2), data["pickup_date"], "Confirmed", entry_node, config.now())
            con.execute(f"INSERT INTO reservations VALUES ({','.join('?' * len(row))})", row)
            db.log_event("RESERVATION", f"{reference}: {quantity:g} kg {product['name']} reserved "
                                        f"(entered via Node {entry_node}).", con)
            saved = dict(con.execute("SELECT * FROM reservations WHERE reference=?", (reference,)).fetchone())
    except Rejected as err:
        db.log_event("REJECTED", f"Reservation rejected: {err}")
        raise
    except sqlite3.OperationalError:
        raise Rejected("The database is busy. Please try again.", 503) from None

    node.replicator.push(data["product_id"])  # replicate the new stock (background)
    return saved, False
