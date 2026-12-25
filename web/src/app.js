// Redow web: page wiring. Shows status, scans, lists, previews, downloads, restores and deep-carves.
import * as L from "./logic.js";
import { createController, STATE, MAX_DOWNLOAD_BYTES } from "./phone.js";

// State is declared before the controller is created, because its first callback can run during creation.
let items = []; // every file the scan found, all years
let shown = []; // after year and date basis
const selected = new Set(); // remote paths the member ticked
let previewUrl = null;
let busy = false;
let deepCancel = false;
const ZIP_LIMIT = 600 * 1024 * 1024; // one batch in memory at a time

const $ = (id) => document.getElementById(id);

const PILL = {
  [STATE.UNSUPPORTED]: "Browser support nahi karta",
  [STATE.DISCONNECTED]: "Phone judaa nahi hai",
  [STATE.NEEDS_ALLOW]: "Phone par Allow dabao",
  [STATE.CONNECTING]: "Judd raha hai...",
  [STATE.CONNECTED]: "Connected",
  [STATE.BUSY]: "USB kisi aur ke paas hai",
  [STATE.ERROR]: "Connect nahi hua",
};

const UNSUPPORTED_TEXT = {
  browser: "Ye browser USB support nahi karta. Computer par Chrome ya Edge mein kholo.",
  frame: "Ye page USB use karne ki ijazat nahi rakhta. Page ko apne browser tab mein alag se kholo, wahan connect hoga.",
};

function log(msg) {
  const p = document.createElement("p");
  p.textContent = msg;
  $("log").appendChild(p);
  while ($("log").children.length > 60) $("log").firstChild.remove();
}

function setBusy(b) {
  busy = b;
  refreshButtons();
}

function refreshButtons(state = ctl.snap.state) {
  const connected = state === STATE.CONNECTED;
  $("btn-scan").disabled = busy || !connected;
  $("btn-zip").disabled = busy || !connected;
  $("btn-each").disabled = busy || !connected;
  $("btn-restore").disabled = busy || !connected;
  $("btn-connect").disabled = busy || state === STATE.UNSUPPORTED || state === STATE.CONNECTING;
  $("btn-connect").classList.toggle("hidden", state === STATE.CONNECTED);
  $("btn-deep").disabled = busy;
}

function renderStatus(snap) {
  const pill = $("pill");
  pill.dataset.state = snap.state;
  pill.textContent = snap.state === STATE.CONNECTED ? `Connected: ${snap.model || "Android phone"}` : PILL[snap.state] || snap.state;

  let text = "";
  if (snap.state === STATE.UNSUPPORTED) text = UNSUPPORTED_TEXT[snap.note] || UNSUPPORTED_TEXT.browser;
  else if (snap.state === STATE.DISCONNECTED) text = "Phone ko USB se lagao, upar ke steps dekho, phir 'Phone connect karo' dabao.";
  else if (snap.state === STATE.NEEDS_ALLOW) text = snap.note || "Phone par 'Allow USB debugging' dikhega. Phone unlock rakho aur Allow dabao.";
  else if (snap.state === STATE.CONNECTING) text = "Phone se baat ho rahi hai...";
  else if (snap.state === STATE.CONNECTED) text = "Phone juda hai. Ab scan kar sakte ho.";
  else if (snap.state === STATE.BUSY) text = "USB kisi aur program ke paas hai.";
  else if (snap.state === STATE.ERROR) text = "Connection nahi bana.";
  if (snap.note && snap.state === STATE.DISCONNECTED) text = snap.note;
  $("status-text").textContent = text;

  const err = $("status-error");
  err.textContent = snap.error || "";
  err.classList.toggle("hidden", !snap.error);
  refreshButtons(snap.state);
}

// ---------- scan and list ----------

function currentYear() {
  return $("year").value;
}

function populateYears() {
  const basis = $("basis").value;
  const prev = currentYear();
  const years = L.yearsAvailable(items, basis);
  const sel = $("year");
  sel.innerHTML = "";
  for (const y of years) {
    const opt = document.createElement("option");
    opt.value = String(y);
    opt.textContent = String(y);
    sel.appendChild(opt);
  }
  const keep = years.map(String).includes(prev) ? prev : String(L.DEFAULT_YEAR);
  sel.value = keep;
}

function applyFilter() {
  shown = L.filterByYear(items, currentYear(), $("basis").value);
  const keep = new Set(shown.map((it) => it.remote));
  for (const p of [...selected]) if (!keep.has(p)) selected.delete(p);
}

function renderRows() {
  const body = $("rows");
  body.textContent = "";
  for (const it of shown) {
    const tr = document.createElement("tr");

    const tdCheck = document.createElement("td");
    tdCheck.className = "check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.dataset.remote = it.remote;
    cb.checked = selected.has(it.remote);
    cb.setAttribute("aria-label", `${it.name} chuno`);
    tdCheck.appendChild(cb);

    const tdName = document.createElement("td");
    const nm = document.createElement("div");
    nm.className = "name";
    nm.textContent = it.name;
    const pl = document.createElement("div");
    pl.className = "place";
    pl.textContent = it.place + (it.trashed ? ` · trash mein ${L.formatDate(it.trashed)}` : "");
    tdName.append(nm, pl);

    const tdSize = document.createElement("td");
    tdSize.className = "num";
    tdSize.textContent = L.humanSize(it.size);

    const tdDate = document.createElement("td");
    tdDate.textContent = L.formatDate(it.date || it.modified);

    const tdKind = document.createElement("td");
    tdKind.textContent = it.kind;

    const tdView = document.createElement("td");
    if (it.kind === "Photo" && L.previewable(it.name)) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "ghost";
      b.dataset.view = it.remote;
      b.textContent = "Dekho";
      b.setAttribute("aria-label", `${it.name} dekho`);
      tdView.appendChild(b);
    }

    tr.append(tdCheck, tdName, tdSize, tdDate, tdKind, tdView);
    body.appendChild(tr);
  }
  $("empty").classList.toggle("hidden", shown.length > 0);
  $("results").classList.toggle("hidden", items.length === 0);
  $("actions").classList.toggle("hidden", shown.length === 0);
  $("count-line").textContent = `${shown.length} file ${currentYear()} ke liye`;
  updateSelectionLine();
}

function updateSelectionLine() {
  const chosen = selectedItems();
  const total = chosen.reduce((n, it) => n + it.size, 0);
  $("sel-line").textContent = chosen.length ? `${chosen.length} chuni hui, ${L.humanSize(total)}` : "Koi file nahi chuni";
}

function selectedItems() {
  return items.filter((it) => selected.has(it.remote));
}

async function doScan() {
  if (ctl.snap.state !== STATE.CONNECTED) return;
  setBusy(true);
  $("scan-note").textContent = "Scan chal raha hai...";
  try {
    const io = ctl.io();
    items = await io.scan({
      progress: (label) => {
        $("scan-note").textContent = `Dekh rahe hain: ${label}`;
      },
    });
    selected.clear();
    populateYears();
    applyFilter();
    renderRows();
    $("scan-note").textContent = `${items.length} file mili, saal kuch bhi. Upar se saal chuno.`;
    log(`Scan khatam: ${items.length} file mili.`);
  } catch (e) {
    $("scan-note").textContent = "";
    log(`Scan nahi ho paaya: ${e.message || e}`);
  } finally {
    setBusy(false);
  }
}

// ---------- download, zip, restore, preview ----------

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = L.safeFilename(name);
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

async function pullSelected(io, chosen, onStep) {
  const out = [];
  for (let i = 0; i < chosen.length; i++) {
    const it = chosen[i];
    onStep(`${i + 1} / ${chosen.length}: ${it.name}`);
    out.push({ item: it, bytes: await io.pull(it.remote, it.size, MAX_DOWNLOAD_BYTES) });
  }
  return out;
}

async function doZip() {
  const chosen = selectedItems();
  if (!chosen.length) return log("Pehle files chuno.");
  const total = chosen.reduce((n, it) => n + it.size, 0);
  if (total > ZIP_LIMIT) return log("Zip ke liye ek baar mein 600 MB tak chuno, ya ek-ek karke download karo.");
  setBusy(true);
  try {
    const io = ctl.io();
    const got = await pullSelected(io, chosen, (s) => log(`Le rahe hain ${s}`));
    const taken = new Set();
    const entries = got.map((g) => ({ name: L.uniqueName(L.safeFilename(g.item.name), taken), bytes: g.bytes }));
    saveBlob(L.buildZip(entries), "redow-files.zip");
    log(`Zip ban gaya: ${entries.length} file.`);
  } catch (e) {
    log(`Zip nahi bana: ${e.message || e}`);
  } finally {
    setBusy(false);
  }
}

async function doEach() {
  const chosen = selectedItems();
  if (!chosen.length) return log("Pehle files chuno.");
  setBusy(true);
  try {
    const io = ctl.io();
    for (let i = 0; i < chosen.length; i++) {
      const it = chosen[i];
      log(`Download: ${it.name} (${i + 1} / ${chosen.length})`);
      const bytes = await io.pull(it.remote, it.size, MAX_DOWNLOAD_BYTES);
      saveBlob(new Blob([bytes], { type: L.mimeFor(it.name) }), it.name);
    }
    log("Sab download ho gaya. Browser ne pooch-ti hai to Allow karo.");
  } catch (e) {
    log(`Download ruk gaya: ${e.message || e}`);
  } finally {
    setBusy(false);
  }
}

async function doRestore() {
  const chosen = selectedItems();
  if (!chosen.length) return log("Pehle files chuno.");
  const dir = $("phone-dir").value;
  try {
    L.validatePhoneDir(dir);
  } catch (e) {
    return log(e.message);
  }
  const total = chosen.reduce((n, it) => n + it.size, 0);
  if (total > ZIP_LIMIT) return log("Ek baar mein 600 MB tak chuno, phir dobara karo.");
  setBusy(true);
  try {
    const io = ctl.io();
    const got = await pullSelected(io, chosen, (s) => log(`Phone se le rahe hain ${s}`));
    const files = got.map((g) => ({ name: g.item.name, bytes: g.bytes }));
    const res = await L.restoreFiles(io, files, dir, { progress: (m) => log(m) });
    const ok = res.filter((r) => r.ok).length;
    log(`Wapas daalna khatam: ${ok} OK, ${res.length - ok} mein dhyaan dena hai. Gallery app mein "${dir.replace(/\/$/, "").split("/").pop()}" folder dekho.`);
  } catch (e) {
    log(`Wapas nahi daal paaye: ${e.message || e}`);
  } finally {
    setBusy(false);
  }
}

async function doPreview(remote) {
  const it = items.find((x) => x.remote === remote);
  if (!it) return;
  if (it.size > L.PREVIEW_MAX_BYTES) return log("Ye file preview ke liye bahut badi hai.");
  setBusy(true);
  try {
    const io = ctl.io();
    const bytes = await io.pull(it.remote, it.size, L.PREVIEW_MAX_BYTES);
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(new Blob([bytes], { type: L.mimeFor(it.name) }));
    const wrap = $("preview");
    wrap.textContent = "";
    const img = new Image();
    img.alt = it.name;
    img.src = previewUrl;
    const cap = document.createElement("p");
    cap.className = "muted small";
    cap.textContent = `${it.name} · ${L.humanSize(it.size)}`;
    wrap.append(img, cap);
    $("preview-box").classList.remove("hidden");
  } catch (e) {
    log(`Dekh nahi paaye: ${e.message || e}`);
  } finally {
    setBusy(false);
  }
}

// ---------- deep carve (read-only, from a user-picked file) ----------

function addFound(entry, file, box) {
  const row = document.createElement("div");
  row.className = "carve-row";
  const info = document.createElement("div");
  const nm = document.createElement("div");
  nm.className = "name";
  nm.textContent = entry.name;
  const meta = document.createElement("div");
  meta.className = "place";
  meta.textContent = `${L.humanSize(entry.size)} · ${entry.verified ? "poori mili" : "shayad adhoori (end nahi mila)"}`;
  info.append(nm, meta);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "ghost";
  btn.textContent = "Download";
  btn.setAttribute("aria-label", `${entry.name} download karo`);
  btn.addEventListener("click", () => {
    const blob = file.slice(entry.start, entry.end, L.mimeFor(entry.name));
    saveBlob(blob, entry.name);
  });
  row.append(info, btn);
  box.appendChild(row);
}

async function doDeep() {
  const f = $("deep-file").files[0];
  if (!f) return log("Pehle ek image file chuno.");
  const kinds = [...document.querySelectorAll(".kinds input:checked")].map((i) => i.value);
  if (!kinds.length) return log("Kam se kam ek type chuno.");
  deepCancel = false;
  setBusy(true);
  $("btn-cancel").classList.remove("hidden");
  const box = $("deep-results");
  box.textContent = "";
  const prog = $("deep-progress");
  const src = {
    size: f.size,
    read: async (off, len) => {
      const end = Math.min(f.size, off + len);
      const buf = new Uint8Array(await f.slice(off, end).arrayBuffer());
      const pct = f.size ? Math.min(100, Math.floor((end / f.size) * 100)) : 100;
      prog.textContent = `Dhoondh rahe hain: ${pct}% (${L.humanSize(end)} / ${L.humanSize(f.size)})`;
      return buf;
    },
  };
  try {
    const res = await L.carve(src, {
      kinds,
      check: () => deepCancel,
      onFound: (entry) => addFound(entry, f, box),
    });
    const n = res.found.length;
    const parts = [res.cancelled ? "Ruka gaya." : "Khatam."];
    parts.push(n ? `${n} file mili.` : "Koi file nahi mili.");
    if (res.unverified) parts.push(`${res.unverified} video ka end pakka nahi hua, wo adhoori ho sakti hai.`);
    prog.textContent = parts.join(" ");
    log(`Gehri khoj: ${n} file mili.`);
  } catch (e) {
    prog.textContent = `Khoj nahi ho paayi: ${e.message || e}`;
  } finally {
    $("btn-cancel").classList.add("hidden");
    setBusy(false);
  }
}

// ---------- start ----------

const ctl = createController({ onChange: renderStatus });

function init() {
  populateYears();
  renderStatus(ctl.snap);
  $("btn-connect").addEventListener("click", async () => {
    setBusy(true);
    try {
      await ctl.connect();
    } finally {
      setBusy(false);
    }
  });
  $("btn-scan").addEventListener("click", doScan);
  $("year").addEventListener("change", () => {
    applyFilter();
    renderRows();
  });
  $("basis").addEventListener("change", () => {
    populateYears();
    applyFilter();
    renderRows();
  });
  $("btn-all").addEventListener("click", () => {
    for (const it of shown) selected.add(it.remote);
    renderRows();
  });
  $("btn-none").addEventListener("click", () => {
    selected.clear();
    renderRows();
  });
  $("rows").addEventListener("change", (ev) => {
    const t = ev.target;
    if (t instanceof HTMLInputElement && t.dataset.remote) {
      if (t.checked) selected.add(t.dataset.remote);
      else selected.delete(t.dataset.remote);
      updateSelectionLine();
    }
  });
  $("rows").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-view]");
    if (b) doPreview(b.dataset.view);
  });
  $("btn-zip").addEventListener("click", doZip);
  $("btn-each").addEventListener("click", doEach);
  $("btn-restore").addEventListener("click", doRestore);
  $("deep-file").addEventListener("change", () => {
    $("btn-deep").disabled = busy || !$("deep-file").files.length;
  });
  $("btn-deep").addEventListener("click", doDeep);
  $("btn-cancel").addEventListener("click", () => {
    deepCancel = true;
  });

  if (ctl.snap.state !== STATE.UNSUPPORTED) {
    ctl.watchUsb();
    ctl.autoConnect();
  }
  log("Taiyaar. Phone judo ke scan karo, ya bina phone ke image file mein dhoondo.");
}

init();
