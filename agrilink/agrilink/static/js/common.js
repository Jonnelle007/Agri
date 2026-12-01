"use strict";
const $ = (sel, root = document) => root.querySelector(sel);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const peso = v => "PHP " + Number(v).toLocaleString("en-PH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const kg = v => Number(v).toLocaleString("en-PH", { maximumFractionDigits: 2 }) + " kg";
const clock = ts => ts ? ts.slice(11, 19) : "never";

const TONE = { UP: "ok", Available: "ok", Confirmed: "ok", RECOVERING: "warn", "Low Stock": "warn",
  UNKNOWN: "", DOWN: "bad", "Node Offline": "bad", "Out of Stock": "bad" };
const badge = v => `<span class="badge ${TONE[v] ?? ""}">${esc(v)}</span>`;
const emptyRow = (cols, text) => `<tr><td class="empty" colspan="${cols}">${esc(text)}</td></tr>`;

async function api(url, method = "GET", body) {
  const options = { method, headers: { "X-CSRF-Token": $('meta[name="csrf-token"]').content } };
  if (body !== undefined) { options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(body); }
  let response;
  try { response = await fetch(url, options); }
  catch { throw new Error("Cannot reach the AgriLink server. Is it still running?"); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) { const err = new Error(data.error || `Request failed (${response.status})`); err.data = data; throw err; }
  return data;
}

let toastTimer;
function toast(message, isError = false) {
  const box = $("#toast");
  box.textContent = message;
  box.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.className = "toast"), 6000);
}

// Repeat a refresh without overlapping requests.
function poll(task, ms) {
  const run = async () => {
    try { await task(); } catch (err) { toast(err.message, true); }
    setTimeout(run, ms);
  };
  run();
}

$("#navToggle").addEventListener("click", e => {
  e.currentTarget.setAttribute("aria-expanded", $("#navMenu").classList.toggle("open"));
});
function markHomeNav() {
  if (location.pathname !== "/") return;
  const search = location.hash === "#produce";
  $('[data-nav="home"]').classList.toggle("active", !search);
  $('[data-nav="search"]').classList.toggle("active", search);
}
addEventListener("hashchange", () => { markHomeNav(); $("#navMenu").classList.remove("open"); });
markHomeNav();
