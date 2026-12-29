const $ = id => document.getElementById(id);
let state = null, current = null;
const recent = [];

async function api(path, body) {
  let r;
  try {
    r = await fetch(path, { method: body ? "POST" : "GET", body: body && JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-QueryVerse": "1" } });
  } catch { throw new Error("QueryVerse isn't running. Start it again, then reload this page."); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the details and try again.");
  return data;
}
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(text, action, cls) { const b = el("button", text, cls); b.type = "button"; b.onclick = action; return b; }
const source = () => state.sources.find(s => s.id === $("source").value);
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

let working = false;
async function busy(message, work, out = $("status")) {
  if (working) return;
  working = true;
  const locked = [...document.querySelectorAll("button, select")].filter(b => !b.disabled);
  locked.forEach(b => b.disabled = true);
  $("status").textContent = out === $("status") ? message : "";
  out.textContent = message === null ? "" : message;
  try { await work(); if (out.textContent === message) out.textContent = ""; }
  catch (e) { out.textContent = e.message; }
  finally { working = false; locked.forEach(b => b.disabled = false); syncRun(); }
}

/* ---------- Connections ---------- */

function show(view) {
  $("connect").hidden = view !== "connect";
  $("work").hidden = $("switcher").hidden = view !== "work";
  $("toConnections").hidden = view === "connect";
  window.scrollTo(0, 0);
}

function draw(next) {
  state = next;
  const m = state.mysql, keep = $("source").value;
  $("source").replaceChildren(...state.sources.map(s => {
    const o = el("option", s.kind === "sql" && !s.demo ? `${s.label} (MySQL)` : s.kind === "mongo" && !s.demo ? `${s.label} (MongoDB)` : s.label);
    o.value = s.id; return o;
  }));
  if (state.sources.some(s => s.id === keep)) $("source").value = keep;

  $("mysqlState").textContent = m.signed_in ? `Signed in as ${m.user}` : m.found ? `Running on port ${m.port}`
    : `Not found on port ${m.port}. Start MySQL, or use the demo shop for now.`;
  $("mysqlState").classList.toggle("on", m.signed_in || m.found);
  $("mysqlLogin").hidden = m.signed_in; $("mysqlOpen").hidden = !m.signed_in;
  if (!$("user").value) $("user").value = m.user;
  $("port").value = m.port;
  const wanted = $("database").value || m.database;
  $("database").replaceChildren(...m.databases.map(d => { const o = el("option", d); o.value = d; return o; }));
  const match = m.databases.find(d => d.toLowerCase() === (wanted || "").toLowerCase());
  if (match) $("database").value = match;
  document.querySelector(`[name=access][value=${m.allow_changes ? "change" : "read"}]`).checked = true;
  $("rootWarning").hidden = m.user !== "root";

  $("aiState").textContent = state.ai.ready ? "Key added" : "No key yet";
  $("aiState").classList.toggle("on", state.ai.ready);
  $("aiForget").hidden = !state.ai.own;
  $("mongoOn").hidden = !state.mongo.open; $("mongoDetails").hidden = state.mongo.open;
  document.querySelectorAll(".remember").forEach(x => x.hidden = !state.can_remember);
}

function openSource(id) { $("source").value = id; show("work"); return pickSource(); }

$("mysqlLogin").onsubmit = e => { e.preventDefault(); busy("Signing in…", async () => {
  const body = { user: $("user").value, password: $("password").value, port: +$("port").value, remember: $("mysqlRemember").checked };
  $("password").value = "";
  draw(await api("/api/mysql/login", body));
  if (!state.mysql.databases.length) $("openError").textContent = "This account can't see any databases yet.";
}, $("mysqlError")); };
$("mysqlOpen").onsubmit = e => { e.preventDefault(); busy("Opening…", async () => {
  draw(await api("/api/mysql/open", { database: $("database").value,
    allow_changes: document.querySelector("[name=access]:checked").value === "change" }));
  await openSource("mysql");
}, $("openError")); };
$("mysqlLogout").onclick = () => busy("Signing out…", async () => { $("database").value = ""; draw(await api("/api/mysql/logout", {})); }, $("openError"));
$("aiForm").onsubmit = e => { e.preventDefault(); busy("Checking the key…", async () => {
  draw(await api("/api/ai/key", { key: $("key").value, remember: $("aiRemember").checked })); $("key").value = "";
}, $("aiError")); };
$("aiForget").onclick = () => busy("Removing…", async () => draw(await api("/api/ai/forget", {})), $("aiError"));
$("mongoForm").onsubmit = e => { e.preventDefault(); busy("Connecting…", async () => {
  draw(await api("/api/mongo/connect", { uri: $("uri").value, database: $("mongoDb").value,
    allow_changes: $("mongoChanges").checked, remember: $("mongoRemember").checked }));
  $("uri").value = ""; await openSource("mongo");
}, $("mongoError")); };
$("mongoOff").onclick = () => busy("Disconnecting…", async () => draw(await api("/api/mongo/disconnect", {})), $("mongoError"));
$("demoSql").onclick = () => openSource("demo_sql");
$("demoMongo").onclick = () => openSource("demo_mongo");
document.querySelectorAll(".reveal").forEach(b => b.onclick = () => {
  const input = $(b.dataset.for), hidden = input.type === "password";
  input.type = hidden ? "text" : "password"; b.textContent = hidden ? "Hide" : "Show";
});
const connections = () => busy("", async () => { draw(await api("/api/state")); show("connect"); });
$("toConnections").onclick = connections;
$("addKey").onclick = async () => { await connections(); $("key").focus(); };
$("brand").onclick = e => { e.preventDefault(); if (state && !$("connect").hidden) openSource($("source").value); };

/* ---------- Workspace ---------- */

async function pickSource() {
  const s = source();
  clearCard(); $("status").textContent = "";
  $("access").textContent = s.changes ? "Changes need your approval" : "Look only";
  $("reset").hidden = !s.demo; $("drop").hidden = !s.changes;
  $("noKey").hidden = state.ai.ready;
  $("noKey").firstChild.textContent = s.samples.length ? "The suggestions below work now. To ask your own questions, "
    : "You can browse tables and write queries now. To ask in plain English, ";
  $("structureTitle").textContent = s.kind === "sql" ? "Tables" : "Collections";
  const tables = await loadSchema();
  const ideas = s.samples.map((text, i) => button(text, () => { $("question").value = text; ask(text, () => api("/api/sample", { source: s.id, index: i })); }));
  if (!s.samples.length && state.ai.ready) for (const t of tables.slice(0, 3)) {
    const text = `How many records are in ${t}?`;
    ideas.push(button(text, () => { $("question").value = text; $("ask").requestSubmit(); }));
  }
  $("ideas").replaceChildren(...ideas);
}

async function loadSchema() {
  const box = $("structure"), s = source();
  box.replaceChildren(); $("filter").value = "";
  try {
    const schema = await api("/api/schema/" + encodeURIComponent(s.id));
    for (const [name, info] of Object.entries(schema)) {
      const d = el("details"), ul = el("ul");
      for (const f of info.fields) { const li = el("li", f.name); li.append(el("span", f.key ? "key" : f.type.toLowerCase())); ul.append(li); }
      const query = s.kind === "sql" ? `SELECT * FROM ${s.id === "mysql" ? "`" + name.replaceAll("`", "``") + "`" : `"${name}"`} LIMIT 50`
        : JSON.stringify({ operation: "find", collection: name, limit: 50 });
      d.append(el("summary", name), ul, button(s.kind === "sql" ? "Show rows" : "Show documents",
        () => ask(null, () => api("/api/check", { source: s.id, query }), `First records in ${name}`), "link"));
      d.dataset.text = [name, ...info.fields.map(f => f.name)].join(" ").toLowerCase();
      box.append(d);
    }
    if (!box.children.length) box.append(el("p", "Nothing here yet."));
    return Object.keys(schema);
  } catch (e) { box.append(el("p", e.message, "error")); return []; }
}
$("filter").oninput = () => { const q = $("filter").value.trim().toLowerCase();
  document.querySelectorAll("#structure details").forEach(d => d.hidden = !d.dataset.text.includes(q)); };

function clearCard() { current = null; $("card").hidden = true; $("result").replaceChildren(); closeImport(); }

const things = n => plural(n, source().kind === "sql" ? "row" : "document");
function sentence(p) {
  const n = p.impact, a = p.action.toUpperCase(), t = p.target;
  if (a.startsWith("DELETE")) return [`Delete ${things(n)} from ${t}?`, `Delete ${things(n)}`];
  if (a.startsWith("UPDATE")) return [`Change ${things(n)} in ${t}?`, `Change ${things(n)}`];
  if (a.startsWith("INSERT")) return [`Add to ${t}?`, "Add it"];
  if (a === "TRUNCATE") return [`Empty ${t}? All ${things(n)} will go.`, `Empty ${t}`];
  if (a.startsWith("DROP")) return [`Remove ${t} completely, with its ${things(n)}?`, `Remove ${t}`];
  if (a.startsWith("ALTER")) return [`Change the structure of ${t}?`, `Change ${t}`];
  if (a.startsWith("CREATE")) return [`Create ${t}?`, "Create it"];
  return [`Change ${t}?`, "Change it"];
}

function showPlan(p, title) {
  const level = p.blocked ? "blocked" : p.level;
  current = p.blocked ? null : p;
  $("card").hidden = false; $("card").dataset.level = level;
  const changing = level === "write" || level === "destructive", [head, action] = changing ? sentence(p) : [];
  $("headline").textContent = { read: title || "Here's what I found", blocked: "This was blocked", manual: "Your query" }[level] || head;
  $("explanation").textContent = p.blocked || p.explanation || (level === "manual" ? "It's checked before anything runs." : "");
  if (p.sample) $("explanation").textContent += " This is a ready-made demo query.";
  $("warnings").replaceChildren(...(p.warnings || []).map(w => el("li", w)));
  $("result").replaceChildren();
  $("query").value = p.query; $("query").rows = Math.min(18, p.query.split("\n").length + 1);
  $("shell").textContent = p.shell || "";
  $("queryBox").open = level !== "read";
  $("recheck").hidden = level !== "manual"; $("recheck").textContent = level === "manual" ? "Check and run" : "Check edited query";
  $("approve").hidden = !changing; $("typed").hidden = level !== "destructive"; $("confirm").value = "";
  $("confirmLabel").textContent = `Type ${p.target} to approve`;
  $("run").textContent = action || "";
  syncRun();
  if (changing || level === "blocked") $("headline").focus();
}
function syncRun() {
  if (working) return;
  $("run").disabled = !current || $("query").value !== current.query || (current.level === "destructive" && $("confirm").value !== current.target);
}

function drawTable(r, box = $("result")) {
  if (!r.rows.length) return box.replaceChildren(el("p", "No matching records.", "count"));
  const wrap = el("div", null, "scroll"), t = el("table"), head = el("tr"); wrap.tabIndex = 0;
  const numeric = r.columns.map((_, i) => r.rows.some(x => x[i] != null) && r.rows.every(x => x[i] == null || typeof x[i] === "number" || /^-?\d+\.\d+$/.test(x[i])));
  r.columns.forEach((c, i) => head.append(el("th", c, numeric[i] ? "num" : ""))); t.append(head);
  for (const row of r.rows) {
    const tr = el("tr");
    row.forEach((v, i) => tr.append(v == null ? el("td", "empty", "empty")
      : el("td", typeof v === "object" ? JSON.stringify(v) : String(v), numeric[i] ? "num" : "")));
    t.append(tr);
  }
  wrap.append(t);
  box.replaceChildren(wrap, el("p", r.truncated ? `Showing the first ${r.rows.length}. There are more.` : plural(r.rows.length, "result"), "count"));
}

async function execute() {
  const p = current, confirm = p.level === "read" ? "" : p.level === "write" ? "confirm" : $("confirm").value;
  const r = await api("/api/run", { id: p.id, confirm });
  if (r.columns) return drawTable(r);
  current = null;
  $("approve").hidden = true; $("queryBox").open = false; $("warnings").replaceChildren();
  $("card").dataset.level = "read";
  $("headline").textContent = "Done"; $("explanation").textContent = "";
  $("result").replaceChildren(el("p", r.affected == null ? "The change was made." : `${things(r.affected)} affected.`, "done"));
  await loadSchema();
}

function ask(question, getPlan, title) {
  return busy(question === null ? "Loading…" : "Working out the query…", async () => {
    clearCard();
    const p = await getPlan();
    if (question) remember(question);
    if (p.clarification) { $("status").textContent = p.clarification; $("question").focus(); return; }
    showPlan(p, title || question);
    if (p.level === "read") await execute();
  });
}
function remember(q) {
  const i = recent.indexOf(q); if (i >= 0) recent.splice(i, 1);
  recent.unshift(q); recent.length = Math.min(recent.length, 6);
  $("recent").hidden = recent.length < 2;
  $("recentList").replaceChildren(...recent.slice(1).map(text => { const li = el("li");
    li.append(button(text, () => { $("question").value = text; $("question").focus(); window.scrollTo(0, 0); }, "link")); return li; }));
}

$("ask").onsubmit = e => {
  e.preventDefault();
  const q = $("question").value.trim(), s = source(), i = s.samples.indexOf(q);
  if (!q) return;
  if (!state.ai.ready && i < 0) { $("status").textContent = "Add a Groq key in Connections to ask your own questions."; return; }
  ask(q, () => i >= 0 ? api("/api/sample", { source: s.id, index: i }) : api("/api/generate", { source: s.id, question: q }));
};
$("question").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("ask").requestSubmit(); } };
$("manual").onclick = () => {
  const name = document.querySelector("#structure summary")?.textContent || "table_name";
  $("status").textContent = "";
  showPlan({ level: "manual", query: source().kind === "sql" ? `SELECT * FROM ${name}`
    : JSON.stringify({ operation: "find", collection: name, filter: {} }, null, 2) });
  current = null; $("query").focus();
};
$("query").oninput = () => { $("recheck").hidden = false; syncRun(); };
$("recheck").onclick = () => { const query = $("query").value; ask(null, () => api("/api/check", { source: source().id, query })); };
$("confirm").oninput = syncRun;
$("run").onclick = () => busy("Making the change…", execute);
$("cancel").onclick = () => { clearCard(); $("status").textContent = "Nothing was changed."; };
$("source").onchange = pickSource;
$("reset").onclick = () => busy("Restoring…", async () => {
  await api("/api/reset", { source: source().id }); await pickSource(); $("status").textContent = "Demo data restored."; });

/* ---------- Excel import ---------- */

let incoming = null;
function closeImport() { incoming = null; $("import").hidden = true; $("sheets").replaceChildren(); $("importError").textContent = ""; }

function readFile(file) {
  const s = source();
  return busy(`Reading ${file.name}…`, async () => {
    if (!s.changes) throw new Error(`${s.label} is open as look only, so nothing can be added. You can change that in Connections.`);
    clearCard();
    let r;
    try {
      r = await fetch("/api/import/read?source=" + encodeURIComponent(s.id), { method: "POST", body: file,
        headers: { "Content-Type": "application/octet-stream", "X-QueryVerse": "1", "X-Filename": encodeURIComponent(file.name) } });
    } catch { throw new Error("The file couldn't be sent. If it's larger than 25 MB, split it. Otherwise check that QueryVerse is running."); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "This file couldn't be read.");
    showImport(data);
  });
}

function showImport(data) {
  const thing = source().kind === "sql" ? "table" : "collection";
  incoming = { id: data.id, sheets: data.sheets.map((sheet, i) => {
    const box = el("div", null, "sheetIn"), pick = el("select"), name = el("input"), note = el("p", null, "note"), rows = el("div", null, "sheetRows");
    const option = (value, text) => { const o = el("option", text); o.value = value; pick.append(o); };
    option("new", `Make a new ${thing}`);
    for (const [t, m] of Object.entries(sheet.matches)) if (m.some(Boolean)) option("into:" + t, `Add to ${t}`);
    option("skip", "Leave this sheet out");
    pick.value = sheet.table ? "into:" + sheet.table : "new";
    pick.id = "pick" + i; name.id = "name" + i; name.value = sheet.new_name; name.maxLength = 60; name.spellcheck = false;
    const field = (input, text) => { const f = el("div", null, "field"), l = el("label", text); l.htmlFor = input.id; f.append(l, input); return f; };
    const nameField = field(name, `Name of the new ${thing}`), choices = el("div", null, "choices");
    choices.append(field(pick, "Where should it go?"), nameField);
    const warnings = el("ul"); warnings.append(...sheet.warnings.map(w => el("li", w)));
    box.append(el("h3", `${sheet.name}: ${plural(sheet.count, "row")}`), choices, note); if (sheet.warnings.length) box.append(warnings);
    box.append(rows);
    drawTable({ columns: sheet.columns, rows: sheet.rows, truncated: sheet.count > sheet.rows.length }, rows);
    pick.onchange = () => {
      nameField.hidden = pick.value !== "new"; rows.hidden = pick.value === "skip"; note.textContent = "";
      if (pick.value.startsWith("into:")) {
        const m = sheet.matches[pick.value.slice(5)];
        const renamed = sheet.columns.flatMap((c, k) => m[k] && m[k] !== c ? [`${c} goes into ${m[k]}`] : []);
        const lost = sheet.columns.filter((_, k) => !m[k]);
        note.textContent = [lost.length ? `Left out, because ${pick.value.slice(5)} has no matching column: ${lost.join(", ")}.` : "Every column has a place.",
          renamed.length ? renamed.join(", ") + "." : ""].join(" ").trim();
        note.className = lost.length ? "note caution" : "note";
      }
      syncImport();
    };
    $("sheets").append(box);
    return { count: sheet.count, pick, name };
  }) };
  $("importTitle").textContent = `Add ${data.file} to ${source().label}?`;
  $("import").hidden = false;
  incoming.sheets.forEach(s => s.pick.onchange());
  $("importTitle").focus();
}
function syncImport() {
  const n = incoming.sheets.reduce((sum, s) => sum + (s.pick.value === "skip" ? 0 : s.count), 0);
  $("importRun").textContent = n ? `Add ${plural(n, "row")}` : "Nothing to add"; $("importRun").disabled = !n;
}
$("importRun").onclick = () => { $("importError").textContent = ""; busy("Adding the rows…", async () => {
  const sheets = incoming.sheets.flatMap((s, i) => s.pick.value === "skip" ? []
    : [s.pick.value === "new" ? { sheet: i, new_name: s.name.value } : { sheet: i, table: s.pick.value.slice(5) }]);
  const { added } = await api("/api/import/run", { id: incoming.id, sheets });
  closeImport();
  await pickSource();
  $("status").textContent = "Done. " + added.map(a => `${plural(a.rows, "row")} added to ${a.table}.`).join(" ");
}, $("importError")); };
$("importCancel").onclick = () => { closeImport(); $("status").textContent = "Nothing was added."; };
$("chooseFile").onclick = () => $("file").click();
$("file").onchange = () => { const f = $("file").files[0]; if (f) readFile(f).finally(() => $("file").value = ""); };

const hasFile = e => [...(e.dataTransfer?.types || [])].includes("Files");
const canDrop = () => !$("work").hidden && !working;
// Handled for the whole page, so a missed drop never makes the browser leave QueryVerse.
document.addEventListener("dragover", e => { if (!hasFile(e)) return; e.preventDefault();
  e.dataTransfer.dropEffect = canDrop() ? "copy" : "none"; document.body.classList.toggle("dropping", canDrop()); });
document.addEventListener("dragleave", e => { if (!e.relatedTarget) document.body.classList.remove("dropping"); });
document.addEventListener("drop", e => { if (!hasFile(e)) return; e.preventDefault(); document.body.classList.remove("dropping");
  if (!canDrop()) return;
  if (e.dataTransfer.files.length !== 1) { $("status").textContent = "Drop one file at a time."; return; }
  readFile(e.dataTransfer.files[0]); });

(async () => {
  try {
    draw(await api("/api/state"));
    if (state.mysql.open) await openSource("mysql"); else show("connect");
  } catch (e) { document.body.prepend(el("p", e.message, "caution")); }
})();
