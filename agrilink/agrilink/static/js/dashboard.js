"use strict";
const editor = $("#editor"), editorForm = $("#editorForm");
let products = [], editing = null, online = false;

async function load() {
  const data = await api("/ui/coop/data");
  online = data.online && data.node.self_state === "UP";
  products = data.products;
  $("#offline").innerHTML = online ? "" : `<div class="alert warning">Your node is ${data.online ? "recovering" : "offline"}.
    Changes are disabled. <a href="/status">Open Node Status</a>.</div>`;
  $("#add").disabled = !online;
  $("#nodes").innerHTML = data.nodes.map(n => `<div class="card node-card ${TONE[n.status]}">
    <h3><span class="dot ${TONE[n.status]}"></span>${esc(n.name)}: ${esc(n.coop)}</h3>
    ${badge(n.status)} <span class="muted">data version ${n.data_version ?? "-"}</span></div>`).join("");
  $("#products").innerHTML = products.map(p => `<tr><td>${p.product_id}</td><td>${esc(p.name)}</td>
    <td>${esc(p.category)}</td><td>${peso(p.price)}</td><td>${kg(p.stock)}</td><td><span class="badge">v${p.version}</span></td>
    <td>${clock(p.updated_at)}</td><td>
      <button class="btn small outline" data-edit="${p.product_id}" ${online ? "" : "disabled"}>Edit</button>
      <button class="btn small danger" data-delete="${p.product_id}" ${online ? "" : "disabled"}>Delete</button></td></tr>`).join("")
    || emptyRow(8, data.online ? "No products yet." : "Unavailable while your node is offline.");
  $("#reservations").innerHTML = data.reservations.map(r => `<tr><td>${esc(r.reference)}</td><td>${esc(r.buyer_name)}</td>
    <td>${esc(r.contact)}</td><td>${esc(r.product_name)}</td><td>${kg(r.quantity)}</td><td>${peso(r.total_price)}</td>
    <td>${esc(r.pickup_date)}</td><td>Node ${r.entry_node}</td><td>${badge(r.status)}</td></tr>`).join("")
    || emptyRow(9, data.online ? "No reservations yet." : "Unavailable while your node is offline.");
}

function openEditor(product) {
  editing = product;
  editorForm.reset();
  $("#editorError").innerHTML = "";
  $("#editorTitle").textContent = product ? `Edit ${product.name} (v${product.version})` : "Add product";
  if (product) for (const key of ["name", "category", "price", "stock"]) editorForm.elements[key].value = product[key];
  editor.showModal();
}

$("#add").addEventListener("click", () => openEditor(null));
$("#cancel").addEventListener("click", () => editor.close());

$("#products").addEventListener("click", async event => {
  const { edit, delete: remove } = event.target.dataset;
  const product = products.find(p => p.product_id === Number(edit || remove));
  if (!product) return;
  if (edit) return openEditor({ ...product });
  // Two-click confirmation (no blocking browser dialog).
  const button = event.target;
  if (!button.dataset.armed) {
    button.dataset.armed = "1"; button.textContent = "Click again to delete"; deleteArmed = Date.now();
    return;
  }
  try {
    await api(`/ui/coop/products/${product.product_id}`, "DELETE", { version: product.version });
    toast(`${product.name} deleted and replicated.`);
  } catch (err) { toast(err.message, true); }
  deleteArmed = 0; await load();
});

editorForm.addEventListener("submit", async event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(editorForm));
  $("#save").disabled = true;
  try {
    const out = editing
      ? await api(`/ui/coop/products/${editing.product_id}`, "PUT", { ...data, version: editing.version })
      : await api("/ui/coop/products", "POST", data);
    editor.close();
    toast(`${data.name} saved as version ${out.version}. Replicating to other nodes.`);
    await load();
  } catch (err) {
    $("#editorError").innerHTML = `<div class="alert danger">${esc(err.message)}</div>`;
  }
  $("#save").disabled = false;
});

let deleteArmed = 0;
// Pause redrawing briefly while a delete button is waiting for its second click.
poll(async () => { if (Date.now() - deleteArmed > 5000) await load(); }, 3000);
