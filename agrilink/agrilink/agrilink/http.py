"""Tiny JSON-over-HTTP client used for node-to-node and portal-to-node calls."""
import json
import socket
import urllib.error
import urllib.request

# Never send localhost traffic through a system proxy.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Unreachable(Exception):
    """The request never reached the other side (safe to say it was not processed)."""


class Unknown(Exception):
    """The request may or may not have been processed (e.g. reply timed out)."""


def call(port, method, path, body=None, token=None, headers=None, timeout=3.0):
    """Return (status_code, json_body)."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Cluster-Token", token)
    for key, value in (headers or {}).items():
        req.add_header(key, str(value))
    try:
        with _opener.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read() or b"{}")
        except ValueError:
            return err.code, {"error": "Invalid response from node."}
    except urllib.error.URLError as err:
        if isinstance(err.reason, ConnectionRefusedError):
            raise Unreachable(str(err.reason)) from err
        raise Unknown(str(err.reason)) from err
    except (socket.timeout, TimeoutError, ConnectionError, OSError, ValueError) as err:
        raise Unknown(str(err)) from err
