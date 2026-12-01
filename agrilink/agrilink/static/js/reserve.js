"use strict";
const form = $("#reserveForm"), productId = Number($("#details").dataset.id);
let requestId = form.dataset.requestId, product = null, busy = false;

const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
const showTotal = () => ($("#total").textContent = peso((product?.price || 0) * (Number(form.quantity.value) || 0)));

async function refresh() {
  const data = await api("/ui/products");
  product = data.products.find(p => p.product_id === productId) || null;
  $("#price").textContent = product ? peso(product.price) : "-";
  $("#stock").textContent = product ? kg(product.stock) : "-";
  $("#version").textContent = product ? "v" + product.version : "-";
  $("#nodeStatus").innerHTML = product ? badge(product.node_status) : badge("UNKNOWN");
  const blocked = !product || !product.reservable;
  $("#confirm").disabled = busy || blocked;
  $("#confirm").textContent = busy ? "Processing…" : !blocked ? "Confirm Reservation"
    : !product ? "Product unavailable" : `Cannot reserve: ${product.availability}`;
  showTotal();
}

form.addEventListener("input", showTotal);
form.addEventListener("submit", async event => {
  event.preventDefault();
  busy = true; $("#confirm").disabled = true; $("#confirm").textContent = "Processing…";
  const data = Object.fromEntries(new FormData(form));
  try {
    const out = await api("/ui/reserve", "POST", { ...data, product_id: productId, request_id: requestId });
    const r = out.reservation;
    const route = out.entry_node === r.owner_node ? `processed directly by owner Node ${r.owner_node}`
      : `received by Node ${out.entry_node} and forwarded to owner Node ${r.owner_node}`;
    $("#result").innerHTML = `<div class="alert success"><strong>Reservation confirmed!</strong>
      <span class="reference">${esc(r.reference)}</span>
      ${kg(r.quantity)} of ${esc(r.product_name)}, total ${peso(r.total_price)}, pickup ${esc(r.pickup_date)}.<br>
      <small>Request ${esc(route)}.</small><br><a href="/reservations">View my reservations</a></div>`;
    form.reset(); requestId = newId();
  } catch (err) {
    $("#result").innerHTML = `<div class="alert danger">${esc(err.message)}</div>`;
    // Keep the same id if the outcome is unknown, so a retry cannot reserve twice.
    if (!err.data?.unknown) requestId = newId();
  }
  busy = false;
  await refresh().catch(e => toast(e.message, true));
  $("#result").scrollIntoView({ block: "nearest" });
});
poll(refresh, 3000);
