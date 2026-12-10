"use strict";
const STEPS = ["plan", "implement", "review", "approve", "overview"];
const LABEL = { plan: "Plan", implement: "Implement", review: "Review", approve: "Approve", overview: "Overview" };
const BATCH = [["start", "Start"], ["batch_approve", "Approve batch"], ["batch_overview", "Overview"]];
const $ = (id) => document.getElementById(id);
let es = null;
let lanes = {};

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
  $("lanes").appendChild(box);
  return { chips, pill, attempt, score, note, flags, link };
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
  lanes.batch = { chips, pill, note, link };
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

function onDone(summary) {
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
  });
  setStatus("Replay finished · batch " + (summary.batch_status || "unknown"));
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
  es = new EventSource("/api/stream/" + session_id);
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    if (ev.type === "node" || ev.type === "audit") { addAudit(ev); if (ev.type === "node") onNode(ev); }
    else if (ev.type === "approval_needed") {
      addAudit(ev);
      const lane = lanes[ev.mission_id];
      if (lane) lane.note.classList.remove("hidden");
    } else if (ev.type === "done") { onDone(ev.payload); finish(); }
    else if (ev.type === "error") { addAudit(ev); setStatus("Error: " + ev.payload.message, true); finish(); }
  };
  es.onerror = () => { setStatus("Stream closed.", true); finish(); };
}

function finish() {
  if (es) { es.close(); es = null; }
  $("replay").disabled = false;
}

$("replay").addEventListener("click", replay);
loadRuns();
