/* Agentic Skill Demo UI */
const $ = (id) => document.getElementById(id);
const state = { mode: "brownfield", profile: "lean", config: null,
  runId: null, arms: { baseline: armState(), skilled: armState() },
  pollTimer: null };

function armState() {
  return { tools: 0, files: new Set(), tokens: {}, startT: null,
    toolsById: {}, paused: false };
}

function esc(s) {
  return String(s ?? "").replace(/[&<>]/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
}

/* ---------------- config / setup ---------------- */
async function init() {
  const cfg = await (await fetch("/api/config")).json();
  state.config = cfg;
  $("model-badge").textContent = "model: " + cfg.model;
  setPill("pill-devin", !!cfg.devin_exe, "Devin CLI");
  setPill("pill-ide", cfg.ide_login_ok, "IDE login");
  setPill("pill-venv", cfg.example_tests_ok, "CommonCare venv");
  if (cfg.global_skill_leak && cfg.global_skill_leak.length) {
    const w = $("leak-warning");
    w.classList.remove("hidden");
    w.textContent = "⚠ Global skills leak into BOTH arms: " +
      cfg.global_skill_leak.join(", ");
  }
  const ig = cfg.example_integrity;
  if (ig && !ig.ok) {
    const b = $("integrity-banner");
    b.classList.remove("hidden");
    b.innerHTML = "⚠ <b>example/CommonCare has drifted.</b> changed: " +
      esc((ig.changed || []).join(", ") || "none") + " · added: " +
      esc((ig.added || []).join(", ") || "none") + " · missing: " +
      esc((ig.missing || []).join(", ") || "none") +
      "<br>Restore with: <code>git checkout -- example/CommonCare</code>";
  }
  bindToggles();
  renderPresets();
  renderSkillList();
  renderFairness(cfg);
  loadRunList();
  $("run-btn").onclick = startRun;
  $("copy-summary").onclick = copySummary;
  $("reload-previews").onclick = () => { loadPreviews(state.runId, true); };
  setInterval(tickStatus, 1000);
}

function renderFairness(cfg) {
  const ig = cfg.example_integrity || {};
  const items = [
    [ig.ok, ig.ok ? `CommonCare pristine (${"verified"})` :
      "CommonCare DRIFTED — restore before brownfield runs"],
    [true, "fresh copy per arm (runs/<id>/<arm>/)"],
    [true, "per-arm venv (pip installs stay isolated)"],
    [true, "same model + same instant for both arms"],
    [!(cfg.global_skill_leak || []).length,
      (cfg.global_skill_leak || []).length ?
        `global skill leak: ${cfg.global_skill_leak.length} dir(s)` :
        "no global skill leak"],
  ];
  $("fairness").innerHTML = "<b>Fair-comparison checklist</b><br>" +
    items.map(([ok, t]) =>
      `<span class="${ok ? "ok" : "no"}">${ok ? "✓" : "⚠"}</span> ${t}`)
      .join("<br>");
}

function setPill(id, ok, label) {
  const el = $(id);
  el.textContent = label + (ok ? " ✓" : " ✗");
  el.classList.add(ok ? "ok" : "bad");
}

function bindToggles() {
  for (const b of document.querySelectorAll("#mode-toggle button"))
    b.onclick = () => {
      state.mode = b.dataset.mode;
      document.querySelectorAll("#mode-toggle button").forEach(x =>
        x.classList.toggle("active", x === b));
      renderPresets(); renderSkillList();
    };
  for (const b of document.querySelectorAll("#profile-toggle button"))
    b.onclick = () => {
      state.profile = b.dataset.profile;
      document.querySelectorAll("#profile-toggle button").forEach(x =>
        x.classList.toggle("active", x === b));
      renderSkillList();
    };
}

function renderPresets() {
  const box = $("presets");
  box.innerHTML = "";
  for (const p of (state.config.presets[state.mode] || [])) {
    const b = document.createElement("button");
    b.textContent = p.title;
    b.onclick = () => { $("prompt").value = p.prompt; };
    box.appendChild(b);
  }
}

function renderSkillList() {
  const list = (state.config.profiles[state.mode] || {})[state.profile] || [];
  $("skill-count").textContent = list.length;
  $("skill-list").innerHTML = list.map(s =>
    `<li><b>${esc(s.id)}</b> — ${esc((s.description || "").slice(0, 80))}</li>`
  ).join("");
  $("skilled-n").textContent = list.length + " skills";
}

async function loadRunList() {
  const runs = await (await fetch("/api/runs")).json();
  const sel = $("past-runs");
  sel.innerHTML = '<option value="">Load past run…</option>';
  for (const r of runs) {
    const o = document.createElement("option");
    o.value = r.id;
    o.textContent = `${r.id} · ${r.mode}/${r.profile} · ${r.status} · ${r.prompt}`;
    sel.appendChild(o);
  }
  sel.onchange = () => { if (sel.value) attachRun(sel.value, false); };
}

/* ---------------- run lifecycle ---------------- */
async function startRun() {
  const prompt = $("prompt").value.trim();
  if (!prompt) return alert("Enter a prompt first.");
  $("run-btn").disabled = true;
  resetUI();
  let res = await fetch("/api/runs", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode: state.mode, profile: state.profile,
      prompt })
  }).then(async r => ({ code: r.status, body: await r.json() }));
  if (res.body.error) {
    alert((res.code === 409 ? "Integrity check failed\n\n" : "") +
      res.body.error);
    $("run-btn").disabled = false; return;
  }
  attachRun(res.body.id, true);
}

function resetUI() {
  state.arms = { baseline: armState(), skilled: armState() };
  for (const a of ["baseline", "skilled"]) {
    $("tx-" + a).innerHTML = "";
    $("status-" + a).textContent = "waiting…";
  }
  $("results").classList.add("hidden");
  $("live").classList.remove("hidden");
}

function attachRun(id, live) {
  state.runId = id;
  resetUI();
  if (live) streamEvents(id);
  pollRun(id);
}

function streamEvents(id) {
  const es = new EventSource(`/api/runs/${id}/events`);
  es.onmessage = (ev) => {
    const e = JSON.parse(ev.data);
    handleEvent(e.arm, e.update, e.phase);
  };
  es.addEventListener("done", () => { es.close(); pollRun(id); });
  es.onerror = () => { /* server closed */ };
}

async function pollRun(id) {
  clearTimeout(state.pollTimer);
  const run = await (await fetch(`/api/runs/${id}`)).json();
  if (run.error) return;
  for (const a of ["baseline", "skilled"])
    renderStatus(a, run.arms[a]);
  if (run.status === "done" || run.status === "error") {
    $("run-btn").disabled = false;
    renderResults(run);
    loadRunList();
  } else {
    state.pollTimer = setTimeout(() => pollRun(id), 3000);
  }
}

/* ---------------- live transcript ---------------- */
const KIND_ICON = { read: "📄", edit: "✏️", execute: "⚙️", search: "🔍",
  think: "💭", other: "🔧" };

function primingBody(arm) {
  const tx = $("tx-" + arm);
  let det = tx.querySelector("details.priming");
  if (!det) {
    det = document.createElement("details");
    det.className = "priming";
    det.innerHTML = "<summary>Priming (not measured)</summary>" +
      "<div class='priming-body'></div>";
    tx.prepend(det);
  }
  return det.querySelector(".priming-body");
}

function handleEvent(arm, u, phase) {
  if (!u) return;
  const a = state.arms[arm];
  const priming = phase === "priming";
  if (!priming && !a.startT) a.startT = Date.now(); // clock starts at measured
  const tx = priming ? primingBody(arm) : $("tx-" + arm);
  const kind = u.sessionUpdate;
  if (kind === "agent_message_chunk" && u.content?.type === "text") {
    appendText(tx, u.content.text, "msg");
  } else if (kind === "agent_thought_chunk" && u.content?.type === "text") {
    appendText(tx, u.content.text, "thought");
  } else if (kind === "tool_call") {
    a.tools++;
    const id = u.toolCallId;
    const div = document.createElement("div");
    div.className = "tool-row";
    const icon = KIND_ICON[(u.kind || "other")] || KIND_ICON.other;
    div.innerHTML = `<span class="k">${icon}</span><span>${esc(u.title || u.kind || "tool")}</span><span class="st-pending">…</span>`;
    tx.appendChild(div);
    a.toolsById[id] = div.lastElementChild;
    for (const c of u.content || [])
      if (c.path) a.files.add(c.path);
    if (u.rawInput?.file_path) a.files.add(u.rawInput.file_path);
  } else if (kind === "tool_call_update") {
    const el = a.toolsById[u.toolCallId];
    if (el) {
      el.className = "st-" + (u.status || "");
      el.textContent = u.status === "completed" ? "✓" :
        u.status === "failed" ? "✗" : u.status || "…";
    }
  } else if (kind === "usage_update") {
    const m = u._meta || {};
    a.tokens = { input: m["cognition.ai/inputTokens"],
      output: m["cognition.ai/outputTokens"],
      cached: m["cognition.ai/cachedReadTokens"] };
  }
  if (!a.paused) tx.scrollTop = tx.scrollHeight;
}

function appendText(tx, text, cls) {
  let last = tx.lastElementChild;
  if (!last || !last.classList.contains(cls)) {
    last = document.createElement("div");
    last.className = cls;
    tx.appendChild(last);
  }
  last.textContent += text;
}

function tickStatus() {
  if (!state.runId) return;
  for (const a of ["baseline", "skilled"]) {
    const s = state.arms[a];
    if (!s.startT) continue;
    const el = $("status-" + a);
    if (el.dataset.done) continue;
    const secs = ((Date.now() - s.startT) / 1000).toFixed(0);
    const t = s.tokens;
    el.textContent = `${secs}s · ${s.tools} tool calls · ` +
      `in ${t.input ?? "?"} / out ${t.output ?? "?"} / cached ${t.cached ?? "?"} tok · ` +
      `${s.files.size} files touched`;
  }
}

function renderStatus(arm, st) {
  const el = $("status-" + arm);
  if (st.status === "done" || st.status === "error") {
    el.dataset.done = "1";
    const m = st.metrics || {};
    el.textContent = `${st.status}${st.error ? ": " + st.error : ""} · ` +
      `${m.wall_seconds ?? "?"}s · ${m.tokens?.total ?? "?"} total tok · ` +
      `$${m.cost_usd?.value?.toFixed(4) ?? "?"} · ` +
      `${m.diff?.files_changed ?? "?"} files changed`;
  }
}

/* ---------------- results ---------------- */
const HEADLINE = [
  ["tokens.input", "Input tokens", "na"],
  ["tokens.output", "Output tokens", "lower"],
  ["tokens.cached_read", "Cached tokens", "na"],
  ["tokens.total", "Total tokens", "lower"],
  ["cost_usd.value", "Cost USD", "lower"],
  ["wall_seconds", "Wall time (s)", "lower"],
  ["activity.tool_calls_total", "Tool calls", "na"],
  ["diff.lines_added", "Lines +", "lower"],
  ["diff.lines_removed", "Lines −", "lower"],
  ["diff.chars_added", "Chars +", "lower"],
  ["diff.files_changed", "Files changed", "na"],
  ["activity.message_words", "Prose words", "lower"],
];

const HONEST_NOTE = "How to read this honestly: skills cost input tokens — " +
  "the skilled arm reads each relevant SKILL.md before working (see " +
  "'skills consulted'). What they save is output tokens, code volume, and " +
  "prose. On brownfield tasks the interesting numbers are tests " +
  "passed/failed, files changed (did it touch orthogonal code?) and new " +
  "test functions. Both arms run the same model at the same moment on " +
  "identical fresh copies — the only variable is the skills.";

function leaf(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
}

async function renderResults(run) {
  $("results").classList.remove("hidden");
  const cmp = run.compare || {};
  const b = run.arms.baseline.metrics || {};
  const s = run.arms.skilled.metrics || {};
  const consS = s.activity?.skills_consulted || [];
  const nInstalled = (run.arms.skilled.skills_installed || []).length;

  // run meta: model label, start time, workspace paths (click to copy)
  const model = s.agent?.model_label || b.agent?.model_label || run.model;
  $("run-meta").innerHTML =
    `<b>${esc(run.id)}</b> · ${esc(run.mode)}/${esc(run.profile)} · ` +
    `model <b>${esc(model)}</b> · started ${esc(run.created_at)}<br>` +
    ["baseline", "skilled"].map(a =>
      `${a}: <code title="click to copy" onclick="navigator.clipboard.writeText(this.textContent)">${esc(run.arms[a].workspace || "")}</code>`
    ).join(" · ");
  $("honest-note").textContent = HONEST_NOTE;

  // highlight consulted skills in the skilled column header
  if (consS.length)
    $("skilled-n").innerHTML = `${nInstalled} skills · ` +
      consS.map(x => `<span class="consulted">${esc(x)}</span>`).join(" ") +
      " consulted";

  // headline scorecards
  const cards = [...HEADLINE];
  if (run.mode === "brownfield") {
    cards.push(["tests.passed", "Tests passed", "higher"],
               ["tests.failed", "Tests failed", "lower"],
               ["tests.new_test_functions", "New tests", "higher"]);
  } else {
    cards.push(["greenfield.uses_canvas", "Canvas", "na"],
               ["greenfield.size_bytes", "index.html bytes", "na"],
               ["greenfield.external_deps", "External deps", "lower"]);
  }
  // skills consulted card
  cards.push(["__consulted__", "Skills consulted", "na"]);

  $("scorecards").innerHTML = cards.map(([path, label, dir]) => {
    if (path === "__consulted__") {
      return `<div class="card"><div class="label">Skills consulted</div>` +
        `<div class="vals">— <span style="color:var(--dim)">→</span> ` +
        `<span class="consulted">${consS.length} of ${nInstalled} installed</span></div>` +
        `<div class="delta neutral">${esc(consS.join(", "))}</div></div>`;
    }
    const c = cmp[path];
    if (!c) {
      const bv = leaf(b, path), sv = leaf(s, path);
      if (bv == null && sv == null) return "";
      return card(label, bv, sv, null, dir);
    }
    return card(label, c.baseline, c.skilled, c.delta, dir);
  }).join("");

  // priming row (excluded from the measured numbers above)
  const prim = ["baseline", "skilled"].map(a => {
    const p = (run.arms[a].metrics || {}).priming;
    if (!p) return `${a}: —`;
    const t = p.tokens || {};
    return `${a}: ${(p.skills_activated || []).join("+") || "neutral"} — ` +
      `${t.total ?? "?"} tok (in ${t.input ?? "?"}/out ${t.output ?? "?"}), ` +
      `$${p.cost_usd == null ? "?" : p.cost_usd.toFixed(4)}, ` +
      `${p.seconds ?? "?"}s`;
  }).join(" &nbsp;·&nbsp; ");
  $("priming-row")?.remove();
  $("scorecards").insertAdjacentHTML("afterend",
    `<div id="priming-row" class="note" style="border-left-color:var(--dim)">` +
    `<b>Priming (excluded from the numbers above):</b> ${prim}</div>`);

  // full compare table
  let rows = "<tr><th>metric</th><th>baseline</th><th>skilled</th><th>Δ</th><th>%</th></tr>";
  for (const [k, c] of Object.entries(cmp))
    rows += `<tr><td>${esc(k)}</td><td>${fmt(c.baseline)}</td>` +
      `<td>${fmt(c.skilled)}</td><td>${fmt(c.delta)}</td>` +
      `<td>${c.pct == null ? "—" : c.pct.toFixed(1) + "%"}</td></tr>`;
  $("compare-table").innerHTML = rows;

  renderFinal("baseline", run.id);
  renderFinal("skilled", run.id);
  renderTests("baseline", run.id);
  renderTests("skilled", run.id);
  await loadExplorer(run);
  if (run.mode === "greenfield") {
    $("greenfield-previews").classList.remove("hidden");
    loadPreviews(run.id);
    renderChecks("baseline", b.greenfield || {});
    renderChecks("skilled", s.greenfield || {});
  } else {
    $("greenfield-previews").classList.add("hidden");
  }
}

/* ---------------- changes explorer ---------------- */
const exp = { diffs: {}, files: [], sel: null, tab: "diff", runId: null };

async function loadExplorer(run) {
  exp.runId = run.id;
  for (const arm of ["baseline", "skilled"]) {
    exp.diffs[arm] = await fetch(`/api/runs/${run.id}/${arm}/diff.json`)
      .then(r => r.ok ? r.json() : []);
  }
  const map = {};
  for (const arm of ["baseline", "skilled"])
    for (const f of exp.diffs[arm]) {
      const e = map[f.path] ||= { path: f.path, scaffold: f.scaffold };
      e[arm] = f;
      const pf = (run.arms[arm].metrics?.diff?.files || {})[f.path];
      if (pf) { e[arm].added = pf.added; e[arm].removed = pf.removed; }
    }
  exp.files = Object.values(map).sort((x, y) => x.path.localeCompare(y.path));
  const sc = exp.files.filter(f => f.scaffold);
  $("scaffold-list").innerHTML = sc.map(f =>
    `<div class="frow" onclick="selectFile('${esc(f.path)}')">` +
    `<span class="nm">${esc(f.path)}</span></div>`).join("") || "(none)";
  renderTree();
  const first = exp.files.find(f => !f.scaffold);
  if (first) selectFile(first.path);
}

function renderTree() {
  const q = ($("file-filter").value || "").toLowerCase();
  const onlyOne = $("tree-mode").checked;
  const list = exp.files.filter(f => !f.scaffold &&
    (!q || f.path.toLowerCase().includes(q)) &&
    (!onlyOne || (f.baseline ? !f.skilled : !!f.skilled)));
  $("tree-list").innerHTML = list.map(f => {
    const chip = (arm, label) => {
      const d = f[arm];
      const on = !!d;
      const txt = on ? `${label} <span class="a">+${d.added ?? "?"}</span>` +
        `<span class="d">−${d.removed ?? "?"}</span>` : label;
      return `<span class="chip ${on ? "on" : "off"}">${txt}</span>`;
    };
    return `<div class="frow ${f.path === exp.sel ? "sel" : ""}" ` +
      `onclick="selectFile('${esc(f.path)}')">` +
      `<span class="nm">${esc(f.path)}</span><span>${chip("baseline","B")}${chip("skilled","S")}</span></div>`;
  }).join("") || "(no files)";
}

function selectFile(path) {
  exp.sel = path;
  $("file-name").textContent = path;
  renderTree();
  renderFileView();
}

function setTab(t) {
  exp.tab = t;
  document.querySelectorAll("#file-tabs button").forEach(b =>
    b.classList.toggle("active", b.dataset.tab === t));
  renderFileView();
}

async function renderFileView() {
  const f = exp.files.find(x => x.path === exp.sel);
  if (!f) return;
  for (const arm of ["baseline", "skilled"]) {
    const el = $("fv-" + arm);
    const d = f[arm];
    if (exp.tab === "diff") {
      el.innerHTML = d ? renderHunks(d) :
        `<div style="padding:10px;color:var(--dim)">${arm} did not touch this file</div>`;
    } else {
      const which = exp.tab === "base" ? "base" : "after";
      const text = await fetch(
        `/api/runs/${exp.runId}/${arm}/file?path=${encodeURIComponent(exp.sel)}&which=${which}`)
        .then(r => r.ok ? r.text() : `(${which}: not present for ${arm})`);
      el.innerHTML = `<table>${esc(text).split("\n").map((l, i) =>
        `<tr><td class="no">${i + 1}</td><td>${l}</td></tr>`).join("")}</table>`;
    }
  }
}

function renderHunks(f) {
  return `<table>` + f.hunks.map(h =>
    `<tr class="hunk"><td class="no"></td><td>${esc(h.header)}</td></tr>` +
    h.lines.map(l =>
      `<tr class="${l.type === "+" ? "add" : l.type === "-" ? "del" : ""}">` +
      `<td class="no">${l.old_no ?? ""}</td><td class="no">${l.new_no ?? ""}</td>` +
      `<td>${esc(l.text)}</td></tr>`).join("")
  ).join("") + `</table>`;
}

let _syncing = false;
function synced(src, otherId) {
  if (!$("sync-scroll").checked || _syncing) return;
  _syncing = true;
  const o = $(otherId);
  o.scrollTop = src.scrollTop * (o.scrollHeight / Math.max(1, src.scrollHeight));
  o.scrollLeft = src.scrollLeft;
  _syncing = false;
}

/* ---------------- greenfield previews ---------------- */
const gfErrors = { baseline: 0, skilled: 0 };
window.addEventListener("message", (ev) => {
  if (ev.data?.type === "gf-error") {
    // find which iframe sent it
    for (const arm of ["baseline", "skilled"]) {
      if (ev.source === $(`pv-${arm}`).contentWindow) {
        gfErrors[arm]++;
        $(`err-${arm}`).textContent = `⚠ ${gfErrors[arm]} js error(s): ` +
          String(ev.data.message).slice(0, 80);
      }
    }
  }
});

function pvReload(arm) { gfErrors[arm] = 0; $("err-" + arm).textContent = "";
  $("pv-" + arm).src = `/preview/${state.runId}/${arm}?r=${Date.now()}`; }
function pvFull(arm) { $("pv-" + arm).classList.toggle("full"); }
function pvTab(arm) { window.open(`/preview/${state.runId}/${arm}`, "_blank"); }

function loadPreviews(runId) {
  for (const arm of ["baseline", "skilled"]) pvReload(arm);
}

function renderChecks(arm, g) {
  const ck = (ok, label) =>
    `<span class="${ok ? "ok" : "no"}">${ok ? "✓" : "✗"} ${label}</span>`;
  $("checks-" + arm).innerHTML = [
    ck(g.index_html_exists, "index.html exists"),
    ck(g.uses_canvas, "uses &lt;canvas&gt;"),
    ck(g.uses_raf, "animation loop (rAF)"),
    ck((g.external_deps ?? 1) === 0, "no external deps"),
    `<span>${g.size_bytes ?? "?"} bytes · ${g.line_count ?? "?"} lines · ` +
    `${g.inline_js_chars ?? "?"} js chars</span>`,
  ].join(" · ");
}

function card(label, bv, sv, delta, dir) {
  let d = "";
  if (delta != null && delta !== 0) {
    const better = dir === "lower" ? delta < 0 : dir === "higher" ? delta > 0 : null;
    const cls = better == null ? "neutral" : better ? "good" : "bad";
    d = `<div class="delta ${cls}">${delta > 0 ? "+" : ""}${fmt(delta)}</div>`;
  }
  return `<div class="card"><div class="label">${esc(label)}</div>` +
    `<div class="vals">${fmt(bv)} <span style="color:var(--dim)">→</span> ${fmt(sv)}</div>${d}</div>`;
}

function fmt(v) {
  if (v == null) return "—";
  if (typeof v === "number")
    return Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) :
      Number.isInteger(v) ? String(v) : v.toFixed(3);
  return esc(v);
}

async function renderFinal(arm, runId) {
  $("final-" + arm).textContent =
    await fetch(`/api/runs/${runId}/${arm}/final`)
      .then(r => r.ok ? r.text() : "(none)");
}

async function renderTests(arm, runId) {
  $("tests-" + arm).textContent =
    await fetch(`/api/runs/${runId}/${arm}/tests`)
      .then(r => r.ok ? r.text() : "(none)");
}

function copySummary() {
  const rows = [...document.querySelectorAll("#scorecards .card")].map(c => {
    const label = c.querySelector(".label").textContent;
    const vals = c.querySelector(".vals").textContent.trim().split("→");
    const delta = c.querySelector(".delta")?.textContent || "";
    return `| ${label} | ${vals[0]?.trim()} | ${vals[1]?.trim()} | ${delta} |`;
  });
  const md = "| Metric | Baseline | Skilled | Δ |\n|---|---|---|---|\n" +
    rows.join("\n");
  navigator.clipboard.writeText(md);
}

init();
