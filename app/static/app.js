const $ = id => document.getElementById(id);
let state = null, current = null;
const recent = [];

const oops = text => Object.assign(new Error(words(text)), { text });

async function api(path, body) {
  let r;
  try {
    r = await fetch(path, { method: body ? "POST" : "GET", body: body && JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-QueryVerse": "1" } });
  } catch { throw oops(T("QueryVerse isn't running. Start it again, then reload this page.")); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw oops(typeof data.detail === "string" ? S(data.detail) : T("Check the details and try again."));
  return data;
}
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text != null) typeof text === "object" ? say(e, text) : e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(text, action, cls) { const b = el("button", text, cls); b.type = "button"; b.onclick = action; return b; }
const source = () => state.sources.find(s => s.id === $("source").value);
const plural = (n, word) => T(`{0} ${word}${n === 1 ? "" : "s"}`, n);
const labelOf = s => s.demo ? S(s.label) : s.label;

let working = false;
async function busy(message, work, out = $("status")) {
  if (working) return;
  working = true;
  const locked = [...document.querySelectorAll("button, select")].filter(b => !b.disabled);
  locked.forEach(b => b.disabled = true);
  document.body.classList.add("busy");
  say($("status"), "");
  say(out, message);
  try { await work(); if (spoken.get(out)?.textContent === message) say(out, ""); }
  catch (e) { say(out, e.text || e.message); }
  finally { working = false; document.body.classList.remove("busy"); locked.forEach(b => b.disabled = false); syncRun(); }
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
    const o = el("option", s.demo ? labelOf(s) : `${s.label} (${s.kind === "sql" ? "MySQL" : "MongoDB"})`);
    o.value = s.id; return o;
  }));
  if (state.sources.some(s => s.id === keep)) $("source").value = keep;

  say($("mysqlState"), m.signed_in ? T("Signed in as {0}", m.user) : m.found ? T("Running on port {0}", String(m.port))
    : T("Not found on port {0}. Start MySQL, or use the demo shop for now.", String(m.port)));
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

  say($("aiState"), state.ai.ready ? T("Key added") : T("No key yet"));
  $("aiState").classList.toggle("on", state.ai.ready);
  $("aiForget").hidden = !state.ai.own;
  $("mongoOn").hidden = !state.mongo.open; $("mongoDetails").hidden = state.mongo.open;
  document.querySelectorAll(".remember").forEach(x => x.hidden = !state.can_remember);
}

function openSource(id) { $("source").value = id; show("work"); return pickSource(); }

$("mysqlLogin").onsubmit = e => { e.preventDefault(); busy(T("Signing in…"), async () => {
  const body = { user: $("user").value, password: $("password").value, port: +$("port").value, remember: $("mysqlRemember").checked };
  $("password").value = "";
  draw(await api("/api/mysql/login", body));
  if (!state.mysql.databases.length) say($("openError"), T("This account can't see any databases yet."));
}, $("mysqlError")); };
$("mysqlOpen").onsubmit = e => { e.preventDefault(); busy(T("Opening…"), async () => {
  draw(await api("/api/mysql/open", { database: $("database").value,
    allow_changes: document.querySelector("[name=access]:checked").value === "change" }));
  await openSource("mysql");
}, $("openError")); };
$("mysqlLogout").onclick = () => busy(T("Signing out…"), async () => { $("database").value = ""; draw(await api("/api/mysql/logout", {})); }, $("openError"));
$("aiForm").onsubmit = e => { e.preventDefault(); busy(T("Checking the key…"), async () => {
  draw(await api("/api/ai/key", { key: $("key").value, remember: $("aiRemember").checked })); $("key").value = "";
}, $("aiError")); };
$("aiForget").onclick = () => busy(T("Removing…"), async () => draw(await api("/api/ai/forget", {})), $("aiError"));
$("mongoForm").onsubmit = e => { e.preventDefault(); busy(T("Connecting…"), async () => {
  draw(await api("/api/mongo/connect", { uri: $("uri").value, database: $("mongoDb").value,
    allow_changes: $("mongoChanges").checked, remember: $("mongoRemember").checked }));
  $("uri").value = ""; await openSource("mongo");
}, $("mongoError")); };
$("mongoOff").onclick = () => busy(T("Disconnecting…"), async () => draw(await api("/api/mongo/disconnect", {})), $("mongoError"));
$("demoSql").onclick = () => openSource("demo_sql");
$("demoMongo").onclick = () => openSource("demo_mongo");
document.querySelectorAll(".reveal").forEach(b => b.onclick = () => {
  const input = $(b.dataset.for), hidden = input.type === "password";
  input.type = hidden ? "text" : "password"; b.replaceChildren(el("span", hidden ? T("Hide") : T("Show")));
});
const connections = () => busy(null, async () => { draw(await api("/api/state")); show("connect"); });
$("toConnections").onclick = connections;
$("addKey").onclick = async () => { await connections(); $("key").focus(); };
$("brand").onclick = e => { e.preventDefault(); if (state && !$("connect").hidden) openSource($("source").value); };

/* ---------- Workspace ---------- */

async function pickSource() {
  const s = source();
  clearCard(); say($("status"), "");
  say($("access"), s.changes ? T("Changes need your approval") : T("Look only")); $("access").classList.toggle("locked", !s.changes);
  $("reset").hidden = !s.demo;
  $("chooseFile").hidden = !s.changes; $("allowChanges").hidden = s.changes;
  say($("dropText"), s.changes ? T("Drop a file anywhere on this page.") : T("This database is open as look only. To add data, open it again with Make changes."));
  $("noKey").hidden = state.ai.ready;
  say($("noKeyText"), s.samples.length ? T("These suggestions work now. To ask your own questions, add a Groq key.")
    : T("You can browse tables and write queries now. To ask your own questions, add a Groq key."));
  $("structureTitle").replaceChildren(el("span", s.kind === "sql" ? T("Tables") : T("Collections")));
  const tables = await loadSchema();
  const ideas = s.samples.map((text, i) => button(S(text), () => { $("question").value = words(S(text)); ask(S(text), () => api("/api/sample", { source: s.id, index: i })); }));
  if (!s.samples.length && state.ai.ready) for (const t of tables.slice(0, 3)) {
    const text = T("How many records are in {0}?", t);
    ideas.push(button(text, () => { $("question").value = words(text); $("ask").requestSubmit(); }));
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
      for (const f of info.fields) { const li = el("li", f.name); li.append(el("span", f.key ? T("key") : f.type.toLowerCase(), f.key ? "isKey" : "")); ul.append(li); }
      const query = s.kind === "sql" ? `SELECT * FROM ${s.id === "mysql" ? "`" + name.replaceAll("`", "``") + "`" : `"${name}"`} LIMIT 50`
        : JSON.stringify({ operation: "find", collection: name, limit: 50 });
      d.append(el("summary", name), ul, button(s.kind === "sql" ? T("Show rows") : T("Show documents"),
        () => ask(null, () => api("/api/check", { source: s.id, query }), T("First records in {0}", name)), "link"));
      d.dataset.text = [name, ...info.fields.map(f => f.name)].join(" ").toLowerCase();
      box.append(d);
    }
    if (!box.children.length) box.append(el("p", T("Nothing here yet.")));
    return Object.keys(schema);
  } catch (e) { box.append(el("p", e.text || e.message, "error")); return []; }
}
$("filter").oninput = () => { const q = $("filter").value.trim().toLowerCase();
  document.querySelectorAll("#structure details").forEach(d => d.hidden = !d.dataset.text.includes(q)); };

function clearCard() { current = null; $("card").hidden = true; $("result").replaceChildren(); closeImport(); }

const things = n => plural(n, source().kind === "sql" ? "row" : "document");
function sentence(p) {
  const n = p.impact, a = p.action.toUpperCase(), t = p.target;
  if (a.startsWith("DELETE")) return [T("Delete {0} from {1}?", things(n), t), T("Delete {0}", things(n))];
  if (a.startsWith("UPDATE")) return [T("Change {0} in {1}?", things(n), t), T("Change {0}", things(n))];
  if (a.startsWith("INSERT")) return [T("Add to {0}?", t), T("Add it")];
  if (a === "TRUNCATE") return [T("Empty {0}? This removes {1}.", t, things(n)), T("Empty {0}", t)];
  if (a.startsWith("DROP")) return [T("Remove {0} completely, with its {1}?", t, things(n)), T("Remove {0}", t)];
  if (a.startsWith("ALTER")) return [T("Change the structure of {0}?", t), T("Change {0}", t)];
  if (a.startsWith("CREATE")) return [T("Create {0}?", t), T("Create it")];
  return [T("Change {0}?", t), T("Change it")];
}

function showPlan(p, title) {
  const level = p.blocked ? "blocked" : p.level;
  current = p.blocked ? null : p;
  $("card").hidden = false; $("card").dataset.level = level;
  const changing = level === "write" || level === "destructive", [head, action] = changing ? sentence(p) : [];
  say($("headline"), { read: title || T("Here's what I found"), blocked: T("This was blocked"), manual: T("Your query") }[level] || head);
  const about = p.blocked || p.explanation ? S(p.blocked || p.explanation) : level === "manual" ? T("It's checked before anything runs.") : "";
  say($("explanation"), p.sample ? T("{0} This is a ready-made demo query.", about) : about);
  $("warnings").replaceChildren(...(p.warnings || []).map(w => el("li", S(w))));
  $("result").replaceChildren();
  $("query").value = p.query; $("query").rows = Math.min(18, p.query.split("\n").length + 1);
  $("shell").textContent = p.shell || "";
  $("queryBox").open = level !== "read";
  $("recheck").hidden = level !== "manual"; $("recheck").replaceChildren(el("span", level === "manual" ? T("Check and run") : T("Check edited query")));
  $("approve").hidden = !changing; $("typed").hidden = level !== "destructive"; $("confirm").value = "";
  say($("confirmLabel"), T("Type {0} to approve", p.target));
  say($("run"), action || "");
  syncRun();
  if (changing || level === "blocked") $("headline").focus();
}
function syncRun() {
  if (working) return;
  $("run").disabled = !current || $("query").value !== current.query || (current.level === "destructive" && $("confirm").value !== current.target);
}

function drawTable(r, box = $("result")) {
  if (!r.rows.length) return box.replaceChildren(el("p", T("No matching records."), "count"));
  const wrap = el("div", null, "scroll"), t = el("table"), head = el("tr"); wrap.tabIndex = 0;
  const numeric = r.columns.map((_, i) => r.rows.some(x => x[i] != null) && r.rows.every(x => x[i] == null || typeof x[i] === "number" || /^-?\d+\.\d+$/.test(x[i])));
  r.columns.forEach((c, i) => head.append(el("th", c, numeric[i] ? "num" : ""))); t.append(head);
  for (const row of r.rows) {
    const tr = el("tr");
    row.forEach((v, i) => tr.append(v == null ? el("td", T("empty"), "empty")
      : el("td", typeof v === "object" ? JSON.stringify(v) : String(v), numeric[i] ? "num" : "")));
    t.append(tr);
  }
  wrap.append(t);
  box.replaceChildren(wrap, el("p", r.truncated ? T("Showing the first {0}. There are more.", r.rows.length) : plural(r.rows.length, "result"), "count"));
}

async function execute() {
  const p = current, confirm = p.level === "read" ? "" : p.level === "write" ? "confirm" : $("confirm").value;
  const r = await api("/api/run", { id: p.id, confirm });
  if (r.columns) return drawTable(r);
  current = null;
  $("approve").hidden = true; $("queryBox").open = false; $("warnings").replaceChildren();
  $("card").dataset.level = "read";
  say($("headline"), T("Done")); say($("explanation"), "");
  $("result").replaceChildren(el("p", r.affected == null ? T("The change was made.") : T("{0} affected.", things(r.affected)), "done"));
  await loadSchema();
}

function ask(question, getPlan, title) {
  return busy(question === null ? T("Loading…") : T("Working out the query…"), async () => {
    clearCard();
    const p = await getPlan();
    if (question) remember(words(question));
    if (p.clarification) { say($("status"), S(p.clarification)); $("question").focus(); return; }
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
  const q = $("question").value.trim(), s = source(), i = s.samples.findIndex(x => x === q || words(S(x)) === q);
  if (!q) return;
  if (!state.ai.ready && i < 0) { say($("status"), T("Add a Groq key in Connections to ask your own questions.")); return; }
  ask(q, () => i >= 0 ? api("/api/sample", { source: s.id, index: i }) : api("/api/generate", { source: s.id, question: q, language }));
};
$("question").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("ask").requestSubmit(); } };
$("manual").onclick = () => {
  const name = document.querySelector("#structure summary")?.textContent || "table_name";
  say($("status"), "");
  showPlan({ level: "manual", query: source().kind === "sql" ? `SELECT * FROM ${name}`
    : JSON.stringify({ operation: "find", collection: name, filter: {} }, null, 2) });
  current = null; $("query").focus();
};
$("query").oninput = () => { $("recheck").hidden = false; syncRun(); };
$("recheck").onclick = () => { const query = $("query").value; ask(null, () => api("/api/check", { source: source().id, query })); };
$("confirm").oninput = syncRun;
$("run").onclick = () => busy(T("Making the change…"), execute);
$("cancel").onclick = () => { clearCard(); say($("status"), T("Nothing was changed.")); };
$("source").onchange = pickSource;
$("reset").onclick = () => busy(T("Restoring…"), async () => {
  await api("/api/reset", { source: source().id }); await pickSource(); say($("status"), T("Demo data restored.")); });

/* ---------- Excel import ---------- */

let incoming = null;
function closeImport() { incoming = null; $("import").hidden = true; $("sheets").replaceChildren(); say($("importError"), ""); }

function readFile(file) {
  const s = source();
  return busy(T("Reading {0}…", file.name), async () => {
    if (!s.changes) throw oops(T("This database is open as look only. To add data, open it again with Make changes."));
    clearCard();
    let r;
    try {
      r = await fetch("/api/import/read?source=" + encodeURIComponent(s.id), { method: "POST", body: file,
        headers: { "Content-Type": "application/octet-stream", "X-QueryVerse": "1", "X-Filename": encodeURIComponent(file.name) } });
    } catch { throw oops(T("The file couldn't be sent. If it's larger than 25 MB, split it. Otherwise check that QueryVerse is running.")); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw oops(typeof data.detail === "string" ? S(data.detail) : T("This file couldn't be read."));
    showImport(data);
  });
}

function showImport(data) {
  const table = source().kind === "sql";
  incoming = { id: data.id, sheets: data.sheets.map((sheet, i) => {
    const box = el("div", null, "sheetIn"), pick = el("select"), name = el("input"), note = el("p", null, "note"), rows = el("div", null, "sheetRows");
    const option = (value, text) => { const o = el("option", text); o.value = value; pick.append(o); };
    option("new", table ? T("Make a new table") : T("Make a new collection"));
    for (const [t, m] of Object.entries(sheet.matches)) if (m.some(Boolean)) option("into:" + t, T("Add to {0}", t));
    option("skip", T("Leave this sheet out"));
    pick.value = sheet.table ? "into:" + sheet.table : "new";
    pick.id = "pick" + i; name.id = "name" + i; name.value = sheet.new_name; name.maxLength = 60; name.spellcheck = false;
    const field = (input, text) => { const f = el("div", null, "field"), l = el("label", text); l.htmlFor = input.id; f.append(l, input); return f; };
    const nameField = field(name, table ? T("Name of the new table") : T("Name of the new collection")), choices = el("div", null, "choices");
    choices.append(field(pick, T("Where should it go?")), nameField);
    const warnings = el("ul"); warnings.append(...sheet.warnings.map(w => el("li", S(w))));
    box.append(el("h3", [sheet.name + ":", plural(sheet.count, "row")]), choices, note); if (sheet.warnings.length) box.append(warnings);
    box.append(rows);
    drawTable({ columns: sheet.columns, rows: sheet.rows, truncated: sheet.count > sheet.rows.length }, rows);
    pick.onchange = () => {
      nameField.hidden = pick.value !== "new"; rows.hidden = pick.value === "skip"; say(note, "");
      if (pick.value.startsWith("into:")) {
        const m = sheet.matches[pick.value.slice(5)];
        const renamed = sheet.columns.flatMap((c, k) => m[k] && m[k] !== c ? [T("{0} goes into {1}", c, m[k])] : []);
        const lost = sheet.columns.filter((_, k) => !m[k]);
        say(note, [lost.length ? T("Left out, because {0} has no matching column: {1}.", pick.value.slice(5), lost.join(", ")) : T("Every column has a place."),
          ...renamed]);
        note.className = lost.length ? "note caution" : "note";
      }
      syncImport();
    };
    $("sheets").append(box);
    return { count: sheet.count, pick, name };
  }) };
  say($("importTitle"), T("Add {0} to {1}?", data.file, labelOf(source())));
  $("import").hidden = false;
  incoming.sheets.forEach(s => s.pick.onchange());
  $("importTitle").focus();
}
function syncImport() {
  const n = incoming.sheets.reduce((sum, s) => sum + (s.pick.value === "skip" ? 0 : s.count), 0);
  say($("importRun"), n ? T("Add {0}", plural(n, "row")) : T("Nothing to add")); $("importRun").disabled = !n;
}
$("importRun").onclick = () => { say($("importError"), ""); busy(T("Adding the rows…"), async () => {
  const sheets = incoming.sheets.flatMap((s, i) => s.pick.value === "skip" ? []
    : [s.pick.value === "new" ? { sheet: i, new_name: s.name.value } : { sheet: i, table: s.pick.value.slice(5) }]);
  const { added } = await api("/api/import/run", { id: incoming.id, sheets });
  closeImport();
  await pickSource();
  say($("status"), added.map(a => T("{0} added to {1}.", plural(a.rows, "row"), a.table)));
}, $("importError")); };
$("importCancel").onclick = () => { closeImport(); say($("status"), T("Nothing was added.")); };
$("chooseFile").onclick = () => $("file").click();
$("addExcel").onclick = () => source().changes ? $("file").click() : say($("status"), T("This database is open as look only. To add data, open it again with Make changes."));
$("allowChanges").onclick = connections;
$("file").onchange = () => { const f = $("file").files[0]; if (f) readFile(f).finally(() => $("file").value = ""); };

const hasFile = e => [...(e.dataTransfer?.types || [])].includes("Files");
const canDrop = () => !$("work").hidden && !working;
// Handled for the whole page, so a missed drop never makes the browser leave QueryVerse.
document.addEventListener("dragover", e => { if (!hasFile(e)) return; e.preventDefault();
  e.dataTransfer.dropEffect = canDrop() ? "copy" : "none"; document.body.classList.toggle("dropping", canDrop()); });
document.addEventListener("dragleave", e => { if (!e.relatedTarget) document.body.classList.remove("dropping"); });
document.addEventListener("drop", e => { if (!hasFile(e)) return; e.preventDefault(); document.body.classList.remove("dropping");
  if (!canDrop()) return;
  if (e.dataTransfer.files.length !== 1) { say($("status"), T("Drop one file at a time.")); return; }
  readFile(e.dataTransfer.files[0]); });

/* ---------- The opening example ---------- */

// The same question in each language, once, ending in the one in use. Then the answer appears.
(async () => {
  const question = "Who are the top 5 customers by total spend?", bubble = $("bubble");
  const wait = ms => new Promise(done => setTimeout(done, ms));
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    for (const other of LANGUAGES.filter(x => x !== language)) {
      bubble.lang = other;
      bubble.textContent = other === "en" ? question : WORDS[question][LANGUAGES.indexOf(other) - 1];
      await wait(1500);
    }
  }
  bubble.removeAttribute("lang");
  say(bubble, T(question));
  $("talk").classList.add("answered");
})();

(async () => {
  try {
    draw(await api("/api/state"));
    if (state.mysql.open) await openSource("mysql"); else show("connect");
  } catch (e) { document.body.prepend(el("p", e.text || e.message, "caution")); }
})();
