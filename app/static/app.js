"use strict";
const STEPS = ["plan", "implement", "review", "approve", "overview"];
const LABEL = { plan: "Plan", implement: "Implement", review: "Review", approve: "Approve", overview: "Overview" };
const BATCH = [["start", "Start"], ["batch_approve", "Approve batch"], ["batch_overview", "Overview"]];
const $ = (id) => document.getElementById(id);
let es = null;
let lanes = {};
let live = null; // {sid, passcode} for the active live session; passcode is kept in memory only
const LIVE_APPS = ["app-001", "app-002", "app-003", "app-004", "app-005", "app-006"];

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function chipRow(steps) {
  const row = el("div", "chips"), chips = {};
  steps.forEach(([key, label], i) => {
    if (i) row.appendChild(el("span", "arrow", "›"));
    chips[key] = row.appendChild(el("span", "chip", label));
  });
  return [row, chips];
}

function makeLane(id) {
  const box = el("div", "lane");
  const head = box.appendChild(el("div", "lanehead"));
  head.appendChild(el("h3", "", id));
  const pill = head.appendChild(el("span", "pill hidden"));
  const [row, chips] = chipRow(STEPS.map((s) => [s, LABEL[s]]));
  box.appendChild(row);
  const meta = box.appendChild(el("div", "meta"));
  const attempt = meta.appendChild(el("span", "", "attempt 0"));
  const score = meta.appendChild(el("span", "badge hidden"));
  const note = meta.appendChild(el("span", "waiting hidden", "awaiting approval"));
  const flags = box.appendChild(el("ul", "flags"));
  const link = box.appendChild(el("div", "link hidden"));
  const ask = box.appendChild(el("div", "ask hidden"));
  $("lanes").appendChild(box);
  return { chips, pill, attempt, score, note, flags, link, ask };
}

function setChip(lane, node, state) {
  const c = lane && lane.chips[node];
  if (c) c.className = "chip " + state;
}

function reset(apps) {
  $("lanes").innerHTML = "";
  $("audit").innerHTML = "";
  $("auditcount").textContent = "0";
  lanes = {};
  apps.forEach((a) => (lanes[a] = makeLane(a)));
  const b = $("batch");
  b.innerHTML = "";
  b.classList.remove("hidden");
  const head = b.appendChild(el("div", "lanehead"));
  head.appendChild(el("h3", "", "batch"));
  const pill = head.appendChild(el("span", "pill hidden"));
  const [row, chips] = chipRow(BATCH);
  b.appendChild(row);
  const meta = b.appendChild(el("div", "meta"));
  const note = meta.appendChild(el("span", "waiting hidden", "awaiting approval"));
  const link = b.appendChild(el("div", "link hidden"));
  const ask = b.appendChild(el("div", "ask hidden"));
  lanes.batch = { chips, pill, note, link, ask };
}

function short(p) {
  const s = JSON.stringify(p || {});
  return s.length > 140 ? s.slice(0, 137) + "…" : s;
}

function addAudit(ev) {
  const tr = el("tr");
  const p = Object.assign({}, ev.payload);
  const kind = ev.type === "node" ? p.event : ev.type;
  delete p.event;
  [new Date().toLocaleTimeString(), ev.mission_id || "", ev.node || "", kind, short(p)].forEach((t, i) =>
    tr.appendChild(el("td", i === 4 ? "pl" : "", t)));
  $("audit").appendChild(tr);
  $("auditcount").textContent = $("audit").children.length;
}

function setPill(pill, text) {
  pill.textContent = text;
  pill.className = "pill " + text;
}

function onNode(ev) {
  const lane = lanes[ev.mission_id];
  if (!lane) return;
  const p = ev.payload || {};
  if (p.event === "enter") {
    Object.entries(lane.chips).forEach(([k, c]) => { if (c.classList.contains("active") && k !== ev.node) c.className = "chip done"; });
    setChip(lane, ev.node, "active");
    if (ev.node === "implement" && p.attempt) lane.attempt.textContent = "attempt " + p.attempt;
    return;
  }
  let state = "done";
  if (ev.node === "review") {
    lane.score.textContent = "score " + Number(p.score).toFixed(2);
    lane.score.classList.remove("hidden");
    if (!p.passed) state = "failed";
  }
  if (ev.node === "implement" && p.recommendation) setPill(lane.pill, p.recommendation);
  if (/approve/.test(ev.node)) {
    lane.note.classList.add("hidden");
    if (p.decision !== "approve") state = "failed";
    if (ev.mission_id === "batch") { lane.pill.textContent = p.decision === "approve" ? "approved" : "returned"; lane.pill.className = "pill " + (p.decision === "approve" ? "proceed" : "reject"); }
  }
  if (p.workspace_url) { lane.link.textContent = "workspace: …/" + p.workspace_url.split("/").slice(-2).join("/"); lane.link.title = p.workspace_url; lane.link.classList.remove("hidden"); }
  if (p.error) state = "failed";
  setChip(lane, ev.node, state);
}

function onDone(summary, label) {
  Object.entries(summary.missions || {}).forEach(([id, m]) => {
    const lane = lanes[id];
    if (!lane) return;
    if (m.recommendation) setPill(lane.pill, m.recommendation);
    if (m.score != null) { lane.score.textContent = "score " + m.score.toFixed(2); lane.score.classList.remove("hidden"); }
    if (m.attempts) lane.attempt.textContent = "attempt " + m.attempts;
    lane.flags.innerHTML = "";
    (m.flags || []).forEach((f) => {
      const li = lane.flags.appendChild(el("li", "", (f.code ? f.code + ": " : "") + (f.message || "")));
      (f.cites || []).forEach((c) =>
        li.appendChild(el("span", "cite", typeof c === "string" ? c : (c.doc_id || c.doc || JSON.stringify(c)))));
    });
    if (!(m.flags || []).length) lane.flags.appendChild(el("li", "", "No flags raised."));
    setAppResult(id, m);
  });
  setStatus((label || "Replay") + " finished · batch " + (summary.batch_status || "unknown"));
}

function setStatus(t, err) {
  $("status").textContent = t;
  $("status").className = "status" + (err ? " err" : "");
}

async function loadRuns() {
  const runs = await (await fetch("/api/runs")).json();
  const sel = $("run");
  sel.innerHTML = "";
  runs.forEach((r) => {
    const o = el("option", "", `${r.run_id} · ${r.apps.length} apps · ${r.model}`);
    o.value = r.run_id;
    o.dataset.apps = JSON.stringify(r.apps);
    sel.appendChild(o);
  });
  $("replay").disabled = !runs.length;
  if (!runs.length) setStatus("No recorded runs found.");
}

async function replay() {
  const opt = $("run").selectedOptions[0];
  if (!opt) return;
  if (es) es.close();
  reset(JSON.parse(opt.dataset.apps));
  $("replay").disabled = true;
  setStatus("Replaying " + opt.value + "…");
  const r = await fetch("/api/replay/" + encodeURIComponent(opt.value), { method: "POST" });
  if (!r.ok) { setStatus("Replay failed to start (" + r.status + ")", true); $("replay").disabled = false; return; }
  const { session_id } = await r.json();
  live = null;
  listen(session_id, "Replay");
}

function showProposal(ev) {
  const lane = lanes[ev.mission_id];
  if (!lane || !lane.ask) return;
  const p = ev.payload || {}, prop = p.proposal;
  lane.ask.innerHTML = "";
  lane.ask.classList.remove("hidden");
  if (prop && typeof prop === "object") {
    lane.ask.appendChild(el("div", "", "Proposal: " + (prop.recommendation || "?") +
      (p.score != null ? " · score " + Number(p.score).toFixed(2) : "")));
    const ul = lane.ask.appendChild(el("ul", "flags"));
    (prop.flags || []).forEach((f) => ul.appendChild(el("li", "", (f.code ? f.code + ": " : "") + (f.message || ""))));
    if (!(prop.flags || []).length) ul.appendChild(el("li", "", "No flags raised."));
  } else {
    lane.ask.appendChild(el("pre", "", String(prop || "")));
  }
  const btns = lane.ask.appendChild(el("div", "btns"));
  [["approve", "Approve"], ["reject", "Return"]].forEach(([d, label]) => {
    const b = btns.appendChild(el("button", "", label));
    b.type = "button";
    b.addEventListener("click", () => decide(ev.mission_id, d, lane));
  });
}

async function decide(missionId, decision, lane) {
  if (!live) return;
  lane.ask.querySelectorAll("button").forEach((b) => (b.disabled = true));
  const r = await fetch("/api/approve/" + encodeURIComponent(live.sid), {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Passcode": live.passcode },
    body: JSON.stringify({ mission_id: missionId, decision }),
  });
  if (r.ok) { lane.ask.classList.add("hidden"); lane.ask.innerHTML = ""; }
  else { setStatus("Approval failed (" + r.status + ")", true); lane.ask.querySelectorAll("button").forEach((b) => (b.disabled = false)); }
}

function listen(sessionId, label) {
  es = new EventSource("/api/stream/" + sessionId);
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    if (ev.type === "node" || ev.type === "audit") { addAudit(ev); if (ev.type === "node") onNode(ev); }
    else if (ev.type === "approval_needed") {
      addAudit(ev);
      const lane = lanes[ev.mission_id];
      if (lane) lane.note.classList.remove("hidden");
      if (live) showProposal(ev);
    } else if (ev.type === "done") { onDone(ev.payload, label); finish(); }
    else if (ev.type === "error") { addAudit(ev); setStatus("Error: " + ev.payload.message, true); finish(); }
  };
  es.onerror = () => { setStatus("Stream closed.", true); finish(); };
}

function liveSetup() {
  const fs = $("liveapps");
  LIVE_APPS.forEach((a, i) => {
    const lab = fs.appendChild(el("label", "chk"));
    const cb = lab.appendChild(el("input"));
    cb.type = "checkbox"; cb.value = a; cb.checked = i >= 1 && i <= 3;
    lab.appendChild(document.createTextNode(" " + a));
  });
  $("liveform").addEventListener("submit", async (e) => {
    e.preventDefault();
    const apps = [...fs.querySelectorAll("input:checked")].map((c) => c.value);
    const ls = $("livestatus");
    if (apps.length < 2 || apps.length > 3) { ls.textContent = "Pick 2–3 applications."; return; }
    const passcode = $("passcode").value;
    const r = await fetch("/api/live", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Passcode": passcode },
      body: JSON.stringify({ apps }),
    });
    const msg = { 401: "Wrong passcode.", 403: "Live mode disabled.", 409: "A live run is already active.",
      429: "Daily live limit reached." }[r.status];
    if (!r.ok) { ls.textContent = msg || "Could not start (" + r.status + ")."; return; }
    ls.textContent = "";
    const { session_id, run_id } = await r.json();
    if (es) es.close();
    live = { sid: session_id, passcode };
    reset(apps);
    $("replay").disabled = true;
    $("livestart").disabled = true;
    setStatus("Live run " + run_id + "… approve proposals as they appear.");
    listen(session_id, "Live run");
  });
}

function finish() {
  if (es) { es.close(); es = null; }
  $("replay").disabled = false;
  $("livestart").disabled = false;
  document.querySelectorAll(".ask button").forEach((b) => (b.disabled = true));
}

// ---- applications list ----
let appRows = {};
const chf = (n) => "CHF " + Number(n).toLocaleString("de-CH");

function stat(box, value, label) {
  const d = box.appendChild(el("div", "stat"));
  d.appendChild(el("b", "", value));
  d.appendChild(el("span", "", label));
}

async function toggleDetail(id, row) {
  const open = row.nextSibling && row.nextSibling.classList && row.nextSibling.classList.contains("detail");
  if (open) { row.nextSibling.remove(); return; }
  const det = el("div", "arow detail");
  row.after(det);
  const r = await fetch("/api/applications/" + encodeURIComponent(id));
  if (!r.ok) { det.textContent = "Could not load documents."; return; }
  const a = await r.json();
  Object.entries(a.documents).forEach(([name, text]) => {
    const b = det.appendChild(el("div", "docbox"));
    b.appendChild(el("h4", "", name.replace(/_/g, " ")));
    b.appendChild(el("pre", "", text));
  });
  a.missing.forEach((m) => {
    const b = det.appendChild(el("div", "docbox"));
    b.appendChild(el("h4", "", m.replace(/_/g, " ")));
    b.appendChild(el("pre", "", "Not provided."));
  });
}

async function loadApplications() {
  const apps = await (await fetch("/api/applications")).json();
  const stats = $("appstats");
  stats.innerHTML = "";
  stat(stats, String(apps.length), "applications");
  stat(stats, chf(apps.reduce((s, a) => s + a.amount_chf, 0)), "total requested");
  stat(stats, String(apps.filter((a) => a.dti > 0.4).length), "above 40% debt-to-income");
  stat(stats, String(apps.filter((a) => a.missing.length).length), "with missing documents");
  const list = $("applist");
  apps.forEach((a) => {
    const row = el("div", "arow item");
    row.setAttribute("role", "row");
    row.tabIndex = 0;
    row.appendChild(el("span", "aid", a.id));
    const who = row.appendChild(el("span", "who", a.applicant));
    who.appendChild(el("small", "", "fictional applicant"));
    const amt = row.appendChild(el("span", "num", chf(a.amount_chf))); amt.dataset.l = "Amount";
    const term = row.appendChild(el("span", "num", a.term_months + " mo")); term.dataset.l = "Term";
    const inc = row.appendChild(el("span", "num", chf(a.monthly_income_chf))); inc.dataset.l = "Income";
    const dti = row.appendChild(el("span", "dti"));
    const bar = dti.appendChild(el("span", "bar" + (a.dti > 0.4 ? " high" : "")));
    const fill = bar.appendChild(el("i"));
    fill.style.width = Math.min(100, Math.round((a.dti || 0) * 100)) + "%";
    dti.appendChild(el("span", "", a.dti == null ? "–" : Math.round(a.dti * 100) + "%"));
    const docs = row.appendChild(el("span", "docs"));
    a.documents.forEach((d) => docs.appendChild(el("span", "doc", d.replace(/_/g, " "))));
    a.missing.forEach((d) => docs.appendChild(el("span", "doc miss", d.replace(/_/g, " "))));
    const res = row.appendChild(el("span", "res", "not run yet"));
    row.addEventListener("click", () => toggleDetail(a.id, row));
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleDetail(a.id, row); } });
    list.appendChild(row);
    appRows[a.id] = { row, res };
  });
  markRun();
}

function markRun() {
  const opt = $("run").selectedOptions[0];
  const ids = opt ? JSON.parse(opt.dataset.apps) : [];
  Object.entries(appRows).forEach(([id, r]) => r.row.classList.toggle("inrun", ids.includes(id)));
}

function setAppResult(id, m) {
  const r = appRows[id];
  if (!r) return;
  r.res.innerHTML = "";
  if (m.recommendation) { const p = r.res.appendChild(el("span")); setPill(p, m.recommendation); }
  if (m.score != null) r.res.appendChild(el("span", "badge", "score " + Number(m.score).toFixed(2)));
  if (!m.recommendation) r.res.appendChild(el("span", "", m.status || "–"));
}

$("run").addEventListener("change", markRun);
$("replay").addEventListener("click", replay);
liveSetup();
loadRuns().then(loadApplications);
