"use strict";
let all = [];

function render() {
  const q = $("#q").value.trim().toLowerCase(), coop = $("#coopFilter").value, date = $("#pickup").value;
  const list = all.filter(r =>
    [r.reference, r.buyer_name, r.contact, r.product_name].join(" ").toLowerCase().includes(q) &&
    (!coop || String(r.owner_node) === coop) && (!date || r.pickup_date === date));
  $("#summary").textContent = `${list.length} of ${all.length} reservations`;
  $("#rows").innerHTML = list.map(r => `<tr><td><strong>${esc(r.reference)}</strong></td><td>${esc(r.buyer_name)}</td>
    <td>${esc(r.contact)}</td><td>${esc(r.product_name)}</td><td>${esc(r.coop)}</td><td>${kg(r.quantity)}</td>
    <td>${peso(r.total_price)}</td><td>${esc(r.pickup_date)}</td><td>${badge(r.status)}</td></tr>`).join("")
    || emptyRow(9, all.length ? "No reservations match your filters." : "No reservations yet.");
}

["#q", "#coopFilter", "#pickup"].forEach(s => $(s).addEventListener("input", render));
$("#clear").addEventListener("click", () => { $("#q").value = $("#coopFilter").value = $("#pickup").value = ""; render(); });
poll(async () => {
  const data = await api("/ui/reservations");
  all = data.reservations;
  $("#offline").innerHTML = data.offline.length ? `<div class="alert warning">${esc(data.offline.join(", "))}
    offline: reservations stored on that node are hidden until it recovers.</div>` : "";
  render();
}, 4000);
