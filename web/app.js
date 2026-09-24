/* Agentic Skill Demo UI — N arms (baseline / lean / full / …) */
const $ = (id) => document.getElementById(id);
const state = { mode: "brownfield", config: null, runId: null,
  arms: {}, selArms: new Set(["baseline", "lean", "full", "thrifty"]),
  pollTimer: null };

const ARM_PREF = ["baseline", "lean", "full", "thrifty", "skilled"];
const ARM_LABEL = { baseline: "Nothing", lean: "Principled", full: "Explosive",
  thrifty: "Thrifty", skilled: "Skilled" };

function armState() {
  return { tools: 0, files: new Set(), startT: null, taskDoneAt: null,
    toolsById: {}, paused: false };
}

function armOrder(names) {
  return [...names].sort((a, b) => {
    const ia = ARM_PREF.indexOf(a), ib = ARM_PREF.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
}
const armNames = () => armOrder(Object.keys(state.arms));
const armLabel = (a) => ARM_LABEL[a] || a;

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
    w.textContent = "⚠ Global skills leak into ALL arms: " +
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
  renderArmPicker();
  renderFairness(cfg);
  loadModels();
  loadRunList();
  $("run-btn").onclick = startRun;
  $("copy-summary").onclick = copySummary;
  $("reload-previews").onclick = () => loadPreviews(state.runId, true);
  setInterval(tickStatus, 1000);
  // deep link ?run=<id>
  const q = new URLSearchParams(location.search).get("run");
  if (q) attachRun(q, true);
}

function renderFairness(cfg) {
  const ig = cfg.example_integrity || {};
  const items = [
    [ig.ok, ig.ok ? "CommonCare pristine (verified)" :
      "CommonCare DRIFTED — restore before brownfield runs"],
    [true, "fresh copy per arm (runs/<id>/<arm>/)"],
    [true, "per-arm venv (pip installs stay isolated)"],
    [true, "same model + same instant for all arms"],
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

/* ---------------- model picker ---------------- */
const isFreeModel = (m) => /^swe/i.test(m.value || "") || /^swe/i.test(m.name || "");
// family = name minus trailing tier/version tokens ("Claude Opus 5.5 Max
// Fast" -> "Claude Opus 5.5", "SWE-2 High" -> "SWE-2", "GPT-5.4 No Thinking"
// -> "GPT-5.4"); Fusion combos all group together.
const TIER_WORD = /^(high|low|medium|max|mini|xhigh|x-high|pro|plus|flash|fast|latest|turbo|none|minimal|thinking|priority|no|ultra|1m)$/i;
function modelFamily(m) {
  if (/^fusion/i.test(m.value || "") || /^fusion/i.test(m.name || ""))
    return "Fusion (model + SWE sidekick)";
  const w = String(m.name || m.value || "").trim().split(/\s+/);
  while (w.length > 1 &&
         (TIER_WORD.test(w[w.length - 1]) || /^v?\d[\d.]*$/.test(w[w.length - 1])))
    w.pop();
  return w.join(" ") || (m.name || m.value);
}

async function loadModels() {
  const sel = $("model-select");
  let data = null;
  try { data = await (await fetch("/api/models")).json(); } catch (e) {}
  const list = (data && data.models && data.models.length ? data.models
    : [{ value: "swe", name: "SWE (latest)" }]);
  const want = (data && data.currentValue) || (data && data.default) || "swe";
  const groups = {};
  for (const m of list) (groups[modelFamily(m)] ||= []).push(m);
  // free (SWE) families first, then alphabetical
  const fams = Object.keys(groups).sort((a, b) =>
    (groups[b].some(isFreeModel) - groups[a].some(isFreeModel)) ||
    a.localeCompare(b));
  sel.innerHTML = "";
  for (const fam of fams) {
    const g = document.createElement("optgroup");
    g.label = fam;
    for (const m of groups[fam]) {
      const o = document.createElement("option");
      o.value = m.value;
      o.textContent = m.name + (isFreeModel(m) ? "  · free" : "");
      if (m.value === want) o.selected = true;
      g.appendChild(o);
    }
    sel.appendChild(g);
  }
  if (!sel.value) sel.selectedIndex = 0;
  if (data && data.source !== "live")
    sel.title = "model list source: " + data.source;
  sel.onchange = updateFreeBadge;
  updateFreeBadge();
}

function updateFreeBadge() {
  const sel = $("model-select");
  const v = sel.value || "";
  $("model-free").classList.toggle("hidden", !/^swe/i.test(v));
  const name = sel.selectedOptions[0]?.textContent?.replace(/\s+· free$/, "");
  if (name) $("model-badge").textContent = "model: " + name;
}

function bindToggles() {
  for (const b of document.querySelectorAll("#mode-toggle button"))
    b.onclick = () => {
      state.mode = b.dataset.mode;
      document.querySelectorAll("#mode-toggle button").forEach(x =>
        x.classList.toggle("active", x === b));
      renderPresets(); renderArmPicker();
    };
}

/* Arm picker: checkbox per arm; baseline locked on. */
function renderArmPicker() {
  const box = $("arm-picker");
  const arms = (state.config && state.config.arms) ||
    { baseline: null, lean: "lean", full: "full", thrifty: "thrifty" };
  const profiles = (state.config.profiles || {})[state.mode] || {};
  box.innerHTML = armOrder(Object.keys(arms)).map(a => {
    const prof = arms[a];
    const list = prof ? (profiles[prof] || []) : [];
    const locked = a === "baseline";
    const checked = locked || state.selArms.has(a);
    return `<div class="arm-pick">` +
      `<label><input type="checkbox" data-arm="${a}" ` +
      `${locked ? "checked disabled" : checked ? "checked" : ""}>` +
      ` <b>${esc(armLabel(a))}</b> ` +
      `<small>${prof ? list.length + " skills" : "no skills"}</small></label>` +
      (list.length ?
        `<details><summary>skills</summary><ul class="skill-ul">` +
        list.map(s => `<li><b>${esc(s.id)}</b> — ` +
          `${esc((s.description || "").slice(0, 80))}</li>`).join("") +
        `</ul></details>` : "") +
      `</div>`;
  }).join("");
  box.querySelectorAll("input[type=checkbox]").forEach(cb =>
    cb.onchange = () => {
      if (cb.checked) state.selArms.add(cb.dataset.arm);
      else state.selArms.delete(cb.dataset.arm);
    });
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

async function loadRunList() {
  const runs = await (await fetch("/api/runs")).json();
  const sel = $("past-runs");
  sel.innerHTML = '<option value="">Load past run…</option>';
  for (const r of runs) {
    const o = document.createElement("option");
    o.value = r.id;
    const arms = (r.arms || []).join("+") || r.profile || "";
    o.textContent = `${r.id} · ${r.mode} ${arms} · ${r.status} · ${r.prompt}`;
    sel.appendChild(o);
  }
  sel.onchange = () => { if (sel.value) attachRun(sel.value, false); };
}

/* ---------------- run lifecycle ---------------- */
async function startRun() {
  const prompt = $("prompt").value.trim();
  if (!prompt) return alert("Enter a prompt first.");
  const arms = [...state.selArms];
  if (!arms.includes("baseline") || arms.length < 2)
    return alert("Need baseline plus at least one other arm.");
  $("run-btn").disabled = true;
  $("model-select").disabled = true;
  resetUI();
  let res = await fetch("/api/runs", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode: state.mode, arms, prompt,
      model: $("model-select").value })
  }).then(async r => ({ code: r.status, body: await r.json() }));
  if (res.body.error) {
    alert((res.code === 409 ? "Integrity check failed\n\n" : "") +
      res.body.error);
    $("run-btn").disabled = false;
    $("model-select").disabled = false;
    return;
  }
  attachRun(res.body.id, true);
}

function resetUI() {
  state.arms = {};
  $("live-cols").innerHTML = "";
  $("results").classList.add("hidden");
  $("live").classList.remove("hidden");
}

/* Lazily create a live column for an arm (handles any arm name). */
function ensureArm(arm, profile, nSkills) {
  if (state.arms[arm]) return;
  state.arms[arm] = armState();
  const col = document.createElement("div");
  col.className = "col";
  col.id = "col-" + arm;
  const sub = profile == null ? "no skills" :
    `${nSkills ?? "?"} skills (${esc(profile)})`;
  col.innerHTML = `<h3>${esc(armLabel(arm))} ` +
    `<small id="sub-${arm}">${sub}</small></h3>` +
    `<div class="status-strip" id="status-${arm}">waiting…</div>` +
    `<div class="transcript" id="tx-${arm}"></div>`;
  // keep preferred order in the grid
  const cols = $("live-cols");
  const want = armOrder([...Object.keys(state.arms)]);
  const idx = want.indexOf(arm);
  const before = want.slice(idx + 1).map(a => $("col-" + a)).find(Boolean);
  cols.insertBefore(col, before || null);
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
    handleEvent(e.arm, e.update, e.phase, e.t);
  };
  es.addEventListener("done", () => { es.close(); pollRun(id); });
  es.onerror = () => { /* server closed */ };
}

async function pollRun(id) {
  clearTimeout(state.pollTimer);
  const run = await (await fetch(`/api/runs/${id}`)).json();
  if (run.error) return;
  for (const [a, st] of Object.entries(run.arms)) {
    ensureArm(a, st.profile, (st.skills_installed || []).length);
    renderStatus(a, st);
  }
  if (run.status === "done" || run.status === "error") {
    $("run-btn").disabled = false;
    $("model-select").disabled = false;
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

function handleEvent(arm, u, phase, eventTime) {
  if (!u) return;
  if (!state.arms[arm]) ensureArm(arm);
  const a = state.arms[arm];
  if (phase === "measured" && u.method === "_cognition.ai/agent_stopped")
    a.taskDoneAt = eventTime ? eventTime * 1000 : Date.now();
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
  for (const a of armNames()) {
    const s = state.arms[a];
    const el = $("status-" + a);
    if (!s || !s.startT || !el || el.dataset.done) continue;
    const secs = (((s.taskDoneAt || Date.now()) - s.startT) / 1000).toFixed(0);
    el.textContent = `${secs}s · ${s.tools} tool calls · ` +
      `${s.files.size} files touched` +
      (s.taskDoneAt ? " · task finished; comparison processing" :
        " · tokens available after completion");
  }
}

function renderStatus(arm, st) {
  const el = $("status-" + arm);
  if (!el) return;
  if (st.status === "done" || st.status === "error") {
    el.dataset.done = "1";
    const m = st.metrics || {};
    el.textContent = `${st.status}${st.error ? ": " + st.error : ""} · ` +
      `${m.wall_seconds ?? "?"}s · ${val(m, "tokens.total") ?? "—"} total tok · ` +
      `$${fmt(m.cost_usd?.value)} · ` +
      `${m.diff?.files_changed ?? "?"} files changed`;
    if (st.status === "error" && st.error) {
      const tx = $("tx-" + arm);
      if (tx && !tx.querySelector(".arm-error")) {
        const d = document.createElement("div");
        d.className = "arm-error";
        d.textContent = "⚠ " + st.error;
        tx.appendChild(d);
      }
    }
  }
}

/* ---------------- results ---------------- */
const HEADLINE = [
  ["tokens.input", "Input tokens (incl. cache)", "na"],
  ["tokens.input_uncached", "Input tokens (non-cached)", "lower"],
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

const BREAKDOWN = [
  ["Tokens", [
    ["tokens.input", "Input tokens (incl. cache)", "na"],
    ["tokens.input_uncached", "Input tokens (non-cached)", "lower"],
    ["tokens.output", "Output tokens", "lower"],
    ["tokens.cached_read", "Cached (input) tokens", "na"],
    ["tokens.total", "Total tokens", "lower"]]],
  ["Cost", [["cost_usd.value", "Cost (USD)", "lower"]]],
  ["Time", [
    ["wall_seconds", "Measured wall time (s)", "lower"],
    ["agent.ttft_ms", "Time to first token (ms)", "lower"],
    ["agent.total_time_ms", "Provider total time (ms)", "lower"],
    ["agent.tokens_per_sec", "Tokens/sec", "na"]]],
  ["Activity", [
    ["activity.tool_calls_total", "Tool calls (total)", "na"],
    ["activity.tool_calls_by_kind.read", "· read", "na"],
    ["activity.tool_calls_by_kind.edit", "· edit/write", "na"],
    ["activity.tool_calls_by_kind.execute", "· execute", "na"],
    ["activity.tool_calls_by_kind.search", "· search", "na"],
    ["activity.tool_calls_by_kind.skill", "· skill invocations", "na"],
    ["activity.skills_consulted_count", "Skills consulted", "na"],
    ["activity.message_chars", "Agent message chars", "lower"],
    ["activity.message_words", "Prose words", "lower"],
    ["activity.thought_chars", "Thought chars", "lower"],
    ["activity.updates", "Session updates", "na"]]],
  ["Code changes", [
    ["diff.files_changed", "Files changed", "na"],
    ["diff.new_files", "New files", "na"],
    ["diff.deleted_files", "Deleted files", "na"],
    ["diff.lines_added", "Lines added", "lower"],
    ["diff.lines_removed", "Lines removed", "lower"],
    ["__net_lines__", "Lines net", "lower"],
    ["diff.chars_added", "Chars added", "lower"],
    ["diff.chars_removed", "Chars removed", "lower"],
    ["__net_chars__", "Chars net", "lower"]]],
  ["Quality", []],   // filled per mode
  ["Priming (excluded)", [
    ["priming.tokens.total", "Priming total tokens", "na"],
    ["priming.tokens.input", "· input", "na"],
    ["priming.tokens.output", "· output", "na"],
    ["priming.cost_usd", "Priming cost (USD)", "na"],
    ["priming.seconds", "Priming seconds", "na"]]],
];

const HONEST_NOTE = "Tokens are summed per model request from /session-stats, " +
  "excluding priming and stats follow-ups; input includes cached reads. " +
  "Totals are input (uncached + cached) plus output. A dash means verified " +
  "per-request data was unavailable (including old runs); live tokens are " +
  "hidden because usage updates describe individual requests, not totals. " +
  "Compare quality and passing tests alongside token usage; skills can " +
  "increase context size without improving results.";

function leaf(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
}
function val(m, path) {
  if (path === "__net_lines__")
    return (leaf(m, "diff.lines_added") ?? 0) -
           (leaf(m, "diff.lines_removed") ?? 0);
  if (path === "__net_chars__")
    return (leaf(m, "diff.chars_added") ?? 0) -
           (leaf(m, "diff.chars_removed") ?? 0);
  if (path.startsWith("tokens.") && m.tokens?.source !== "session_stats")
    return null;
  if (path.startsWith("priming.tokens.") &&
      m.priming?.tokens?.source !== "session_stats") return null;
  return leaf(m, path);
}

function fmt(v) {
  if (v == null) return "—";
  if (typeof v === "number")
    return Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) :
      Number.isInteger(v) ? String(v) : v.toFixed(3);
  return esc(v);
}
function fmtMoney(v) { return v == null ? "—" : "$" + v.toFixed(4); }

/* one row per metric, one column per arm, delta/% vs baseline.
   Bool/text values render as-is with no delta. "__file__:<path>" rows show
   each arm's own +/- for that file (from the un-flattened diff.files dict —
   filenames contain dots, so leaf() paths can't reach them). */
const disp = (x) => typeof x === "boolean" ? (x ? "✓" : "✗") : fmt(x);
function cmpRow(path, label, dir, arms, mets) {
  if (path.startsWith("__file__:")) {
    const fn = path.slice("__file__:".length);
    const cells = arms.map(a => {
      const pf = (mets[a].diff?.files || {})[fn];
      return pf ? `<td><span class="a">+${fmt(pf.added ?? 0)}</span> ` +
        `<span class="d">−${fmt(pf.removed ?? 0)}</span></td>` :
        `<td><span class="delta neutral">—</span></td>`;
    });
    return `<tr><td title="${esc(fn)}">${esc(label)}</td>${cells.join("")}</tr>`;
  }
  const bv = val(mets.baseline || {}, path);
  const cells = arms.map(a => {
    const v = val(mets[a] || {}, path);
    if (a === "baseline") return `<td>${disp(v)}</td>`;
    if (v == null || bv == null)
      return `<td>${disp(v)}<div class="delta neutral">—</div></td>`;
    if (typeof v !== "number" || typeof bv !== "number")
      return `<td>${disp(v)}<div class="delta neutral">—</div></td>`;
    const d = v - bv;
    const pct = bv ? (d / Math.abs(bv) * 100) : null;
    const better = dir === "lower" ? d < 0 : dir === "higher" ? d > 0 : null;
    const cls = better == null ? "neutral" : better ? "good" : "bad";
    return `<td>${disp(v)}<div class="delta ${cls}">` +
      `${d > 0 ? "+" : ""}${fmt(d)}` +
      `${pct == null ? "" : " (" + pct.toFixed(1) + "%)"}</div></td>`;
  });
  return `<tr><td title="${esc(path)}">${esc(label)}</td>${cells.join("")}</tr>`;
}

function cmpTable(arms, mets, rows) {
  return `<table class="cmp"><tr><th>metric</th>` +
    arms.map(a => `<th>${esc(armLabel(a))}</th>`).join("") + `</tr>` +
    rows.map(([p, l, d]) => cmpRow(p, l, d, arms, mets)).join("") +
    `</table>`;
}

function trySection(id, fn) {
  try { fn(); } catch (e) {
    const el = document.createElement("div");
    el.className = "section-failed";
    el.textContent = `section failed: ${e.message}`;
    $(id)?.appendChild(el);
  }
}

async function renderResults(run) {
  $("results").classList.remove("hidden");
  const arms = armOrder(Object.keys(run.arms));
  const mets = {};
  for (const a of arms) mets[a] = run.arms[a].metrics || {};

  trySection("results", () => {   // run meta
    const labels = arms.map(a => mets[a].agent?.model_label);
    const uniq = [...new Set(labels.filter(Boolean))];
    const model = uniq.length > 1 ?
      arms.map(a => `${a}=${mets[a].agent?.model_label || run.model}`)
        .join(", ") :
      uniq[0] || run.model;
    const prof = arms.map(a => `${a}${run.arms[a].profile ?
      "=" + run.arms[a].profile : ""}`).join(", ");
    $("run-meta").innerHTML =
      `<b>${esc(run.id)}</b> · ${esc(run.mode)} · ${esc(prof)} · ` +
      `model <b>${esc(model)}</b> · started ${esc(run.created_at)}<br>` +
      arms.map(a =>
        `${a}: <code title="click to copy" onclick="navigator.clipboard.writeText(this.textContent)">${esc(run.arms[a].workspace || "")}</code>`
      ).join(" · ");
    $("honest-note").textContent = HONEST_NOTE;
  });

  trySection("results", () => {   // headline table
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
    $("scorecards").innerHTML = cmpTable(arms, mets, cards);
    // skills consulted row (non-numeric)
    const cons = arms.map(a => {
      const c = mets[a].activity?.skills_consulted || [];
      const n = (run.arms[a].skills_installed || []).length;
      return `<td>${c.length ? `<span class="consulted">${c.length} of ${n}</span>` : "—"}` +
        `<div class="delta neutral">${esc(c.join(", "))}</div></td>`;
    }).join("");
    $("scorecards").querySelector("table").insertAdjacentHTML("beforeend",
      `<tr><td title="activity.skills_consulted">Skills consulted</td>${cons}</tr>`);
  });

  trySection("results", () => {   // priming row
    const el = $("priming-row");
    el.classList.remove("hidden");
    el.innerHTML = "<b>Priming (excluded from the numbers above):</b> " +
      arms.map(a => {
        const p = mets[a].priming;
        if (!p) return `${a}: —`;
        const t = p.tokens?.source === "session_stats" ? p.tokens : {};
        return `${a}: ${(p.skills_activated || []).join("+") || "none"} — ` +
          `${t.total ?? "—"} tok (in ${t.input ?? "—"}/out ${t.output ?? "—"}), ` +
          `${fmtMoney(p.cost_usd)}, ${p.seconds ?? "?"}s`;
      }).join(" &nbsp;·&nbsp; ");
  });

  trySection("breakdown", () => {  // comprehensive breakdown
    const groups = BREAKDOWN.map(([g, rows]) => [g, [...rows]]);
    const qual = groups.find(([g]) => g === "Quality");
    if (run.mode === "brownfield") {
      qual[1].push(["tests.passed", "Tests passed", "higher"],
        ["tests.failed", "Tests failed", "lower"],
        ["tests.errors", "Test errors", "lower"],
        ["tests.not_run", "Tests skipped by prompt", "na"],
        ["tests.skipped", "Tests skipped", "na"],
        ["tests.new_test_functions", "New test functions", "higher"],
        ["tests.exit_code", "pytest exit code", "na"]);
    } else {
      qual[1].push(["greenfield.spec_index_html", "index.html per spec", "na"],
        ["greenfield.index_html_exists", "index.html exists", "na"],
        ["greenfield.target_html", "HTML file produced", "na"],
        ["greenfield.extra_files_count", "Unrequested files", "lower"],
        ["greenfield.uses_canvas", "uses <canvas>", "higher"],
        ["greenfield.uses_raf", "animation loop (rAF)", "higher"],
        ["greenfield.external_deps", "External deps", "lower"],
        ["greenfield.size_bytes", "index.html bytes", "lower"],
        ["greenfield.line_count", "index.html lines", "lower"],
        ["greenfield.inline_js_chars", "Inline JS chars", "lower"]);
    }
    // per-file rows under Code changes — rendered straight from the raw
    // diff.files dict (each arm's own +/- per file, no vs-baseline delta:
    // different arms touch different files)
    const files = new Set();
    for (const a of arms)
      for (const p of Object.keys(mets[a].diff?.files || {})) files.add(p);
    const codeG = groups.find(([g]) => g === "Code changes");
    for (const p of [...files].sort())
      codeG[1].push([`__file__:${p}`, `· ${p}`, "na"]);
    $("breakdown").innerHTML = groups.map(([g, rows]) =>
      rows.length ? `<h4>${esc(g)}</h4>${cmpTable(arms, mets, rows)}` : ""
    ).join("");
    // runtime JS errors per preview (greenfield)
    if (run.mode === "greenfield") {
      const errRow = `<tr><td title="preview runtime errors">Runtime JS errors</td>` +
        arms.map(a => `<td>${gfErrors[a] || 0}</td>`).join("") + `</tr>`;
      $("breakdown").querySelectorAll("table").forEach(t => {
        if (t.querySelector("td")?.textContent === "index.html exists")
          t.insertAdjacentHTML("beforeend", errRow);
      });
    }
  });

  trySection("results", () => {   // finals + tests
    $("final-cols").innerHTML = arms.map(a =>
      `<div><h4>${esc(armLabel(a))}</h4><div id="final-${a}" class="md"></div></div>`
    ).join("");
    $("tests-cols").innerHTML = arms.map(a =>
      `<div><details><summary>${a} tests.txt</summary><pre id="tests-${a}"></pre></details></div>`
    ).join("");
    for (const a of arms) { renderFinal(a, run.id); renderTests(a, run.id); }
  });

  trySection("explorer", async () => { await loadExplorer(run); });

  try {  // greenfield previews
    if (run.mode === "greenfield") {
      $("greenfield-previews").classList.remove("hidden");
      buildPreviews(run.id, arms);
      for (const a of arms) renderChecks(a, mets[a].greenfield || {});
    } else {
      $("greenfield-previews").classList.add("hidden");
    }
  } catch (e) {
    $("greenfield-previews").insertAdjacentHTML("beforeend",
      `<div class="section-failed">section failed: ${esc(e.message)}</div>`);
  }
}

/* ---------------- changes explorer ---------------- */
const exp = { diffs: {}, files: [], sel: null, tab: "diff", runId: null,
  arms: [] };
const chipLetter = (a) => a === "baseline" ? "B" : a === "skilled" ? "S" :
  a[0].toUpperCase();

async function loadExplorer(run) {
  exp.runId = run.id;
  exp.arms = armOrder(Object.keys(run.arms));
  $("explorer").classList.toggle("four-arm", exp.arms.length === 4);
  for (const arm of exp.arms) {
    exp.diffs[arm] = await fetch(`/api/runs/${run.id}/${arm}/diff.json`)
      .then(r => r.ok ? r.json() : []);
  }
  const map = {};
  for (const arm of exp.arms)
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
  const mode = $("tree-mode").value;
  const touched = f => exp.arms.filter(a => f[a]).length;
  const list = exp.files.filter(f => !f.scaffold &&
    (!q || f.path.toLowerCase().includes(q)) &&
    (mode === "all" || (mode === "all-arms" ? touched(f) === exp.arms.length
                                           : touched(f) < exp.arms.length)));
  $("tree-list").innerHTML = list.map(f => {
    const chips = exp.arms.map(arm => {
      const d = f[arm], on = !!d, L = chipLetter(arm);
      const txt = on ? `${L} <span class="a">+${d.added ?? "?"}</span>` +
        `<span class="d">−${d.removed ?? "?"}</span>` : L;
      return `<span class="chip ${on ? "on" : "off"}" title="${arm}">${txt}</span>`;
    }).join("");
    return `<div class="frow ${f.path === exp.sel ? "sel" : ""}" ` +
      `onclick="selectFile('${esc(f.path)}')">` +
      `<span class="nm">${esc(f.path)}</span>` +
      `<span class="arm-chips">${chips}</span></div>`;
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
  const cols = $("fv-cols");
  cols.classList.toggle("four-arm", exp.arms.length === 4);
  const f = exp.files.find(x => x.path === exp.sel);
  if (!f) { cols.innerHTML = ""; return; }
  const show = exp.tab === "diff" ? exp.arms.filter(a => f[a]) : exp.arms;
  cols.innerHTML = show.map(a =>
    `<div class="fv-col" id="fv-${a}" data-arm="${a}">` +
    `<div class="fv-head">${esc(armLabel(a))}</div></div>`).join("") ||
    "(no arm touched this file)";
  for (const arm of show) {
    const el = $("fv-" + arm);
    if (exp.tab === "diff") {
      el.insertAdjacentHTML("beforeend", renderHunks(f[arm]));
    } else {
      const which = exp.tab === "base" ? "base" : "after";
      const text = await fetch(
        `/api/runs/${exp.runId}/${arm}/file?path=${encodeURIComponent(exp.sel)}&which=${which}`)
        .then(r => r.ok ? r.text() : `(${which}: not present for ${arm})`);
      el.insertAdjacentHTML("beforeend",
        `<table>${esc(text).split("\n").map((l, i) =>
          `<tr><td class="no">${i + 1}</td><td>${l}</td></tr>`).join("")}</table>`);
    }
    el.onscroll = () => syncScroll(el);
  }
}

function syncScroll(src) {
  if (!$("sync-scroll").checked || _syncing) return;
  _syncing = true;
  for (const o of document.querySelectorAll("#fv-cols .fv-col"))
    if (o !== src) {
      o.scrollTop = src.scrollTop *
        (o.scrollHeight / Math.max(1, src.scrollHeight));
      o.scrollLeft = src.scrollLeft;
    }
  _syncing = false;
}
let _syncing = false;

function renderHunks(f) {
  return `<table>` + f.hunks.map(h =>
    `<tr class="hunk"><td class="no"></td><td>${esc(h.header)}</td></tr>` +
    h.lines.map(l =>
      `<tr class="${l.type === "+" ? "add" : l.type === "-" ? "del" : ""}">` +
      `<td class="no">${l.old_no ?? ""}</td><td class="no">${l.new_no ?? ""}</td>` +
      `<td>${esc(l.text)}</td></tr>`).join("")
  ).join("") + `</table>`;
}

/* ---------------- greenfield previews ---------------- */
const gfErrors = {};
window.addEventListener("message", (ev) => {
  if (ev.data?.type === "gf-error") {
    for (const f of document.querySelectorAll("#pv-cols iframe")) {
      if (ev.source === f.contentWindow) {
        const arm = f.dataset.arm;
        gfErrors[arm] = (gfErrors[arm] || 0) + 1;
        const e = $("err-" + arm);
        if (e) e.textContent = `⚠ ${gfErrors[arm]} js error(s): ` +
          String(ev.data.message).slice(0, 80);
      }
    }
  }
});

function buildPreviews(runId, arms) {
  $("pv-cols").innerHTML = arms.map(arm => `
    <div class="pv-box">
      <div class="pv-bar"><b>${esc(armLabel(arm))}</b>
        <span class="pv-err" id="err-${arm}"></span>
        <button class="small" onclick="pvReload('${arm}')">reload</button>
        <button class="small" onclick="pvFull('${arm}')">fullscreen</button>
        <button class="small" onclick="pvTab('${arm}')">open in tab</button>
      </div>
      <iframe id="pv-${arm}" data-arm="${arm}" sandbox="allow-scripts"></iframe>
      <div class="pv-checks" id="checks-${arm}"></div>
    </div>`).join("");
  for (const arm of arms) pvReload(arm);
}

function pvReload(arm) {
  gfErrors[arm] = 0;
  const e = $("err-" + arm); if (e) e.textContent = "";
  const f = $("pv-" + arm);
  if (f) f.src = `/preview/${state.runId}/${arm}?r=${Date.now()}`;
}
function pvFull(arm) { $("pv-" + arm).classList.toggle("full"); }
function pvTab(arm) { window.open(`/preview/${state.runId}/${arm}`, "_blank"); }

function loadPreviews(runId) {
  document.querySelectorAll("#pv-cols iframe").forEach(f =>
    pvReload(f.dataset.arm));
}

function renderChecks(arm, g) {
  const ck = (ok, label) =>
    `<span class="${ok ? "ok" : "no"}">${ok ? "✓" : "✗"} ${label}</span>`;
  const el = $("checks-" + arm);
  if (!el) return;
  const specOk = g.spec_index_html ?? g.index_html_exists;
  const specLine = specOk ? ck(true, "index.html") :
    g.target_html ? ck(false, `named ${esc(g.target_html)} not index.html`) :
    ck(false, "no .html file produced");
  const extras = g.extra_files || [];
  const extraChip = extras.length ?
    `<span class="no">⚠ ${extras.length} unrequested file(s): ` +
    `${esc(extras.join(", "))}</span>` : "";
  el.innerHTML = [
    specLine,
    ck(g.uses_canvas, "uses &lt;canvas&gt;"),
    ck(g.uses_raf, "animation loop (rAF)"),
    ck((g.external_deps ?? 1) === 0, "no external deps"),
    `<span>${g.size_bytes ?? "?"} bytes · ${g.line_count ?? "?"} lines · ` +
    `${g.inline_js_chars ?? "?"} js chars</span>`,
    extraChip,
  ].filter(Boolean).join(" · ");
}

async function renderFinal(arm, runId) {
  const el = $("final-" + arm);
  if (el) el.textContent =
    await fetch(`/api/runs/${runId}/${arm}/final`)
      .then(r => r.ok ? r.text() : "(none)");
}

async function renderTests(arm, runId) {
  const el = $("tests-" + arm);
  if (el) el.textContent =
    await fetch(`/api/runs/${runId}/${arm}/tests`)
      .then(r => r.ok ? r.text() : "(none)");
}

function copySummary() {
  const t = $("scorecards")?.querySelector("table");
  if (!t) return;
  const rows = [...t.querySelectorAll("tr")].map(tr =>
    "| " + [...tr.children].map(td =>
      td.textContent.trim().replace(/\s+/g, " ")).join(" | ") + " |");
  const sep = "|" + rows[0].split("|").slice(1, -1).map(() => "---|").join("");
  navigator.clipboard.writeText(rows[0] + "\n" + sep + "\n" +
    rows.slice(1).join("\n"));
}

init();
