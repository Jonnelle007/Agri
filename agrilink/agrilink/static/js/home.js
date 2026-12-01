"use strict";
let catalogue = { products: [], served_by: undefined };

function render() {
  const q = $("#q").value.trim().toLowerCase(), cat = $("#category").value, coop = $("#coopFilter").value;
  const list = catalogue.products.filter(p =>
    p.name.toLowerCase().includes(q) && (!cat || p.category === cat) && (!coop || String(p.owner_node) === coop));
  $("#summary").textContent = catalogue.served_by === null
    ? "No cooperative node is online. Start a node on the Node Status page."
    : `${list.length} of ${catalogue.products.length} listings, served by Node ${catalogue.served_by} (chosen from the simulated DNS pool).`;
  $("#products").innerHTML = list.map(p => `
    <article class="card product">
      <h3>${esc(p.name)}</h3>
      <div class="muted">${esc(p.coop)} · ${esc(p.category)}</div>
      <div class="price">${peso(p.price)} / kg</div>
      <div class="row"><span>Stock: <strong>${kg(p.stock)}</strong></span>${badge(p.availability)}</div>
      <div class="row"><span class="muted">Node status</span>${badge(p.node_status)}</div>
      ${p.reservable ? `<a class="btn block" href="/reserve/${p.product_id}">Reserve</a>`
                     : `<button class="btn block" disabled>Reserve</button>`}
    </article>`).join("") || `<p class="empty">No products match your search.</p>`;
}

["#q", "#category", "#coopFilter"].forEach(s => $(s).addEventListener("input", render));
$("#clear").addEventListener("click", () => { $("#q").value = $("#category").value = $("#coopFilter").value = ""; render(); });

let last = "";
poll(async () => {
  const data = await api("/ui/products");
  // The serving node rotates; only redraw when what is shown changes.
  const key = JSON.stringify(data);
  if (key !== last) { last = key; catalogue = data; render(); }
}, 3000);
