"use strict";
let events = [];
const productNames = {};
const nodeName = id => "Node " + id;

function renderEvents() {
  const filter = $("#eventFilter").value;
  const list = events.filter(e => !filter || (filter === "important" ? e.type !== "HEARTBEAT" : e.type === filter));
  $("#events").innerHTML = list.map(e => `<tr><td>${clock(e.ts)}</td><td>${nodeName(e.node_id)}</td>
    <td>${esc(e.type)}</td><td class="wrap-text">${esc(e.message)}</td></tr>`).join("") || emptyRow(4, "No events.");
}

// Redraw the node cards only when something changed, so buttons stay stable.
let lastCards = "";
function renderNodes(nodes) {
  const html = nodes.map(n => `<div class="card node-card ${TONE[n.status]}" data-node="${n.node_id}">
    <h3>${esc(n.name)}: ${esc(n.coop)}</h3>
    ${badge(n.status)} <span class="muted">process ${n.process_running ? "running" : "stopped"}${
      n.missed ? `, ${n.missed} missed heartbeat(s)` : ""}</span>
    <dl><dt>Domain name</dt><dd>${esc(n.domain)}</dd>
      <dt>Simulated IP</dt><dd>${esc(n.sim_ip)}</dd>
      <dt>Local address</dt><dd>127.0.0.1:${n.http_port} (TCP ${n.tcp_port})</dd>
      <dt>Last heartbeat</dt><dd>${clock(n.last_heartbeat)}</dd>
      <dt>Data version</dt><dd>${n.data_version ?? "-"}${n.reachable ? "" : " (last known)"}</dd>
      <dt>Owned products</dt><dd>${n.owned_products ?? "-"}</dd></dl>
    <div class="row">
      <button class="btn small danger" data-action="stop" ${n.process_running ? "" : "disabled"}>Stop Node</button>
      <button class="btn small" data-action="start" ${n.process_running ? "disabled" : ""}>Start Node</button>
      ${n.reachable ? `<a href="/node/${n.node_id}/api/products" target="_blank" rel="noopener">View database (JSON)</a>` : ""}
    </div></div>`).join("");
  if (html !== lastCards) { lastCards = html; $("#nodes").innerHTML = html; }
}

function renderReplicas(replicas) {
  $("#replicas").innerHTML = replicas.map(p => {
    const truth = p.copies[p.owner_node] || Object.values(p.copies).sort((a, b) => b.version - a.version)[0];
    const newest = Math.max(...Object.values(p.copies).map(c => c.version));
    const cells = [1, 2, 3].map(id => {
      const c = p.copies[id];
      if (!c) return `<td class="muted">no data (offline or not yet synced)</td>`;
      return `<td class="${c.version < newest ? "stale" : ""}">${id === p.owner_node ? "Owner " : ""}v${c.version} - ${
        c.deleted ? "deleted" : kg(c.stock) + " · " + peso(c.price)}</td>`;
    }).join("");
    productNames[p.product_id] = p.name;
    return `<tr><td>${esc(p.name)}${truth?.deleted ? " (deleted)" : ""}</td>${cells}</tr>`;
  }).join("") || emptyRow(4, "No data: all nodes are offline.");

  const select = $("#testProduct"), chosen = select.value;
  const options = replicas.filter(p => !Object.values(p.copies).some(c => c.deleted)).map(p => {
    const c = p.copies[p.owner_node] || Object.values(p.copies)[0];
    return `<option value="${p.product_id}">${esc(p.name)} (Node ${p.owner_node}, ${kg(c.stock)})</option>`;
  }).join("");
  if (select.dataset.html !== options && document.activeElement !== select) {
    select.dataset.html = options; select.innerHTML = options;
    if (chosen) select.value = chosen;
  }
}

async function refresh() {
  const data = await api("/ui/status");
  renderNodes(data.nodes);
  renderReplicas(data.replicas);
  $("#peers").innerHTML = data.peers.map(p => `<tr><td>${nodeName(p.observer)}</td><td>${nodeName(p.node_id)}</td>
    <td>${badge(p.status)}</td><td>${p.missed}</td><td>${clock(p.last_heartbeat)}</td></tr>`).join("") || emptyRow(5, "No node is running.");
  $("#beats").innerHTML = data.heartbeats.map(b => `<tr><td>${clock(b.ts)}</td><td>${b.from} to ${b.to}</td>
    <td>${b.result === "MISSED" ? '<span class="badge bad">MISSED</span>' : esc(b.result)}</td><td>${b.rtt_ms ?? "-"}</td></tr>`).join("")
    || emptyRow(4, "Waiting for the first heartbeat.");
  const pool = data.dns.records.filter(r => r.name === data.dns.main_domain && r.active);
  $("#dnsNote").textContent = `Simulation only: no real or public DNS record is changed. ${data.dns.main_domain} resolves to ${
    pool.map(r => r.value).join(", ") || "nothing (no healthy node)"}. TTL ${data.dns.ttl}s.`;
  $("#dns").innerHTML = data.dns.records.map(r => `<tr><td>${esc(r.name)}</td><td>${r.type}</td><td>${esc(r.value)}</td>
    <td>${r.ttl}s</td><td>${r.active ? '<span class="badge ok">Active</span>' : '<span class="badge bad">Removed</span>'}</td></tr>`).join("");
  events = data.events; renderEvents();
  $("#syncs").innerHTML = data.sync_logs.map(s => `<tr><td>${clock(s.ts)}</td><td>${nodeName(s.node_id)}</td><td>${esc(s.direction)}</td>
    <td>${nodeName(s.peer_node)}</td><td>${esc(productNames[s.product_id] || s.product_id)}</td><td>v${s.version}</td>
    <td>${esc(s.result)}</td><td>${esc(s.detail)}</td></tr>`).join("") || emptyRow(8, "No synchronization yet.");
  $("#updated").textContent = "Last update " + new Date().toLocaleTimeString();
}

async function run(button, url, body) {
  button.disabled = true;
  try { toast((await api(url, "POST", body)).message); }
  catch (err) { toast(err.message, true); }
  lastCards = "";
  await refresh().catch(() => {});
}

$("#nodes").addEventListener("click", e => {
  const button = e.target.closest("button[data-action]");
  if (button) run(button, `/ui/nodes/${button.closest("[data-node]").dataset.node}/${button.dataset.action}`);
});
$("#syncAll").addEventListener("click", async e => { const b = e.currentTarget; await run(b, "/ui/synchronize"); b.disabled = false; });
$("#eventFilter").addEventListener("change", renderEvents);
$("#oversell").addEventListener("submit", async e => {
  e.preventDefault();
  const button = e.submitter; button.disabled = true;
  try {
    const out = await api("/ui/oversell-test", "POST", Object.fromEntries(new FormData(e.target)));
    $("#oversellResult").innerHTML = out.results.map(r => `<div class="alert ${r.success ? "success" : "danger"}">
      <strong>${esc(r.buyer)}</strong> via Node ${r.entry_node ?? "-"}: ${r.success ? "accepted, " + esc(r.reference) : esc(r.error)}</div>`).join("");
    await refresh();
  } catch (err) { toast(err.message, true); }
  button.disabled = false;
});
poll(refresh, 2000);
