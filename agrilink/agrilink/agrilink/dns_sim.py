"""SIMULATED DNS record manager. No real or public DNS records are touched."""
from . import config


def records(statuses):
    """Build the record set from node statuses {node_id: 'UP' | 'DOWN' | 'RECOVERING'}."""
    result = []
    for node_id, node in config.NODES.items():
        healthy = statuses[node_id] == "UP"
        for name in (config.MAIN_DOMAIN, node["domain"]):
            result.append({"name": name, "type": "A", "value": node["sim_ip"], "ttl": config.DNS_TTL,
                           "node_id": node_id, "active": healthy})
    result.sort(key=lambda r: (r["name"] != config.MAIN_DOMAIN, r["node_id"]))
    return result
