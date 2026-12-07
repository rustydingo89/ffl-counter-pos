// ffl-counter-pos: counter POS for a small FFL. TEST data and TEST cards only.
// Not legal or compliance advice: the dealer is responsible for 4473, NICS and state rules.
const $ = s => document.querySelector(s);
const money = c => (c < 0 ? "-" : "") + "$" + (Math.abs(c) / 100).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const esc = t => String(t ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const CAT = {long_gun: "Long gun", handgun: "Handgun", frame_receiver: "Frame/receiver", nfa: "NFA", ammo: "Ammo", accessory: "Accessory", service: "Service"};
const TLABEL = {cash: "Cash", card_present: "Card (reader)", card_keyed: "Card (keyed)"};
const SYS = {NICS: "FBI NICS", STATE: "State check", NFA_FORM4: "Approved ATF Form 4 (NICS-exempt)"};
const stateCheck = () => (cfg && cfg.state_check) || {};
let sale = null, cfg = null, products = [], catFilter = null;

async function api(path, opts = {}) {
  const r = await fetch(path, {method: opts.method || "GET", headers: {"Content-Type": "application/json", "X-Requested-With": "counter-pos"},
    credentials: "same-origin", body: opts.body ? JSON.stringify(opts.body) : undefined});
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && data.login && path !== "/api/login") { showLogin(); throw new Error("PIN required"); }
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
function toast(msg, err) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : "");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), 3200);
}
async function run(fn) { try { return await fn(); } catch (e) { toast(e.message, true); } }

window.addEventListener("unhandledrejection", e => { if (e.reason && e.reason.message === "PIN required") e.preventDefault(); });
// ---------- theme
function setTheme(dark) { document.documentElement.dataset.theme = dark ? "dark" : "light"; $("#darkToggle").checked = dark; localStorage.setItem("posDark", dark ? "1" : "0"); }
$("#darkToggle").addEventListener("change", e => setTheme(e.target.checked));
setTheme(localStorage.getItem("posDark") === "1");

// ---------- tabs
document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => showView(b.dataset.view)));
function showView(v) {
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.view === v));
  document.querySelectorAll(".view").forEach(s => s.classList.toggle("active", s.id === "view-" + v));
  if (v === "held") loadHeld();
  if (v === "eod") loadEod();
  if (v === "register") $("#q").focus();
}

// ---------- search / scan
async function search(q, autoAdd = true) {
  products = await api("/api/products?q=" + encodeURIComponent(q || ""));
  renderResults();
  // scanner: exact UPC hit with one result -> straight into the cart (once), then clear the box for the next scan
  if (autoAdd && /^\d{8,14}$/.test(q || "") && products.length === 1 && products[0].upc === q) {
    $("#q").value = "";
    await addToCart(products[0]);
  }
}
function renderResults() {
  const list = catFilter ? products.filter(p => p.category === catFilter) : products;
  $("#results").innerHTML = list.length ? list.map(p => {
    const tag = p.category === "nfa" ? "nfa" : (p.firearm ? "gun" : "");
    const stock = p.serialized ? `${p.available} avail · book on-hand ${p.book_on_hand ?? "—"}` : (p.category === "service" ? "service" : `${p.available} on hand`);
    return `<button class="card ${p.available < 1 ? "out" : ""}" data-sku="${esc(p.sku)}">
      <div><span class="tag ${tag}">${CAT[p.category]}</span> ${p.book_mismatch ? '<span class="tag warn">Book mismatch</span>' : ""}</div>
      <div class="nm">${esc(p.name)}</div><div class="meta">${esc(p.brand)} · UPC ${esc(p.upc)}</div>
      <div class="row"><span class="meta">${stock}</span><span class="price">${money(p.price_cents)}</span></div></button>`;
  }).join("") : `<div class="empty">No matches. Try a UPC, name, SKU or serial.</div>`;
}
$("#results").addEventListener("click", e => {
  const c = e.target.closest(".card"); if (!c) return;
  const p = products.find(x => x.sku === c.dataset.sku);
  if (p.serialized && p.serials.filter(s => s.status === "in_stock").length > 1) return pickSerial(p);
  run(() => addToCart(p));
});
$("#searchForm").addEventListener("submit", e => { e.preventDefault(); run(() => search($("#q").value.trim())); });
$("#catChips").addEventListener("click", e => {
  const b = e.target.closest(".chip"); if (!b) return;
  document.querySelectorAll(".chip").forEach(x => x.classList.toggle("active", x === b));
  catFilter = b.dataset.cat || null; renderResults();
});

function pickSerial(p) {
  const avail = p.serials.filter(s => s.status === "in_stock");
  openModal("Pick serial: " + p.name, avail.map(s => `<button class="btn" style="width:100%;margin:4px 0" data-serial="${esc(s.serial)}">SN ${esc(s.serial)} <span class="muted">· book ${esc(s.book_ref)}</span></button>`).join(""));
  $("#modalBody").onclick = e => { const b = e.target.closest("[data-serial]"); if (b) { closeModal(); run(() => addToCart(p, b.dataset.serial)); } };
}

// ---------- sale
async function ensureSale() {
  if (!sale || ["completed", "voided"].includes(sale.status)) sale = await api("/api/sales", {method: "POST"});
  return sale;
}
async function addToCart(p, serial) {
  await ensureSale();
  sale = await api(`/api/sales/${sale.id}/lines`, {method: "POST", body: {sku: p.sku, serial}});
  renderSale(); await search($("#q").value.trim(), false);
  if (p.category === "nfa") toast("NFA item: transfer only. Needs an approved Form 4 before release.");
}
function renderSale() {
  const s = sale;
  $("#saleNo").textContent = s ? s.number : "New sale";
  $("#saleStatus").textContent = s ? s.status : ""; $("#saleStatus").className = "status " + (s ? s.status : "");
  $("#taxLabel").textContent = "Tax " + (cfg ? `${(cfg.tax_rate_bp / 100).toFixed(2)}% (${cfg.tax_label})` : "");
  const lines = s ? s.lines : [];
  const locked = !s || s.paid_cents > 0 || !["open"].includes(s.status);
  $("#lines").innerHTML = lines.length ? lines.map(l => {
    const disc = l.line_disc + l.cart_disc;
    const gate = l.firearm ? `<button class="mini gate ${l.gate.cleared ? "ok" : ""}" data-act="gate" data-id="${l.id}">${l.gate.cleared ? "✓ Transfer cleared" : "⚑ 4473 / check"}</button>` : "";
    const qty = (!l.serial && !locked) ? `<button class="mini" data-act="dec" data-id="${l.id}">−</button><button class="mini" data-act="inc" data-id="${l.id}">+</button>` : "";
    const ctl = locked ? gate : `${qty}<button class="mini" data-act="disc" data-id="${l.id}">%</button><button class="mini" data-act="rm" data-id="${l.id}">Remove</button>${gate}`;
    return `<li><div class="ln"><span class="nm">${esc(l.name)}</span><span class="amt">${money(l.net)}</span></div>
      <div class="ln-sub"><span>${l.qty} × ${money(l.unit_cents)}</span>${l.serial ? `<span>SN ${esc(l.serial)}</span>` : ""}
      ${disc ? `<span>−${money(disc)} disc</span>` : ""}${!l.taxable ? "<span>non-taxable</span>" : ""}</div>
      <div class="ln-ctl">${ctl}</div></li>`;
  }).join("") : `<li class="empty">Scan or tap an item to start a sale.</li>`;
  const v = (id, c) => $(id).textContent = money(c || 0);
  v("#tSub", s?.gross_cents); v("#tDisc", -(s?.discount_cents || 0)); v("#tTax", s?.tax_cents); v("#tTotal", s?.total_cents);
  v("#tPaid", s?.paid_cents); v("#tDue", s?.due_cents);
  $("#rowDisc").classList.toggle("hidden", !s?.discount_cents);
  $("#rowPaid").classList.toggle("hidden", !s?.paid_cents);
  $("#rowDue").classList.toggle("hidden", !s?.paid_cents || !s?.due_cents);
  $("#tenderList").innerHTML = (s ? s.tenders : []).filter(t => t.status !== "declined").map(t => {
    const st = t.status === "authorized" ? (t.auth.state === "ok" ? "AUTH only" : "AUTH " + t.auth.state.toUpperCase()) : t.status.toUpperCase();
    const tail = t.status === "authorized" ? ` · charge by ${t.auth.deadline.slice(0, 10)}` : "";
    return `<li><span>${TLABEL[t.type] || t.type} · ${st}${tail}</span><span>${money(t.amount_cents)}</span></li>`;
  }).join("");
  const gb = $("#gateBanner");
  if (s && s.has_firearm && !["completed", "voided"].includes(s.status)) {
    const n = s.lines.filter(l => l.firearm && !l.gate.cleared).length;
    gb.className = "gate-banner" + (n ? "" : " ok");
    gb.textContent = n ? `Firearm sale: ${n} item(s) held until the 4473 and background check are done. Cards are authorized only (not charged) until the checklist clears and you complete the sale.` : "Firearm transfer checklist cleared.";
  } else gb.className = "gate-banner hidden";
  const active = s && ["open", "held"].includes(s.status) && lines.length;
  $("#cashBtn").disabled = $("#cardBtn").disabled = !active || !s.due_cents;
  $("#cartDiscBtn").disabled = locked || !lines.length;
  $("#voidBtn").disabled = !s || !["open", "held"].includes(s.status) || !lines.length;
  $("#completeBtn").disabled = !(s && s.can_complete);
  const hasAuth = s && s.tenders.some(t => t.status === "authorized");
  $("#completeBtn").textContent = s && s.status === "held" && !s.can_complete ? "Held: clear checklist" : (hasAuth ? "Release gun + charge card" : "Complete sale");
  if (s && ["completed", "voided"].includes(s.status)) $("#completeBtn").disabled = true;
}
$("#lines").addEventListener("click", e => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const id = +b.dataset.id, l = sale.lines.find(x => x.id === id);
  if (b.dataset.act === "rm") run(async () => { sale = await api(`/api/sales/${sale.id}/lines/${id}`, {method: "DELETE"}); renderSale(); search($("#q").value.trim(), false); });
  if (b.dataset.act === "inc" || b.dataset.act === "dec") run(async () => { sale = await api(`/api/sales/${sale.id}/lines/${id}`, {method: "PATCH", body: {qty: l.qty + (b.dataset.act === "inc" ? 1 : -1)}}); renderSale(); });
  if (b.dataset.act === "disc") discountModal(l);
  if (b.dataset.act === "gate") gateModal(sale, l);
});
$("#newSaleBtn").addEventListener("click", () => {
  if (sale && sale.status === "open" && sale.lines.length && !confirm("Park this open sale and start a new one? (It stays open until voided.)")) return;
  sale = null; renderSale(); $("#q").focus();
});
$("#voidBtn").addEventListener("click", () => {
  if (!confirm("Void this sale? Any TEST payments are voided and serials go back to stock.")) return;
  run(async () => { sale = await api(`/api/sales/${sale.id}/void`, {method: "POST"}); renderSale(); toast("Sale voided"); refreshHeldCount(); search($("#q").value.trim(), false); });
});
$("#cartDiscBtn").addEventListener("click", () => discountModal(null));
$("#completeBtn").addEventListener("click", () => run(async () => {
  sale = await api(`/api/sales/${sale.id}/complete`, {method: "POST"}); renderSale(); refreshHeldCount(); receiptModal(sale);
}));

// ---------- discounts
function discountModal(line) {
  openModal(line ? "Line discount: " + line.name : "Cart discount", `
    <div class="seg"><button class="btn on" data-t="pct">Percent %</button><button class="btn" data-t="amt">Dollars $</button></div>
    <div class="field"><label>Amount</label><input id="dVal" type="number" min="0" step="0.01" inputmode="decimal" placeholder="e.g. 10"></div>
    <div class="seg">${[5, 10, 15].map(p => `<button class="btn" data-quick="${p}">${p}%</button>`).join("")}<button class="btn" data-clear>Clear</button></div>
    <button class="btn primary" style="width:100%" id="dApply">Apply</button>`);
  let t = "pct";
  const body = $("#modalBody");
  body.onclick = e => {
    if (e.target.dataset.t) { t = e.target.dataset.t; body.querySelectorAll("[data-t]").forEach(b => b.classList.toggle("on", b === e.target)); }
    if (e.target.dataset.quick) { t = "pct"; apply(+e.target.dataset.quick); }
    if (e.target.hasAttribute("data-clear")) apply(0, true);
    if (e.target.id === "dApply") apply(parseFloat($("#dVal").value || "0"));
  };
  function apply(v, clear) {
    const value = Math.round(v * 100); // pct -> basis points, $ -> cents
    const url = line ? `/api/sales/${sale.id}/lines/${line.id}/discount` : `/api/sales/${sale.id}/discount`;
    run(async () => { sale = await api(url, {method: "POST", body: {type: clear ? "none" : t, value}}); closeModal(); renderSale(); });
  }
}

// ---------- firearm gate
function gateModal(s, l) {
  const g = l.gate, nfa = g.check_system === "NFA_FORM4";
  const done = ["completed", "voided"].includes(s.status);
  const chk = (k, label) => `<label class="check"><input type="checkbox" data-k="${k}" ${g[k] ? "checked" : ""} ${done ? "disabled" : ""}> ${label}</label>`;
  openModal("Transfer checklist", `
    <div><b>${esc(l.name)}</b><div class="muted">SN ${esc(l.serial)} · ${CAT[l.category]} · check via <b>${esc(g.check_system === "STATE" ? (stateCheck().name || SYS.STATE) : SYS[g.check_system])}</b></div></div>
    ${chk("form_4473_done", "ATF Form 4473 Section A completed and signed by buyer")}
    ${chk("id_verified", "Government photo ID checked against the 4473")}
    ${chk("age_ok", `Buyer is ${g.min_age}+ (confirmed from ID)`)}
    ${nfa ? chk("form4_approved", "Approved ATF Form 4 (tax stamp) on file for this serial and buyer") : `
      <div class="grid2">
        <div class="field"><label>Check date</label><input type="date" data-k="check_initiated_date" value="${esc(g.check_initiated_date || "")}" ${done ? "disabled" : ""}></div>
        <div class="field"><label>${esc(g.check_system === "NICS" ? "NICS transaction # (NTN)" : (stateCheck().number_label || "State confirmation #"))}</label><input data-k="transaction_number" value="${esc(g.transaction_number || "")}" ${done ? "disabled" : ""}></div>
      </div>
      <div class="field"><label>Result</label><select data-k="result" ${done ? "disabled" : ""}>
        ${["pending", "proceed", "delayed", "denied", "cancelled"].map(r => `<option value="${r}" ${g.result === r ? "selected" : ""}>${{pending: "Pending", proceed: g.check_system === "NICS" ? "Proceed" : "Approved", delayed: g.check_system === "NICS" ? "Delayed" : "Further review", denied: "Denied", cancelled: "Cancelled"}[r]}</option>`).join("")}
      </select></div>
      ${g.check_system === "STATE" && stateCheck().require_approval_number ? `<div class="field"><label>${esc(stateCheck().approval_label || "State approval #")}</label><input data-k="approval_number" value="${esc(g.approval_number || "")}" ${done ? "disabled" : ""}></div>` : ""}`}
    ${g.cleared ? `<div class="cleared">✓ Cleared to transfer</div>` : `<ul class="blockers">${g.blockers.map(b => `<li>${esc(b)}</li>`).join("")}</ul>`}
    <p class="muted" style="font-size:13px">Buyer identity stays on the 4473 and in your A&amp;D book. The POS stores only check numbers and yes/no boxes. After the sale completes the POS writes an A&amp;D disposition <b>draft</b> file for you to enter.</p>
    <p class="disclaimer">${esc(cfg.disclaimer)} Rules shown come from this shop's config (${esc(cfg.state)}).</p>
    ${done ? "" : `<button class="btn primary" style="width:100%" id="gSave">Save checklist</button>`}`);
  const body = $("#modalBody");
  body.onclick = e => {
    if (e.target.id !== "gSave") return;
    const f = {};
    body.querySelectorAll("[data-k]").forEach(i => f[i.dataset.k] = i.type === "checkbox" ? i.checked : i.value);
    run(async () => {
      sale = await api(`/api/sales/${s.id}/gate/${l.id}`, {method: "POST", body: f});
      renderSale(); refreshHeldCount();
      const nl = sale.lines.find(x => x.id === l.id);
      closeModal();
      toast(nl.gate.cleared ? "Transfer checklist cleared" : "Saved. Still held: " + nl.gate.blockers[0]);
      if ($("#view-held").classList.contains("active")) loadHeld();
    });
  };
}

// ---------- tenders
let cashStr = "";
$("#cashBtn").addEventListener("click", () => {
  cashStr = "";
  const due = sale.due_cents, quick = [due, Math.ceil(due / 2000) * 2000, Math.ceil(due / 5000) * 5000, Math.ceil(due / 10000) * 10000].filter((v, i, a) => a.indexOf(v) === i);
  openModal("Cash: " + money(due) + " due", `
    <div class="field"><label>Cash received</label><input id="cashIn" readonly value="$0.00"></div>
    <div class="seg">${quick.map(q => `<button class="btn" data-q="${q}">${money(q)}</button>`).join("")}</div>
    <div class="keypad">${["1", "2", "3", "⌫", "4", "5", "6", "C", "7", "8", "9", "00", "0"].map(k => `<button class="btn" data-k="${k}">${k}</button>`).join("")}<button class="btn primary" style="grid-column:span 3" id="cashGo">Take cash</button></div>
    <div class="muted" id="cashChange"></div>`);
  const body = $("#modalBody");
  const show = () => { const c = +cashStr || 0; $("#cashIn").value = money(c); $("#cashChange").textContent = c > due ? "Change: " + money(c - due) : (c && c < due ? "Partial: " + money(due - c) + " will remain" : ""); };
  body.onclick = e => {
    const k = e.target.dataset.k, q = e.target.dataset.q;
    if (q) { cashStr = q; show(); }
    if (k) { if (k === "⌫") cashStr = cashStr.slice(0, -1); else if (k === "C") cashStr = ""; else cashStr = (cashStr + k).replace(/^0+/, "").slice(0, 8); show(); }
    if (e.target.id === "cashGo") run(async () => {
      const t = +cashStr; if (!t) throw new Error("Enter the cash amount");
      sale = await api(`/api/sales/${sale.id}/tenders`, {method: "POST", body: {type: "cash", tendered_cents: t}});
      closeModal(); renderSale(); refreshHeldCount(); afterTender();
    });
  };
});
$("#cardBtn").addEventListener("click", () => cardModal());
function cardModal(reauth) {
  const due = reauth ? reauth.amount_cents : sale.due_cents;
  const authOnly = sale.has_firearm && !sale.gates_clear;
  openModal(reauth ? "Re-authorize card" : "Card payment (TEST)", `
    <div class="${authOnly ? "gate-banner" : "gate-banner ok"}">${authOnly ? `Gun sale not cleared yet: this will <b>AUTHORIZE only</b>. The card is charged when you release the gun. An authorization lasts ${cfg.auth_life_days} days.` : "This will authorize and charge the card now."}</div>
    <div class="field"><label>Amount${reauth ? "" : " (lower it to split with cash or another card)"}</label>
      <input id="cardAmt" type="number" step="0.01" min="0.01" inputmode="decimal" value="${(due / 100).toFixed(2)}" ${reauth ? "readonly" : ""}></div>
    <div id="cardPrimary">
      <div class="check" style="justify-content:space-between"><span>📲 <b>Card reader</b> <span class="muted">TEST reader (simulated)</span><br><span class="muted">Customer taps, inserts or swipes</span></span></div>
      <div class="seg"><button class="btn primary" data-r="approve" data-e="card_present">Simulate reader APPROVED</button>
        <button class="btn danger" data-r="decline" data-e="card_present">DECLINED</button></div>
      <div class="seg"><button class="btn" data-r="reader_error" data-e="card_present">Simulate reader not responding</button></div>
    </div>
    <details id="keyedBox"><summary class="muted" style="padding:10px 0;font-weight:600">Reader not working? Enter card manually (fallback)</summary>
      <p class="muted">TEST: no card number is typed or stored. A live adapter should use the processor's hosted card form so card data never touches this app.</p>
      <div class="seg"><button class="btn primary" data-r="approve" data-e="card_keyed">Simulate keyed APPROVED</button>
        <button class="btn danger" data-r="decline" data-e="card_keyed">DECLINED</button></div></details>`);
  $("#modalBody").onclick = e => {
    const r = e.target.dataset.r; if (!r) return;
    const entry = e.target.dataset.e;
    const amt = Math.round(parseFloat($("#cardAmt").value || "0") * 100);
    run(async () => {
      try {
        if (reauth) sale = await api(`/api/sales/${sale.id}/tenders/${reauth.id}/reauth`, {method: "POST", body: {entry, test_result: r}});
        else sale = await api(`/api/sales/${sale.id}/tenders`, {method: "POST", body: {type: entry, amount_cents: amt, test_result: r}});
      } catch (err) {
        if (r === "reader_error") { $("#keyedBox").open = true; }
        throw err;
      } finally { sale = await api(`/api/sales/${sale.id}`); renderSale(); }
      closeModal(); refreshHeldCount(); afterTender();
      if (reauth && $("#view-held").classList.contains("active")) loadHeld();
    });
  };
}
function afterTender() {
  const ch = sale.tenders.filter(t => t.status === "approved").slice(-1)[0];
  if (sale.due_cents > 0) return toast(`Payment taken. ${money(sale.due_cents)} still due.`);
  if (sale.status === "held" && !sale.can_complete) return toast("Paid. Card is AUTHORIZED only. Sale is HELD until the firearm checklist clears.");
  if (ch && ch.change_cents) toast("Change due: " + money(ch.change_cents));
  if (sale.can_complete) $("#completeBtn").focus();
}

// ---------- receipts
function receiptModal(s) {
  openModal("Sale complete: " + s.number, `
    <div class="cleared">Total ${money(s.total_cents)}${s.change_cents ? " · change " + money(s.change_cents) : ""}</div>
    <p class="muted">Receipt options (TEST: email/text are written to the outbox folder, nothing is sent).</p>
    <div class="seg"><button class="btn" data-ch="print">Print</button><button class="btn" data-ch="email">Email</button><button class="btn" data-ch="text">Text</button><button class="btn" data-ch="none">No receipt</button></div>
    ${s.has_firearm ? `<p class="muted">A&amp;D disposition draft(s) written to the outbox for you to enter. Nothing was sent anywhere.</p>` : ""}`);
  $("#modalBody").onclick = e => {
    const ch = e.target.dataset.ch; if (!ch) return;
    if (ch === "none") { closeModal(); sale = null; renderSale(); return; }
    if (ch === "print") window.open("/receipt/" + s.id, "_blank");
    run(async () => { const r = await api(`/api/sales/${s.id}/receipt`, {method: "POST", body: {channel: ch}}); toast(r.note); });
  };
}

// ---------- held
async function refreshHeldCount() {
  const [held, auths] = await Promise.all([api("/api/sales?status=held"), api("/api/auths")]);
  const el = $("#heldCount");
  el.textContent = auths.length || held.length; el.classList.toggle("hidden", !(held.length || auths.length));
  el.classList.toggle("red", auths.length > 0);
  return held;
}
const AUTHCLS = {ok: "auth", expiring: "exp", critical: "crit", expired: "crit"};
async function loadHeld() {
  const held = await refreshHeldCount();
  const auths = await api("/api/auths");
  $("#authPanel").innerHTML = auths.length ? `<div class="authpanel"><h2 style="margin:0 0 4px;color:var(--orange-d)">⚠ Auth expiring (${auths.length})</h2>
    <p class="muted" style="margin:0 0 6px">Card authorizations die after ${cfg.auth_life_days} days. Re-authorize (customer's card again) or void before the deadline.</p>
    ${auths.map(a => `<div class="authrow"><div><b>${a.sale_number}</b> · ${money(a.amount_cents)} <span class="tag ${AUTHCLS[a.state]}">${a.state}</span>
      <div class="muted" style="font-size:13px">${a.state === "expired" ? "Expired" : `${a.days_left.toFixed(1)} days left · charge by ${a.deadline.slice(0, 10)}`} · authorized ${a.auth_at.slice(0, 10)}</div>
      <div style="font-size:13px">${esc(a.action)}</div></div>
      <div class="ln-ctl"><button class="btn primary" data-reauth="${a.sale_id}:${a.tender_id}">Re-authorize</button><button class="btn danger" data-voidauth="${a.sale_id}:${a.tender_id}">Void auth</button></div></div>`).join("")}</div>`
    : `<div class="authpanel ok"><b>Auth expiring:</b> <span class="muted">none. All card authorizations are fresh.</span></div>`;
  $("#heldList").innerHTML = held.length ? held.map(s => `<div class="heldrow" data-id="${s.id}"><b>${s.number}</b> · paid ${money(s.paid_cents)}
    ${s.tenders.filter(t => ["authorized", "expired"].includes(t.status)).map(t => `<div class="muted">${TLABEL[t.type]} <span class="tag ${AUTHCLS[t.auth.state]}">${t.status === "expired" ? "auth expired" : "authorized, " + t.auth.days_left.toFixed(0) + "d left"}</span> ${money(t.amount_cents)}</div>`).join("")}
    ${s.lines.filter(l => l.firearm).map(l => `<div class="muted">${esc(l.name)} SN ${esc(l.serial)}: ${l.gate.cleared ? "cleared" : esc(l.gate.blockers.join("; "))}</div>`).join("")}</div>`).join("")
    : `<div class="empty">No held sales.</div>`;
}
$("#authPanel").addEventListener("click", async e => {
  const re = e.target.dataset.reauth, vo = e.target.dataset.voidauth;
  if (re) { const [sid, tid] = re.split(":"); sale = await api("/api/sales/" + sid); renderSale(); cardModal(sale.tenders.find(t => t.id == tid)); }
  if (vo) {
    if (!confirm("Void this card authorization? The sale stays held and you'll need another payment before release.")) return;
    const [sid, tid] = vo.split(":");
    run(async () => { const r = await api(`/api/sales/${sid}/tenders/${tid}/void`, {method: "POST"}); toast(r.note); if (sale && sale.id == sid) { sale = r; renderSale(); } loadHeld(); });
  }
});
$("#heldList").addEventListener("click", e => {
  const r = e.target.closest(".heldrow"); if (!r) return;
  run(async () => { sale = await api("/api/sales/" + r.dataset.id); renderSale(); showView("register"); });
});

// ---------- EOD
async function loadEod() {
  const counted = $("#eodCounted").value, fl = $("#eodFloat").value || 0;
  const r = await api(`/api/eod?float=${Math.round(fl * 100)}` + (counted !== "" ? `&counted=${Math.round(counted * 100)}` : ""));
  $("#eodDate").textContent = r.business_date + (r.closed ? " · CLOSED" : "");
  $("#eodClose").disabled = r.closed;
  const k = (label, v) => `<div class="kpi"><span>${label}</span><b>${v}</b></div>`;
  const cats = Object.entries(r.by_category).map(([c, v]) => `<tr><td>${CAT[c] || c}</td><td class="r">${v.units}</td><td class="r">${money(v.net_cents)}</td></tr>`).join("") || `<tr><td colspan=3 class="muted">No completed sales yet</td></tr>`;
  $("#eodBody").innerHTML = `
    <div class="kpis">${k("Completed sales", r.sales_completed)}${k("Net sales", money(r.net_sales_cents))}${k("Sales tax", money(r.tax_cents))}
    ${k("Total collected (completed)", money(r.total_cents))}${k("Cash", money(r.tenders.cash || 0))}${k("Card reader (TEST)", money(r.tenders.card_present || 0))}${k("Card keyed (TEST)", money(r.tenders.card_keyed || 0))}
    ${k("Held: cash taken", money(r.held_cash_cents))}${k("Held: card auth only (not charged)", money(r.held_auth_cents))}${k("Voided", r.sales_voided)}${k("Firearms released", r.firearms_released)}
    ${k("Expected cash in drawer", money(r.expected_cash_cents))}${r.over_short_cents === null ? "" : k("Over / short", money(r.over_short_cents))}</div>
    <div class="grid2"><div><h3>By category</h3><table class="t"><tr><th>Category</th><th class="r">Units</th><th class="r">Net</th></tr>${cats}</table>
      <h3>Tax</h3><table class="t"><tr><td>Taxable sales</td><td class="r">${money(r.taxable_cents)}</td></tr><tr><td>Non-taxable</td><td class="r">${money(r.nontaxable_cents)}</td></tr>
      <tr><td>Tax (${esc(r.tax_label)})</td><td class="r">${money(r.tax_cents)}</td></tr><tr><td>Discounts given</td><td class="r">${money(r.discount_cents)}</td></tr></table></div>
    <div>${r.auth_attention.length ? `<h3 style="color:var(--bad)">⚠ Auth expiring (${r.auth_attention.length})</h3>${r.auth_attention.map(a => `<div class="heldrow"><b>${a.sale_number}</b> · ${money(a.amount_cents)} · ${a.state}<div class="muted">${esc(a.action)}</div></div>`).join("")}` : ""}
      <h3>Held firearm sales</h3>${r.held_sales.length ? r.held_sales.map(h => `<div class="heldrow"><b>${h.number}</b> · ${money(h.paid_cents)}<div class="muted">${esc(h.blockers.join("; "))}</div></div>`).join("") : `<p class="muted">None</p>`}
      <h3>A&amp;D drafts to enter (${r.book_drafts.length})</h3>${r.book_drafts.map(d => `<div class="muted" style="font-size:13px">${d.number}: ${esc(d.path.split("/").pop())}</div>`).join("") || `<p class="muted">None</p>`}
      <h3>Accounting preview (not posted)</h3><pre class="json">${esc(JSON.stringify(r.accounting_preview, null, 2))}</pre></div></div>`;
}
$("#eodRefresh").addEventListener("click", () => run(loadEod));
$("#eodClose").addEventListener("click", () => {
  if (!confirm("Close the day and lock today's Z report?")) return;
  const counted = $("#eodCounted").value;
  run(async () => { await api("/api/eod/close", {method: "POST", body: {counted_cash_cents: counted === "" ? null : Math.round(counted * 100), opening_float_cents: Math.round(($("#eodFloat").value || 0) * 100)}}); toast("Z report closed"); loadEod(); });
});

// ---------- modal
function openModal(title, html) { $("#modalTitle").textContent = title; $("#modalBody").innerHTML = html; $("#modalBody").onclick = null; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modalClose").addEventListener("click", closeModal);
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

// ---------- login / lock
let pin = "", idleTimer = null, idleMs = 900000;
function dots() { $("#pinDots").value = "•".repeat(pin.length); }
function showLogin(msg) { pin = ""; dots(); $("#loginErr").textContent = msg || ""; $("#login").classList.remove("hidden"); $("#modal").classList.add("hidden"); }
function bumpIdle() { clearTimeout(idleTimer); idleTimer = setTimeout(() => lock(), idleMs); }
["pointerdown", "keydown"].forEach(ev => document.addEventListener(ev, bumpIdle, true));
async function lock() { try { await api("/api/logout", {method: "POST"}); } catch (e) {} showLogin("Locked"); }
$("#lockBtn").addEventListener("click", lock);
$("#pinPad").addEventListener("click", e => {
  const k = e.target.dataset.k; if (!k) return;
  if (k === "C") pin = ""; else if (k === "⌫") pin = pin.slice(0, -1); else if (pin.length < 12) pin += k;
  dots();
});
async function tryPin() {
  try { await api("/api/login", {method: "POST", body: {pin}}); $("#login").classList.add("hidden"); await boot(); }
  catch (e) { pin = ""; dots(); $("#loginErr").textContent = e.message; }
}
$("#pinGo").addEventListener("click", tryPin);
document.addEventListener("keydown", e => {
  if ($("#login").classList.contains("hidden")) return;
  if (/^\d$/.test(e.key) && pin.length < 12) { pin += e.key; dots(); } else if (e.key === "Backspace") { pin = pin.slice(0, -1); dots(); } else if (e.key === "Enter") tryPin();
});

// ---------- boot
async function start() {
  cfg = await api("/api/config");
  const ses = await api("/api/session");
  idleMs = ses.idle_seconds * 1000;
  if (!ses.authenticated) return showLogin();
  await boot();
}
async function boot() {
  bumpIdle();
  cfg = await api("/api/config");
  $("#testBadge").classList.toggle("hidden", !cfg.card_test_mode);
  await search("");
  renderSale(); refreshHeldCount();
  // ?demo=1 preloads a sample firearm sale (for screenshots / walkthroughs)
  if (new URLSearchParams(location.search).get("demo")) {
    const p = sku => products.find(x => x.sku === sku);
    await addToCart(p("HG-9C-15")); await addToCart(p("AMMO-9-115-50")); await addToCart(p("AMMO-9-115-50"));
    await addToCart(p("ACC-EARPRO")); await addToCart(p("SVC-BGFEE"));
  }
}
start();
