/* AXIOM audit console - vanilla JS, no build step. */
"use strict";

const S = {
  overview: null,
  record: null,
  selectedId: null,
  report: null,
  busy: false,
  filter: "",
};

const VERDICT_COLORS = {
  APPROVE: "#7ef0b2",
  APPROVE_WITH_CONDITIONS: "#ffcf6b",
  ESCALATE: "#7cc7ff",
  REQUEST_MORE_INFO: "#c7a6ff",
  DECLINE: "#ff7b8a",
};

const ACTION_LABELS = {
  APPROVE: "APPROVE",
  APPROVE_WITH_CONDITIONS: "CONDITIONS",
  ESCALATE: "ESCALATE",
  REQUEST_MORE_INFO: "MORE INFO",
  DECLINE: "DECLINE",
};

const OUTCOME_LABELS = {
  GOOD: "Good",
  PAID_AS_AGREED: "Paid as agreed",
  DELINQUENT: "Delinquent",
  DEFAULT: "Default",
  FRAUD: "Fraud",
  DOCUMENTATION_ERROR: "Doc error",
};

const SOURCE_COLORS = {
  credit_bureau: "#7cc7ff",
  document: "#ffcf6b",
  financial_data: "#7ef0b2",
  verification: "#c7a6ff",
  identity: "#ff9ec7",
  watchlist: "#ff7b8a",
  registry: "#9fb3c8",
  system_of_record: "#8fe3c0",
  derived: "#e8eff7",
  self_reported: "#ff9f6b",
};

const CAUSE_LABELS = {
  SOURCE_ERROR: "source error",
  MISSING_EVIDENCE: "missing evidence",
  CONFLICT_MISHANDLED: "conflict handling",
  THRESHOLD_BOUNDARY: "threshold boundary",
  POLICY_CONSTRAINT_ERROR: "policy constraint",
  MODEL_MISCALIBRATION: "miscalibration",
  OVER_ESCALATION: "over-escalation",
  NO_ERROR: "no error",
};

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */
const $ = (sel, root) => (root || document).querySelector(sel);
const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

function esc(value) {
  return String(value === null || value === undefined ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function pct(value, digits) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return (Number(value) * 100).toFixed(digits || 0) + "%";
}

function money(value) {
  if (value === null || value === undefined) return "—";
  return "$" + Math.round(Number(value)).toLocaleString("en-US");
}

function shortHash(hash, n) {
  if (!hash) return "—";
  return String(hash).slice(0, n || 10);
}

function shortId(id) {
  return String(id || "").replace(/^trc_/, "").slice(0, 12);
}

function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

function actionColor(action) {
  return VERDICT_COLORS[action] || "#8598aa";
}

function badge(action) {
  const cls = esc(action || "");
  return `<span class="badge ${cls}">${esc(ACTION_LABELS[action] || action || "—")}</span>`;
}

function outcomeBadge(outcome) {
  if (!outcome) return `<span class="badge">PENDING</span>`;
  return `<span class="badge ${esc(outcome)}">${esc(OUTCOME_LABELS[outcome] || outcome)}</span>`;
}

function clamp01(x) {
  return Math.max(0, Math.min(1, Number(x) || 0));
}

async function api(path, options) {
  const opts = Object.assign({ headers: { "Content-Type": "application/json" } }, options || {});
  const res = await fetch(path, opts);
  let data;
  try {
    data = await res.json();
  } catch (err) {
    throw new Error("Server returned an invalid response (" + res.status + ")");
  }
  if (!res.ok) throw new Error(data.error || ("Request failed (" + res.status + ")"));
  return data;
}

function setBusy(on, title, sub) {
  S.busy = on;
  const el = $("#busy");
  if (!el) return;
  el.hidden = !on;
  if (title) $("#busy-title").textContent = title;
  if (sub) $("#busy-sub").textContent = sub;
}

let toastTimer = null;
function toast(message, kind) {
  const el = $("#toast");
  if (!el) return;
  el.textContent = message;
  el.className = "toast show " + (kind || "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 4200);
}

/* ------------------------------------------------------------------ */
/* Boot                                                                */
/* ------------------------------------------------------------------ */
document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  refreshAll().catch((err) => {
    $("#content").innerHTML = `<div class="card"><div class="card-title">Could not load console</div>
      <p class="section-note">${esc(err.message)}</p></div>`;
  });
});

function bindEvents() {
  document.addEventListener("click", (event) => {
    const target = event.target.closest("[data-action]");
    if (target) {
      const action = target.dataset.action;
      if (action === "close-modal" && target.classList.contains("modal-backdrop") && event.target.closest(".modal")) return;
      handleAction(action, target, event);
      return;
    }
    const node = event.target.closest("[data-evidence-id]");
    if (node) {
      showEvidenceDetail(node.dataset.evidenceId);
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeModal();
      document.body.classList.remove("rail-open");
      document.body.classList.remove("sidebar-open");
    }
  });
  document.addEventListener("input", (event) => {
    if (event.target && event.target.id === "scenario-filter") {
      S.filter = event.target.value || "";
      renderSidebar();
    }
  });
}

async function handleAction(action, el, event) {
  const id = el.dataset.id;
  try {
    if (action === "toggle-rail") { document.body.classList.toggle("rail-open"); return; }
    if (action === "toggle-sidebar") { document.body.classList.toggle("sidebar-open"); return; }
    if (action === "go-home") {
      S.record = null;
      S.selectedId = null;
      document.body.classList.remove("sidebar-open");
      renderAll();
      $("#content").scrollTop = 0;
      return;
    }
    if (action === "open-latest") {
      const latest = (S.overview.decisions || [])[0];
      if (latest) return await loadDecision(latest.id);
      toast("No traces yet. Run a case first.", "err");
      return;
    }
    if (action === "run-demo") return await runDemo();
    if (action === "reset") return await resetDemo();
    if (action === "verify-ledger") return await verifyLedger();
    if (action === "run-scenario") return await runScenario(id);
    if (action === "open-scenario") {
      const scenario = (S.overview.scenarios || []).find((s) => s.id === id);
      if (scenario && scenario.last_decision_id) return await loadDecision(scenario.last_decision_id);
      return await runScenario(id);
    }
    if (action === "open-decision") return await loadDecision(id);
    if (action === "close-modal") return closeModal();
    if (action === "open-report-trace") {
      closeModal();
      return await loadDecision(id);
    }
    if (action === "scroll-section") {
      const section = document.getElementById(el.dataset.target);
      if (section) section.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    if (action === "submit-outcome") return await submitOutcome(id);
    if (action === "copy-trace") return await copyTrace();
    if (action === "download-trace") return downloadTrace();
    if (action === "show-report") {
      if (S.report) return showReportModal();
      toast("No demo report yet. Run the learning demo first.", "err");
      return;
    }
    if (action === "open-first") {
      const first = S.overview.scenarios[0];
      if (first) return await runScenario(first.id);
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function refreshAll() {
  const overview = await api("/api/overview");
  S.overview = overview;
  if (S.selectedId) {
    try {
      S.record = await api("/api/decisions/" + S.selectedId);
    } catch (err) {
      S.selectedId = null;
      S.record = null;
    }
  }
  renderAll();
}

function renderAll() {
  renderSidebar();
  renderTopbar();
  renderRail();
  renderContent();
}

/* ------------------------------------------------------------------ */
/* Top-level actions                                                   */
/* ------------------------------------------------------------------ */
async function runScenario(id) {
  setBusy(true, "Running decision engine", "Building evidence graph and audit trace");
  try {
    const record = await api("/api/decisions", {
      method: "POST", body: JSON.stringify({ scenario_id: id }),
    });
    S.selectedId = record.trace.trace_id;
    S.record = record;
    S.overview = await api("/api/overview");
    document.body.classList.remove("sidebar-open");
    renderAll();
    $("#content").scrollTop = 0;
    toast("Decision trace created · " + record.trace.decision.outcome, "ok");
  } finally {
    setBusy(false);
  }
}

async function loadDecision(id) {
  setBusy(true, "Loading audit trace", "Verifying stored decision record");
  try {
    S.selectedId = id;
    S.record = await api("/api/decisions/" + id);
    document.body.classList.remove("sidebar-open");
    renderAll();
    const content = $("#content");
    if (content) content.scrollTop = 0;
  } finally {
    setBusy(false);
  }
}

async function submitOutcome(id) {
  const form = $("#outcome-form");
  if (!form) return;
  const actual = form.querySelector('[name="actual_outcome"]').value;
  const notes = form.querySelector('[name="notes"]').value;
  let groundTruth = {};
  const raw = form.querySelector('[name="ground_truth"]').value.trim();
  if (raw) {
    try {
      groundTruth = JSON.parse(raw);
    } catch (err) {
      throw new Error("Ground truth is not valid JSON");
    }
  }
  setBusy(true, "Recording outcome", "Attributing error and recalibrating engine");
  try {
    const res = await api("/api/decisions/" + id + "/outcome", {
      method: "POST",
      body: JSON.stringify({ actual_outcome: actual, ground_truth: groundTruth, notes: notes }),
    });
    S.overview = res.overview;
    S.record = res.decision;
    renderAll();
    const primary = res.outcome.attribution.primary;
    toast("Outcome recorded · attribution: " + primary + " · engine advanced", "ok");
  } finally {
    setBusy(false);
  }
}

async function runDemo() {
  setBusy(true, "Running outcome-feedback demo",
    "6 historical decisions → outcomes → retraining → fresh case");
  try {
    const res = await api("/api/demo/run", { method: "POST" });
    S.overview = res.overview;
    S.report = res.report;
    const fresh = res.report.fresh_case
      ? res.report.fresh_case.post_learning.trace_id
      : (res.overview.decisions[0] || {}).id;
    if (fresh) {
      S.selectedId = fresh;
      S.record = await api("/api/decisions/" + fresh);
    }
    renderAll();
    showReportModal();
    toast("Demo complete · learning applied · ledger verified", "ok");
  } finally {
    setBusy(false);
  }
}

async function resetDemo() {
  if (!window.confirm("Reset all decisions, outcomes, learned source priors and engine versions?")) return;
  setBusy(true, "Resetting audit state", "Restoring baseline source priors");
  try {
    const res = await api("/api/reset", { method: "POST" });
    S.overview = res.overview;
    S.record = null;
    S.selectedId = null;
    S.report = null;
    renderAll();
    toast("Workspace reset", "ok");
  } finally {
    setBusy(false);
  }
}

async function verifyLedger() {
  const result = await api("/api/ledger/verify");
  if (result.valid) {
    toast("Ledger valid · " + result.events + " events · tip " + shortHash(result.tip, 12), "ok");
  } else {
    toast("Ledger verification failed · " + result.problems.length + " problem(s)", "err");
  }
}

/* ------------------------------------------------------------------ */
/* Sidebar / topbar / rail                                             */
/* ------------------------------------------------------------------ */
function renderSidebar() {
  const ov = S.overview;
  if (!ov) return;
  $("#scenario-count").textContent = ov.scenarios.length;
  $("#decision-count").textContent = ov.decisions.length;
  $("#foot-engine").textContent = "v" + ov.engine.version;
  $("#foot-ledger").textContent = ov.ledger.hash ? shortHash(ov.ledger.hash, 10) : "—";
  $("#engine-pill").textContent = "state v" + ov.engine.state_version;

  const navOverview = $("#nav-overview");
  const navLatest = $("#nav-latest");
  const navReport = $("#nav-report");
  if (navOverview) navOverview.classList.toggle("active", !S.record);
  if (navLatest) navLatest.classList.toggle("active", !!S.record);
  if (navReport) navReport.classList.toggle("active", false);
  const filterInput = $("#scenario-filter");
  if (filterInput && filterInput.value !== S.filter) filterInput.value = S.filter;

  const q = S.filter.trim().toLowerCase();
  const filtered = ov.scenarios.filter((sc) => {
    if (!q) return true;
    const hay = [sc.name, sc.subtitle, (sc.tags || []).join(" "), sc.id].join(" ").toLowerCase();
    return hay.includes(q);
  });

  const scenarios = filtered.map((sc) => {
    const active = S.record && S.record.trace.case.scenario_id === sc.id;
    return `
      <div class="scenario ${active ? "selected" : ""}">
        <button class="scenario-open" data-action="open-scenario" data-id="${esc(sc.id)}">
          <div class="scenario-top">
            <span class="scenario-name">${esc(sc.name)}</span>
            ${sc.last_decision ? badge(sc.last_decision) : `<span class="badge">NEW</span>`}
          </div>
          <div class="scenario-sub">${esc(sc.subtitle)}</div>
          <div class="scenario-tags">
            ${(sc.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("")}
            ${sc.last_outcome ? `<span class="tag">outcome: ${esc(OUTCOME_LABELS[sc.last_outcome] || sc.last_outcome)}</span>` : ""}
          </div>
        </button>
        <div class="scenario-actions">
          <button class="mini-btn primary" data-action="run-scenario" data-id="${esc(sc.id)}">
            ${sc.last_decision ? "Re-run" : "Run decision"}
          </button>
          ${sc.last_decision_id
            ? `<button class="mini-btn" data-action="open-decision" data-id="${esc(sc.last_decision_id)}">View trace</button>`
            : ""}
        </div>
      </div>`;
  }).join("");

  $("#scenario-list").innerHTML = scenarios || `<div class="empty-small">No scenarios loaded.</div>`;

  const decisions = ov.decisions.map((d) => {
    const active = S.selectedId === d.id;
    const outcome = d.outcome ? d.outcome.actual_outcome : null;
    const dotColor = outcome
      ? (outcome === "GOOD" ? "#7ef0b2" : outcome === "DOCUMENTATION_ERROR" ? "#ffcf6b" : "#ff7b8a")
      : actionColor(d.decision);
    return `
      <button class="decision-item ${active ? "selected" : ""}" data-action="open-decision" data-id="${esc(d.id)}">
        <span class="outcome-dot" style="background:${dotColor};color:${dotColor}"></span>
        <span class="decision-item-main">
          <span class="decision-case">${esc(d.case_name)}</span>
          <span class="decision-meta">${esc(ACTION_LABELS[d.decision] || d.decision)} · p ${pct(d.p_good)} · ${esc(fmtDate(d.created_at))}</span>
        </span>
      </button>`;
  }).join("");
  $("#decision-list").innerHTML = decisions || `<div class="empty-small">No traces yet. Run a case to create one.</div>`;
}

function renderTopbar() {
  if (!S.record) {
    $("#crumb-case").textContent = "overview";
    return;
  }
  $("#crumb-case").textContent = S.record.trace.case.name;
}

function renderRail() {
  const rail = $("#rail");
  const ov = S.overview;
  if (!rail || !ov) return;
  const m = ov.metrics || {};
  const bins = m.calibration_bins || [];
  const sources = (m.sources || ov.sources || []).slice().sort((a, b) => b.reliability - a.reliability);
  const counts = m.attribution_counts || {};
  const states = (ov.engine.states || []).slice().reverse().slice(0, 4);

  rail.innerHTML = `
    <div class="rail-inner">
      <button class="ghost-btn rail-close" data-action="toggle-rail">Close metrics</button>
      <div class="rail-card">
        <div class="rail-title"><span>Outcome metrics</span><b>n=${m.n_labelled || 0}</b></div>
        <div class="metric-grid">
          <div class="metric"><div class="metric-label">Brier</div><div class="metric-value">${m.brier == null ? "—" : Number(m.brier).toFixed(3)}</div><div class="metric-sub">lower is better</div></div>
          <div class="metric"><div class="metric-label">Accuracy</div><div class="metric-value">${m.accuracy == null ? "—" : pct(m.accuracy)}</div><div class="metric-sub">action labels</div></div>
          <div class="metric"><div class="metric-label">ECE</div><div class="metric-value">${m.ece == null ? "—" : pct(m.ece)}</div><div class="metric-sub">calibration error</div></div>
          <div class="metric"><div class="metric-label">Action acc.</div><div class="metric-value">${m.action_accuracy == null ? "—" : pct(m.action_accuracy)}</div><div class="metric-sub">good vs bad</div></div>
        </div>
      </div>

      <div class="rail-card">
        <div class="rail-title"><span>Reliability diagram</span><b>p(good)</b></div>
        ${calibrationChart(bins)}
      </div>

      <div class="rail-card">
        <div class="rail-title"><span>Source reliability</span><b>${sources.length} feeds</b></div>
        ${sources.slice(0, 9).map((s) => {
          const low = s.reliability < 0.7;
          return `<div class="source-row">
            <div class="source-top"><span class="source-name">${esc(s.name)}</span><span class="source-val">${pct(s.reliability, 1)}</span></div>
            <div class="source-bar"><i class="${low ? "low" : ""}" style="width:${clamp01(s.reliability) * 100}%"></i></div>
          </div>`;
        }).join("") || `<div class="chart-empty">No source state.</div>`}
      </div>

      <div class="rail-card">
        <div class="rail-title"><span>Error attribution</span><b>${m.n_outcomes || 0} outcomes</b></div>
        ${Object.keys(counts).length ? Object.entries(counts).map(([code, n]) => `
          <div class="attr-row"><span class="code">${esc(CAUSE_LABELS[code] || code)}</span><span class="num">${n}</span></div>
        `).join("") : `<div class="chart-empty">Record an outcome to attribute errors.</div>`}
      </div>

      <div class="rail-card">
        <div class="rail-title"><span>Engine versions</span><b>v${ov.engine.state_version}</b></div>
        <div class="versions">
          ${states.map((s) => `<div class="version-row">
            <span class="v">v${s.version}</span>
            <span class="n">${esc(s.note || "")}</span>
          </div>`).join("") || `<div class="chart-empty">Baseline only.</div>`}
        </div>
      </div>
    </div>`;
}

function calibrationChart(bins) {
  const points = (bins || []).filter((b) => b.n > 0 && b.avg_p != null);
  if (!points.length) {
    return `<div class="chart-empty">No labelled outcomes yet.<br>Run the demo to populate calibration.</div>`;
  }
  const w = 280, h = 200, left = 30, right = 12, top = 12, bottom = 28;
  const iw = w - left - right, ih = h - top - bottom;
  const x = (v) => left + v * iw;
  const y = (v) => top + (1 - v) * ih;
  const grid = [0, 0.25, 0.5, 0.75, 1].map((v) => `
    <line x1="${x(v)}" y1="${top}" x2="${x(v)}" y2="${top + ih}" stroke="#16222e" stroke-width="1"/>
    <line x1="${left}" y1="${y(v)}" x2="${left + iw}" y2="${y(v)}" stroke="#16222e" stroke-width="1"/>
  `).join("");
  const labels = [0, 0.5, 1].map((v) => `
    <text x="${x(v)}" y="${h - 8}" fill="#5b6d7e" font-size="7" text-anchor="middle" font-family="monospace">${v.toFixed(1)}</text>
    <text x="${left - 5}" y="${y(v) + 2.5}" fill="#5b6d7e" font-size="7" text-anchor="end" font-family="monospace">${v.toFixed(1)}</text>
  `).join("");
  const dots = points.map((p) => `
    <circle cx="${x(clamp01(p.avg_p))}" cy="${y(clamp01(p.actual_rate))}" r="${3 + Math.min(3, p.n)}"
      fill="#7ef0b2" fill-opacity=".85" stroke="#0b1118" stroke-width="1.5"/>
  `).join("");
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="Calibration chart">
    ${grid}
    <line x1="${x(0)}" y1="${y(0)}" x2="${x(1)}" y2="${y(1)}" stroke="#5b6d7e" stroke-dasharray="3 3" stroke-width="1"/>
    ${labels}
    ${dots}
    <text x="${left + iw / 2}" y="${h - 1}" fill="#5b6d7e" font-size="7" text-anchor="middle">predicted probability</text>
    <text x="7" y="${top + ih / 2}" fill="#5b6d7e" font-size="7" text-anchor="middle" transform="rotate(-90 7 ${top + ih / 2})">observed rate</text>
  </svg>`;
}

/* ------------------------------------------------------------------ */
/* Content router                                                      */
/* ------------------------------------------------------------------ */
function renderContent() {
  const content = $("#content");
  if (!content) return;
  if (!S.overview) return;
  renderTopbar();
  content.innerHTML = S.record ? renderTrace(S.record) : renderHero();
  updateGraphSelection();
}

/* ------------------------------------------------------------------ */
/* Hero                                                                */
/* ------------------------------------------------------------------ */
function renderHero() {
  const report = S.report;
  const reportTeaser = report && report.fresh_case ? `
    <div class="card" style="margin-bottom:22px;border-color:rgba(126,240,178,.25)">
      <div class="card-head">
        <div><div class="card-title">Last demo · <span class="accent">learning changed a decision</span></div>
        <div class="card-sub">${esc(report.fresh_case.case_name)} · ${report.fresh_case.decision_changed ? "outcome of retraining" : "stable decision"}</div></div>
        <button class="mini-btn" data-action="show-report">Open full report</button>
      </div>
      <div class="compare">
        <div class="compare-side">
          <div class="when">before learning</div>
          <div class="what">${esc(ACTION_LABELS[report.fresh_case.pre_learning.decision] || report.fresh_case.pre_learning.decision)}</div>
          <div class="prob">p(good) ${pct(report.fresh_case.pre_learning.p_good)} · conf ${pct(report.fresh_case.pre_learning.confidence)}</div>
        </div>
        <div class="compare-arrow">→</div>
        <div class="compare-side">
          <div class="when">after learning</div>
          <div class="what" style="color:var(--mint)">${esc(ACTION_LABELS[report.fresh_case.post_learning.decision] || report.fresh_case.post_learning.decision)}</div>
          <div class="prob">p(good) ${pct(report.fresh_case.post_learning.p_good)} · conf ${pct(report.fresh_case.post_learning.confidence)}</div>
        </div>
      </div>
      <div class="section-note">${esc(report.fresh_case.pre_learning.conflicts.map((c) => c.claim + " conflict " + c.status).join("; "))} → ${esc(report.fresh_case.post_learning.conflicts.map((c) => c.claim + " conflict " + c.status).join("; "))}</div>
    </div>` : "";

  const ov = S.overview || { scenarios: [], decisions: [], metrics: {}, ledger: {} };
  const m = ov.metrics || {};
  const latest = (ov.decisions || [])[0];
  const pending = (ov.decisions || []).filter((d) => !d.outcome).length;
  const quickCases = (ov.scenarios || []).slice(0, 4).map((sc) => `
    <button class="quick-case" data-action="open-scenario" data-id="${esc(sc.id)}">
      <div class="quick-case-top">
        <span class="quick-case-name">${esc(sc.name)}</span>
        ${sc.last_decision ? badge(sc.last_decision) : '<span class="badge">NEW</span>'}
      </div>
      <div class="quick-case-sub">${esc(sc.subtitle)}</div>
      <div class="quick-case-meta">${(sc.tags || []).slice(0,2).map((t)=>`<span class="tag">${esc(t)}</span>`).join("")}</div>
    </button>`).join("");

  return `
    <div class="hero">
      <div class="hero-eyebrow">Evidence → reasoning → uncertainty → decision → outcome</div>
      <h1>Every decision<br><span class="thin">should arrive with its own defense.</span></h1>
      <p class="hero-lead">
        AXIOM is a credit-limit decision engine that audits itself. It binds every rule to
        <b>source-level provenance</b>, detects conflicting evidence, estimates calibrated
        confidence, records a <b>machine-readable trace</b>, and updates its priors when the
        real outcome arrives.
      </p>
      <div class="hero-actions">
        <button class="cta" data-action="run-demo">Run the learning demo</button>
        <button class="cta secondary" data-action="open-first">Run a single decision</button>
        ${latest ? `<button class="cta secondary" data-action="open-latest">Open latest trace</button>` : ""}
        ${S.report ? `<button class="cta secondary" data-action="show-report">Open last report</button>` : ""}
      </div>

      <div class="overview-stats">
        <div class="ov-stat"><div class="ov-label">Decisions</div><div class="ov-value">${(ov.decisions || []).length}</div><div class="ov-sub">stored traces</div></div>
        <div class="ov-stat"><div class="ov-label">Pending outcomes</div><div class="ov-value">${pending}</div><div class="ov-sub">awaiting ground truth</div></div>
        <div class="ov-stat"><div class="ov-label">Brier</div><div class="ov-value">${m.brier == null ? "—" : Number(m.brier).toFixed(3)}</div><div class="ov-sub">lower is better</div></div>
        <div class="ov-stat"><div class="ov-label">Ledger</div><div class="ov-value ${ov.ledger && ov.ledger.valid ? "good" : ""}">${ov.ledger && ov.ledger.valid ? "Valid" : "—"}</div><div class="ov-sub">${ov.ledger && ov.ledger.events ? ov.ledger.events + " events" : "no events"}</div></div>
      </div>

      ${reportTeaser}

      <div class="card" style="margin-bottom:18px">
        <div class="card-head">
          <div><div class="card-title">Start <span class="accent">here</span></div>
          <div class="card-sub">Pick a case, inspect its full trace, then record an outcome to teach the engine.</div></div>
        </div>
        <div class="quick-cases">${quickCases}</div>
      </div>

      <div class="pipeline-map">
        ${[
          ["01", "Evidence used", "Claims resolved from multiple feeds with retrieval provenance."],
          ["02", "Reasoning path", "Banded underwriting rules, contribution by contribution."],
          ["03", "Uncertainty", "Coverage, source quality and calibrated intervals."],
          ["04", "Conflicts", "Disagreement detection, severity and resolution logic."],
          ["05", "Policy", "Hard constraints that can override the score."],
          ["06", "Decision", "Verdict, limit, expected loss and counterfactuals."],
          ["07", "Outcome", "Ground truth, error attribution and learning."],
        ].map(([n, t, d]) => `<div class="map-step"><div class="map-num">${n}</div><div class="map-title">${esc(t)}</div><div class="map-desc">${esc(d)}</div></div>`).join("")}
      </div>
      <div class="feature-grid">
        <div class="feature">
          <div class="feature-code">TRACE_HASH CHAIN</div>
          <h3>Tamper-evident audit</h3>
          <p>Every trace is canonicalised and hashed, then linked to the previous trace and a global event ledger.</p>
        </div>
        <div class="feature">
          <div class="feature-code">ERROR_ATTRIBUTION</div>
          <h3>Learn from the right cause</h3>
          <p>Mismatched outcomes are attributed to bad sources, missing evidence, conflict handling, thresholds or calibration.</p>
        </div>
        <div class="feature">
          <div class="feature-code">STATE_VERSIONING</div>
          <h3>Reproducible decisions</h3>
          <p>Source priors, rule weights and calibration are versioned. Old traces keep the state that produced them.</p>
        </div>
      </div>
    </div>`;
}

/* ------------------------------------------------------------------ */
/* Trace                                                               */
/* ------------------------------------------------------------------ */
function renderTrace(record) {
  const t = record.trace;
  const decision = t.decision;
  const u = t.uncertainty;
  const color = actionColor(decision.outcome);
  const confPercent = Math.round((u.confidence || 0) * 100);
  const verdictNote = decision.decided_by === "policy_gate"
    ? "Policy gate " + (decision.gate_id || "") + " · " + (decision.requires_human ? "human review required" : "automatic")
    : "Score path · calibrated p(good) " + pct(u.p_good);

  return `
    <div class="trace-head">
      <div class="trace-title-card">
        <div class="eyebrow">
          <span>TRACE</span><span class="mono hash">${esc(shortId(t.trace_id))}</span>
          <span class="hash">#${esc(shortHash(t.hashes.trace_hash, 12))}</span>
          <span class="hash">state v${t.engine.state_version}</span>
          <span class="hash">${esc(fmtDate(t.generated_at))}</span>
        </div>
        <h1>${esc(t.case.name)}</h1>
        <div class="trace-desc">${esc(t.case.description || "Decision case")}</div>
        <div class="trace-meta-row">
          <div class="meta-block"><div class="meta-label">Applicant</div><div class="meta-value">${esc(t.case.applicant)}</div></div>
          <div class="meta-block"><div class="meta-label">Region</div><div class="meta-value">${esc(t.case.region)}</div></div>
          <div class="meta-block"><div class="meta-label">Policy</div><div class="meta-value">${esc(t.engine.policy_id)} v${esc(t.engine.policy_version)}</div></div>
          <div class="meta-block"><div class="meta-label">Inputs hash</div><div class="meta-value">${esc(shortHash(t.hashes.inputs_hash, 12))}</div></div>
        </div>
      </div>
      <div class="verdict-card" style="--verdict:${color};--conf:${confPercent};--verdict-glow:${hexToRgba(color, 0.15)}">
        <div class="verdict-body">
          <div class="verdict-label">Recommended decision</div>
          <div class="verdict-action">${esc(ACTION_LABELS[decision.outcome] || decision.outcome)}</div>
          <div class="verdict-note">${esc(verdictNote)}</div>
        </div>
        <div class="ring"><div class="ring-inner"><div class="ring-value">${confPercent}%</div><div class="ring-label">CONFIDENCE</div></div></div>
      </div>
    </div>
    ${renderPipeline(t, record)}
    ${renderKpis(t, record)}
    ${renderEvidenceCard(t)}
    ${renderGraphCard(t)}
    <div class="grid-2">
      ${renderConflictCard(t)}
      ${renderMissingCard(t)}
    </div>
    ${renderReasoningCard(t)}
    <div class="grid-2">
      ${renderUncertaintyCard(t)}
      ${renderPolicyCard(t)}
    </div>
    <div class="grid-2">
      ${renderDecisionCard(t)}
      ${renderCounterfactualCard(t)}
    </div>
    ${renderOutcomeCard(t, record)}
    ${renderJsonCard(t)}
  `;
}

function renderPipeline(t, record) {
  const applied = (t.reasoning_path || []).filter((s) => s.status === "applied").length;
  const unresolved = (t.conflicts || []).filter((c) => c.status === "unresolved").length;
  const failed = (t.policy_constraints || []).filter((g) => g.status === "fail").length;
  const outcome = record.outcome ? record.outcome.actual_outcome : null;
  const items = [
    ["evidence", "Evidence", t.evidence.length, ""],
    ["reasoning", "Reasoning", applied, ""],
    ["uncertainty", "Uncertainty", pct(t.uncertainty.confidence), ""],
    ["conflicts", "Conflicts", unresolved ? unresolved + "!" : (t.conflicts || []).length, unresolved ? "warn" : ""],
    ["policy", "Policy", failed ? failed + " fail" : "pass", failed ? "bad" : ""],
    ["decision", "Decision", ACTION_LABELS[t.decision.outcome] || t.decision.outcome, "done"],
    ["outcome", "Outcome", outcome ? (OUTCOME_LABELS[outcome] || outcome) : "pending", outcome ? "done" : ""],
  ];
  return `<div class="pipeline-bar">
    ${items.map(([target, label, count, cls], i) => `
      <button class="pipe-step ${cls}" data-action="scroll-section" data-target="sec-${target}">
        <span class="pipe-num">${i + 1}</span>
        <span class="pipe-label">${esc(label)}</span>
        <span class="pipe-count">${esc(count)}</span>
      </button>`).join("")}
  </div>`;
}

function renderKpis(t, record) {
  const u = t.uncertainty;
  const unresolved = (t.conflicts || []).filter((c) => c.status === "unresolved").length;
  const limit = t.decision.recommended_limit;
  return `<div class="kpis">
    <div class="kpi ${u.p_good >= 0.64 ? "good" : u.p_good <= 0.4 ? "bad" : "warn"}">
      <div class="kpi-label">p(good outcome)</div><div class="kpi-value">${pct(u.p_good)}</div>
      <div class="kpi-sub">90% CI ${pct(u.p_good_interval_90[0])}–${pct(u.p_good_interval_90[1])}</div>
    </div>
    <div class="kpi"><div class="kpi-label">Decision confidence</div><div class="kpi-value">${pct(u.confidence)}</div><div class="kpi-sub">evidence-adjusted</div></div>
    <div class="kpi"><div class="kpi-label">Evidence quality</div><div class="kpi-value">${pct(u.evidence_quality)}</div><div class="kpi-sub">coverage × reliability</div></div>
    <div class="kpi ${unresolved ? "warn" : ""}"><div class="kpi-label">Conflicts</div><div class="kpi-value">${(t.conflicts || []).length}</div><div class="kpi-sub">${unresolved} unresolved</div></div>
    <div class="kpi ${u.missing_required ? "warn" : ""}"><div class="kpi-label">Missing required</div><div class="kpi-value">${u.missing_required}</div><div class="kpi-sub">${u.missing_optional} optional gaps</div></div>
    <div class="kpi ${limit ? "good" : ""}"><div class="kpi-label">Recommended limit</div><div class="kpi-value small">${limit ? money(limit) : "no extension"}</div><div class="kpi-sub">${t.decision.expected_loss_usd ? "expected loss " + money(t.decision.expected_loss_usd) : "review path"}</div></div>
  </div>`;
}

function renderEvidenceCard(t) {
  const claims = Object.values(t.claims || {}).sort((a, b) => a.order - b.order);
  const stats = t.evidence_graph.stats;
  const rows = claims.map((c) => {
    const flag = c.status === "unresolved_conflict" ? "unres" : c.status.includes("conflict") ? "conf" : c.status === "corroborated" ? "corr" : "";
    const label = c.status === "unresolved_conflict" ? "unresolved conflict" : c.status === "resolved_conflict" ? "resolved conflict" : c.status === "corroborated" ? "corroborated" : "single source";
    const relClass = c.reliability < 0.7 ? "coral" : c.reliability < 0.85 ? "amber" : "";
    return `<tr>
      <td><span class="claim-name">${esc(c.label)}</span><div class="faint" style="font-size:8.5px"><span class="flag ${flag}"></span>${label}</div></td>
      <td><span class="claim-value">${esc(c.display)}</span></td>
      <td class="source-cell">${esc(c.source_name)}<small>${c.n_sources} source${c.n_sources === 1 ? "" : "s"}</small></td>
      <td><span class="mono" style="font-size:9px">${pct(c.reliability, 1)}</span><div class="rel-bar ${relClass}"><i style="width:${clamp01(c.reliability) * 100}%"></i></div></td>
      <td><span class="mono" style="font-size:9px;color:var(--muted)">${pct(c.extraction_confidence)}</span></td>
      <td>${c.status === "unresolved_conflict" ? `<span class="badge fail">review</span>` : `<span class="badge pass">used</span>`}</td>
    </tr>`;
  }).join("");
  return `<section class="card" id="sec-evidence">
    <div class="card-head">
      <div><div class="card-title">Evidence <span class="accent">used</span></div>
      <div class="card-sub">${stats.evidence_count} nodes · ${stats.source_count} sources · ${stats.corroborations} corroborations</div></div>
      <div class="badge">provenance bound</div>
    </div>
    <div class="table-wrap"><table class="data">
      <thead><tr><th>Claim</th><th>Resolved value</th><th>Source</th><th>Reliability</th><th>Extraction</th><th>Status</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <p class="section-note">Each row resolves all evidence for a claim. Click any graph node below to inspect the retrieval reference, extraction method and parent dependencies.</p>
  </section>`;
}

function renderGraphCard(t) {
  const graph = t.evidence_graph;
  return `<section class="card graph-card" id="sec-graph">
    <div class="card-head">
      <div><div class="card-title">Evidence <span class="accent">graph</span></div>
      <div class="card-sub">Nodes are evidence items. Edges encode derivation, corroboration and contradiction.</div></div>
      <div class="badge">${graph.edges.length} edges</div>
    </div>
    <div class="graph-wrap">${evidenceGraphSvg(graph)}</div>
    <div class="graph-legend">
      <span class="legend-item"><span class="legend-line green"></span> corroborates</span>
      <span class="legend-item"><span class="legend-line red"></span> contradicts</span>
      <span class="legend-item"><span class="legend-line"></span> derived from</span>
      ${Object.entries(SOURCE_COLORS).slice(0, 6).map(([type, color]) => `<span class="legend-item"><span class="legend-swatch" style="background:${color}"></span>${esc(type.replace(/_/g, " "))}</span>`).join("")}
    </div>
    <div class="evidence-detail" id="evidence-detail">Select a node to inspect its provenance chain.</div>
  </section>`;
}

function evidenceGraphSvg(graph) {
  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  const claims = [];
  nodes.forEach((n) => {
    if (!claims.some((c) => c.claim === n.claim)) claims.push({ claim: n.claim, order: n.order });
  });
  claims.sort((a, b) => a.order - b.order);
  const rowH = 64, top = 34, width = 960, nodeW = 168, nodeH = 40;
  const height = Math.max(150, top + claims.length * rowH + 20);
  const positions = {};
  claims.forEach((c, row) => {
    const group = nodes.filter((n) => n.claim === c.claim);
    group.forEach((n, i) => {
      const cx = width / 2 + (i - (group.length - 1) / 2) * 178;
      positions[n.id] = { x: cx - nodeW / 2, y: top + row * rowH, cx, cy: top + row * rowH + nodeH / 2 };
    });
  });

  const edgeSvg = edges.map((edge) => {
    const a = positions[edge.from], b = positions[edge.to];
    if (!a || !b) return "";
    if (edge.type === "contradicts") {
      const my = Math.min(a.y, b.y) - 11;
      return `<path d="M${a.cx},${a.y} C${a.cx},${my} ${b.cx},${my} ${b.cx},${b.y}" fill="none" stroke="#ff7b8a" stroke-width="1.4" stroke-dasharray="4 3" opacity=".8"/>`;
    }
    if (edge.type === "corroborates") {
      return `<line x1="${a.cx}" y1="${a.cy}" x2="${b.cx}" y2="${b.cy}" stroke="#3a8f68" stroke-width="1" stroke-dasharray="2 4" opacity=".55"/>`;
    }
    if (edge.type === "derived_from") {
      return `<path d="M${a.cx},${a.y + nodeH} C${a.cx},${a.y + nodeH + 14} ${b.cx},${b.y - 14} ${b.cx},${b.y}" fill="none" stroke="#526477" stroke-width="1" stroke-dasharray="3 4" opacity=".7"/>`;
    }
    return "";
  }).join("");

  const nodeSvg = nodes.map((n) => {
    const p = positions[n.id];
    if (!p) return "";
    const color = SOURCE_COLORS[n.source_type] || "#8598aa";
    const value = String(n.display || "").slice(0, 20);
    const source = String(n.source_name || "").slice(0, 23);
    return `<g class="graph-node" data-evidence-id="${esc(n.id)}" tabindex="0" role="button" aria-label="${esc(n.claim_label + " " + n.display + " from " + n.source_name)}">
      <rect x="${p.x}" y="${p.y}" width="${nodeW}" height="${nodeH}" rx="7" fill="#0d1721" stroke="${color}" stroke-opacity=".55"/>
      <rect x="${p.x}" y="${p.y}" width="3" height="${nodeH}" rx="2" fill="${color}"/>
      <text x="${p.x + 11}" y="${p.y + 16}" fill="#e8eff7" font-size="9.3" font-family="sans-serif">${esc(n.claim_label.slice(0, 24))}</text>
      <text x="${p.x + 11}" y="${p.y + 29}" fill="#8598aa" font-size="8.2" font-family="monospace">${esc(value)} · ${esc(source)}</text>
    </g>`;
  }).join("");

  return `<svg viewBox="0 0 ${width} ${height}" width="100%" style="min-width:760px" role="img" aria-label="Evidence graph">
    ${claims.map((c, i) => `<line x1="16" y1="${top + i * rowH + nodeH + 12}" x2="${width - 16}" y2="${top + i * rowH + nodeH + 12}" stroke="#101b26" stroke-width="1"/>`).join("")}
    ${edgeSvg}${nodeSvg}
  </svg>`;
}

function showEvidenceDetail(id) {
  const trace = S.record && S.record.trace;
  if (!trace) return;
  const node = (trace.evidence || []).find((n) => n.id === id);
  if (!node) return;
  $$(".graph-node").forEach((g) => g.classList.toggle("selected-node", g.dataset.evidenceId === id));
  const detail = $("#evidence-detail");
  if (!detail) return;
  const parents = (node.parents || []).length ? node.parents.join(", ") : "none";
  detail.innerHTML = `
    <div><b>${esc(node.claim_label)}</b> · ${esc(node.display)} · from <b>${esc(node.source_name)}</b>
      · reliability ${pct(node.source_reliability, 1)} · extraction ${pct(node.extraction_confidence)}
      ${node.is_derived ? ' · <span class="badge">DERIVED</span>' : ""}</div>
    <div class="prov-grid">
      <div class="prov-item"><div class="prov-label">Raw reference</div><div class="prov-value">${esc(node.raw_ref)}</div></div>
      <div class="prov-item"><div class="prov-label">Method</div><div class="prov-value">${esc(node.method)}</div></div>
      <div class="prov-item"><div class="prov-label">Observed at</div><div class="prov-value">${esc(node.observed_at)}</div></div>
      <div class="prov-item"><div class="prov-label">Source type</div><div class="prov-value">${esc(node.source_type)}</div></div>
      <div class="prov-item"><div class="prov-label">Parents</div><div class="prov-value">${esc(parents)}</div></div>
      <div class="prov-item"><div class="prov-label">Derivation</div><div class="prov-value">${esc(node.provenance && node.provenance.derivation ? node.provenance.derivation : "direct observation")}</div></div>
    </div>`;
}

function renderConflictCard(t) {
  const conflicts = t.conflicts || [];
  const body = conflicts.length ? conflicts.map((c) => `
    <div class="conflict">
      <div class="conflict-top">
        <span class="conflict-title">${esc(c.claim_label)}</span>
        <span><span class="badge sev-${esc(c.severity)}">${esc(c.severity)}</span>
        <span class="badge ${c.status === "unresolved" ? "fail" : "pass"}">${c.status === "unresolved" ? "UNRESOLVED" : "RESOLVED"}</span></span>
      </div>
      <div class="conflict-values">
        ${c.values.map((v) => `<div class="cval ${v.evidence_id === c.chosen_evidence_id ? "chosen" : ""}">
          <span class="cval-source">${v.evidence_id === c.chosen_evidence_id ? "◉ " : "○ "}${esc(v.source_name)}</span>
          <span class="cval-value">${esc(v.display)}</span>
        </div>`).join("")}
      </div>
      <div class="conflict-note">${esc(c.resolution.rationale)}</div>
    </div>`).join("") : `<div class="empty-card">No conflicting evidence detected across feeds.</div>`;

  const missing = t.missing_information || [];
  return `<section class="card" id="sec-conflicts">
    <div class="card-head">
      <div><div class="card-title">Conflicting <span class="accent">evidence</span></div>
      <div class="card-sub">${conflicts.length} conflict${conflicts.length === 1 ? "" : "s"} detected</div></div>
      <div class="badge ${conflicts.some((c) => c.status === "unresolved") ? "fail" : "pass"}">${conflicts.some((c) => c.status === "unresolved") ? "review" : "consistent"}</div>
    </div>
    ${body}
  </section>`;
}

function renderMissingCard(t) {
  const missing = t.missing_information || [];
  const blocking = missing.filter((m) => m.blocking);
  const items = missing.length ? missing.map((m) => `
    <div class="missing-item">
      <div class="missing-icon">${m.blocking ? "!" : "?"}</div>
      <div><div class="missing-title">${esc(m.label)} ${m.blocking ? `<span class="badge fail">blocking</span>` : `<span class="badge">optional</span>`}</div>
      <div class="missing-why">${esc(m.why)} ${esc(m.impact)}</div></div>
    </div>`).join("") : `<div class="empty-card">No information gaps. The required file is complete.</div>`;
  return `<section class="card" id="sec-missing">
    <div class="card-head">
      <div><div class="card-title">Missing <span class="accent">information</span></div>
      <div class="card-sub">${blocking.length} blocking · ${missing.length - blocking.length} optional</div></div>
      <div class="badge ${blocking.length ? "fail" : "pass"}">${blocking.length ? "incomplete" : "complete"}</div>
    </div>
    ${items}
  </section>`;
}

function renderReasoningCard(t) {
  const steps = t.reasoning_path || [];
  const applied = steps.filter((s) => s.status === "applied");
  const maxAbs = Math.max(0.8, ...applied.map((s) => Math.abs(s.contribution)));
  const rows = steps.map((s) => {
    if (s.status !== "applied") {
      return `<tr><td><div class="rule-name">${esc(s.rule)}</div></td><td colspan="4" class="rule-skip">Skipped · ${esc(s.reason || "not available")}</td></tr>`;
    }
    const pos = s.contribution >= 0;
    const width = Math.min(48, (Math.abs(s.contribution) / maxAbs) * 48);
    const relClass = s.reliability < 0.7 ? "coral" : s.reliability < 0.85 ? "amber" : "";
    return `<tr>
      <td><div class="rule-name">${esc(s.rule)}</div><div class="rule-desc">${esc(s.description)}</div></td>
      <td><span class="mono" style="font-size:9px">${esc(s.display)}</span></td>
      <td><span class="badge">${esc(s.band)}</span></td>
      <td><span class="mono" style="font-size:9px">${pct(s.reliability, 1)}</span><div class="rel-bar ${relClass}"><i style="width:${clamp01(s.reliability) * 100}%"></i></div></td>
      <td><div class="contrib">
        <div class="contrib-bar"><i class="${pos ? "pos" : "neg"}" style="width:${width}%"></i></div>
        <span class="contrib-num ${pos ? "pos" : "neg"}">${pos ? "+" : ""}${Number(s.contribution).toFixed(2)}</span>
      </div></td>
    </tr>`;
  }).join("");
  return `<section class="card" id="sec-reasoning">
    <div class="card-head">
      <div><div class="card-title">Reasoning <span class="accent">path</span></div>
      <div class="card-sub">Every band, weight and evidence link that produced the score</div></div>
      <div class="badge">${applied.length} rules applied</div>
    </div>
    <div class="table-wrap"><table class="data reason-table">
      <thead><tr><th>Rule</th><th>Input</th><th>Band</th><th>Reliability</th><th>Contribution</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <div class="score-summary">
      <span class="score-chip">raw score <b>${Number(t.score.raw).toFixed(2)}</b></span>
      <span class="score-chip">support <b style="color:var(--mint)">+${Number(t.score.support_total).toFixed(2)}</b></span>
      <span class="score-chip">oppose <b style="color:var(--coral)">${Number(t.score.oppose_total).toFixed(2)}</b></span>
      <span class="score-chip">sigmoid(<b>${t.score.calibration_slope}</b>·raw + <b>${t.score.calibration_intercept}</b>)</span>
    </div>
  </section>`;
}

function renderUncertaintyCard(t) {
  const u = t.uncertainty;
  const lo = clamp01(u.p_good_interval_90[0]);
  const hi = clamp01(u.p_good_interval_90[1]);
  const p = clamp01(u.p_good);
  const conflictPenalty = clamp01(u.conflict_penalty / 0.55);
  const meters = [
    ["Source reliability", u.avg_reliability, "", pct(u.avg_reliability, 1)],
    ["Coverage", u.coverage, u.coverage < 0.9 ? "amber" : "", pct(u.coverage)],
    ["Extraction", u.avg_extraction, "", pct(u.avg_extraction)],
    ["Conflict penalty", 1 - conflictPenalty, conflictPenalty > 0 ? "coral" : "", pct(u.conflict_penalty)],
  ];
  return `<section class="card" id="sec-uncertainty">
    <div class="card-head">
      <div><div class="card-title">Uncertainty <span class="accent">estimate</span></div>
      <div class="card-sub">Calibrated with state v${u.calibration_version} · n_eff ${u.effective_sample_size}</div></div>
      <div class="badge">${pct(u.uncertainty)} uncertainty</div>
    </div>
    <div class="interval">
      <div class="interval-track">
        <div class="interval-range" style="left:${lo * 100}%;width:${Math.max(1, (hi - lo) * 100)}%"></div>
        <div class="interval-marker" style="left:${p * 100}%"><span>${pct(p)}</span></div>
      </div>
      <div class="interval-labels"><span>0%</span><span>50%</span><span>100%</span></div>
    </div>
    ${meters.map(([label, value, cls, text]) => `
      <div class="meter-row"><span class="meter-label">${esc(label)}</span>
        <span class="meter"><i class="${cls}" style="width:${clamp01(value) * 100}%"></i></span>
        <span class="meter-val">${esc(text)}</span></div>`).join("")}
    <p class="section-note">${esc(u.interpretation)}</p>
  </section>`;
}

function renderPolicyCard(t) {
  const gates = t.policy_constraints || [];
  const failed = gates.filter((g) => g.status === "fail").length;
  return `<section class="card" id="sec-policy">
    <div class="card-head">
      <div><div class="card-title">Policy <span class="accent">constraints</span></div>
      <div class="card-sub">${esc(t.engine.policy_name)} · v${esc(t.engine.policy_version)}</div></div>
      <div class="badge ${failed ? "fail" : "pass"}">${failed ? failed + " failing" : "all pass"}</div>
    </div>
    ${gates.map((g) => `
      <div class="gate">
        <div class="gate-icon ${g.status}">${g.status === "pass" ? "✓" : "!"}</div>
        <div class="gate-body">
          <div class="gate-title">${esc(g.title)} <span class="gate-id">${esc(g.id)}</span></div>
          <div class="gate-detail">${esc(g.detail)}</div>
          <div class="gate-effect">effect: ${esc(g.effect)} · ${esc(g.severity)}</div>
        </div>
      </div>`).join("")}
  </section>`;
}

function renderDecisionCard(t) {
  const d = t.decision;
  const p = clamp01(t.uncertainty.p_good);
  const th = d.thresholds || {};
  const segments = [
    [0, th.escalate || 0.5, "#ff7b8a"],
    [th.escalate || 0.5, th.conditions || 0.64, "#7cc7ff"],
    [th.conditions || 0.64, th.approve || 0.78, "#ffcf6b"],
    [th.approve || 0.78, 1, "#7ef0b2"],
  ];
  return `<section class="card" id="sec-decision">
    <div class="card-head">
      <div><div class="card-title">Decision <span class="accent">assembly</span></div>
      <div class="card-sub">${esc(d.decided_by)}${d.gate_id ? " · " + esc(d.gate_id) : ""}</div></div>
      ${badge(d.outcome)}
    </div>
    <p class="section-note" style="font-size:11px;color:var(--text)">${esc(d.rationale)}</p>
    <div class="outcome-result" style="margin-top:12px">
      <div class="result-tile"><div class="result-label">Recommended limit</div><div class="result-value">${d.recommended_limit == null ? "—" : money(d.recommended_limit)}</div></div>
      <div class="result-tile"><div class="result-label">Expected loss</div><div class="result-value">${d.expected_loss_usd == null ? "—" : money(d.expected_loss_usd)}</div></div>
      <div class="result-tile"><div class="result-label">Current / requested</div><div class="result-value" style="font-size:10px">${money(d.current_limit)} → ${money(d.requested_limit)}</div></div>
      <div class="result-tile"><div class="result-label">Human review</div><div class="result-value" style="font-size:10px">${d.requires_human ? "required" : "not required"}</div></div>
    </div>
    <p class="section-note">${esc(d.limit_rationale)}</p>
    <div class="threshold-map">
      <div class="threshold-bar">
        ${segments.map(([a, b, color]) => `<div class="threshold-seg" style="width:${Math.max(0, (b - a) * 100)}%;background:${color};opacity:.55"></div>`).join("")}
      </div>
      <div class="threshold-markers">
        <div class="threshold-p" style="left:${p * 100}%"></div>
        <span class="threshold-tick" style="left:${(th.escalate || 0.5) * 100}%">escalate ${pct(th.escalate)}</span>
        <span class="threshold-tick" style="left:${(th.conditions || 0.64) * 100}%">conditions ${pct(th.conditions)}</span>
        <span class="threshold-tick" style="left:${(th.approve || 0.78) * 100}%">approve ${pct(th.approve)}</span>
      </div>
    </div>
  </section>`;
}

function renderCounterfactualCard(t) {
  const flips = t.counterfactuals || [];
  return `<section class="card">
    <div class="card-head">
      <div><div class="card-title">Decision <span class="accent">boundaries</span></div>
      <div class="card-sub">Minimal changes that would flip the score-path verdict</div></div>
      <div class="badge">${flips.length} flips</div>
    </div>
    ${flips.length ? flips.map((f) => `
      <div class="cf-item">
        <span class="cf-arrow">→</span>
        <div class="cf-text">If <b>${esc(f.claim_label)}</b> moved ${f.direction} from <b>${esc(f.current_display)}</b> to <b>${esc(f.flip_display)}</b>, decision becomes <b style="color:${actionColor(f.result)}">${esc(ACTION_LABELS[f.result] || f.result)}</b>.</div>
      </div>`).join("") : `<div class="empty-card">No score-path flip found within the tested ranges.</div>`}
    <p class="section-note">${esc((t.counterfactual_notes || []).slice(-1)[0] || "")}</p>
  </section>`;
}

function renderOutcomeCard(t, record) {
  const outcome = record.outcome;
  if (outcome) {
    const a = outcome.attribution || {};
    const causes = a.causes || [];
    const learning = outcome.learning || {};
    return `<section class="card" id="sec-outcome">
      <div class="card-head">
        <div><div class="card-title">Post-decision <span class="accent">outcome</span></div>
        <div class="card-sub">Observed ${esc(fmtDate(outcome.observed_at))} · ${esc(outcome.id)}</div></div>
        ${outcomeBadge(outcome.actual_outcome)}
      </div>
      <div class="outcome-result">
        <div class="result-tile"><div class="result-label">Predicted p(good)</div><div class="result-value">${pct(a.predicted_probability)}</div></div>
        <div class="result-tile"><div class="result-label">Outcome label</div><div class="result-value">${a.actual_label == null ? "unlabelled" : a.actual_label === 1 ? "good" : "bad"}</div></div>
        <div class="result-tile"><div class="result-label">Action correct</div><div class="result-value">${a.action_correct == null ? "n/a" : a.action_correct ? "yes" : "no"}</div></div>
        <div class="result-tile"><div class="result-label">Brier</div><div class="result-value">${outcome.brier == null ? "—" : Number(outcome.brier).toFixed(3)}</div></div>
      </div>
      <div class="attr-list">
        <div class="card-sub" style="margin-top:12px">Error attribution · primary <b style="color:var(--text)">${esc(CAUSE_LABELS[a.primary] || a.primary || "—")}</b></div>
        ${causes.length ? causes.map((c) => `
          <div class="attr-item">
            <div class="attr-top"><span class="attr-code">${esc(c.code)}</span><span class="attr-score">${Number(c.score).toFixed(2)}</span></div>
            <div class="attr-bar"><i style="width:${clamp01(c.score) * 100}%"></i></div>
            <div class="faint" style="font-size:8.5px;margin-top:3px">${esc(c.detail)}</div>
          </div>`).join("") : `<div class="section-note">No material error signal.</div>`}
      </div>
      <div class="learn-box">
        <b>Engine learned.</b> ${esc(learning.summary || "State updated from outcome feedback.")}<br>
        Attribution: ${esc(a.summary || "")}${outcome.notes ? "<br>Notes: " + esc(outcome.notes) : ""}
      </div>
    </section>`;
  }

  const template = record.outcome_template || {};
  const gt = template.ground_truth ? JSON.stringify(template.ground_truth, null, 2) : "{}";
  const defaultOutcome = template.actual_outcome || "GOOD";
  return `<section class="card" id="sec-outcome">
    <div class="card-head">
      <div><div class="card-title">Post-decision <span class="accent">outcome</span></div>
      <div class="card-sub">Record ground truth to attribute error and update future confidence</div></div>
      <div class="badge">awaiting</div>
    </div>
    <form id="outcome-form" class="outcome-box" onsubmit="return false">
      <div class="form-row">
        <div class="field" style="margin-top:0">
          <label>Actual outcome</label>
          <select name="actual_outcome">
            ${Object.keys(OUTCOME_LABELS).map((o) => `<option value="${o}" ${o === defaultOutcome ? "selected" : ""}>${esc(OUTCOME_LABELS[o])}</option>`).join("")}
          </select>
        </div>
        <div class="field" style="margin-top:0">
          <label>Notes</label>
          <input type="text" name="notes" value="${esc(template.notes || "")}" placeholder="Observed behaviour, timeline, review notes">
        </div>
      </div>
      <div class="field">
        <label>Ground truth claims (JSON, optional but needed for source learning)</label>
        <textarea name="ground_truth" spellcheck="false">${esc(gt)}</textarea>
      </div>
      <button type="button" class="submit-btn" data-action="submit-outcome" data-id="${esc(t.trace_id)}">Record outcome &amp; update engine</button>
      <div class="faint" style="font-size:8.5px;margin-top:7px">Ground truth updates source reliability. The outcome updates calibration, rule weights, and appends a versioned learning event to the ledger.</div>
    </form>
  </section>`;
}

function renderJsonCard(t) {
  const json = JSON.stringify(t, null, 2);
  return `<section class="card">
    <details class="json-details">
      <summary>
        <span>Machine-readable decision trace</span>
        <span class="badge">${esc(t.schema_version)}</span>
        <span class="badge">${(json.length / 1024).toFixed(1)} KB</span>
        <span class="json-toolbar" style="margin-left:auto">
          <button class="mini-btn" data-action="copy-trace">Copy</button>
          <button class="mini-btn" data-action="download-trace">Download</button>
        </span>
      </summary>
      <pre class="json" id="trace-json">${esc(json)}</pre>
    </details>
  </section>`;
}

function hexToRgba(hex, alpha) {
  const h = hex.replace("#", "");
  const n = parseInt(h, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}

function updateGraphSelection() {
  const detail = $("#evidence-detail");
  if (detail) detail.textContent = "Select a node to inspect its provenance chain.";
}

/* ------------------------------------------------------------------ */
/* Report modal                                                        */
/* ------------------------------------------------------------------ */
function showReportModal() {
  const report = S.report;
  if (!report) return;
  const fresh = report.fresh_case;
  const metrics = report.metrics || {};
  const steps = report.steps || [];
  const deltas = report.source_deltas || [];
  const root = $("#modal-root");
  root.innerHTML = `
    <div class="modal-backdrop" data-action="close-modal">
      <div class="modal">
        <div class="modal-head">
          <div>
            <div class="eyebrow">OUTCOME FEEDBACK · DEMO REPORT</div>
            <h2>Learning changed the next decision.</h2>
            <p>${steps.length} historical decisions → outcomes → attribution → recalibration → fresh case.</p>
          </div>
          <button class="modal-close" data-action="close-modal">ESC</button>
        </div>

        ${fresh ? `
        <div class="report-box" style="margin-bottom:14px">
          <h4>Fresh conflict case · ${esc(fresh.case_name)}</h4>
          <div class="compare">
            <div class="compare-side">
              <div class="when">before learning</div>
              <div class="what">${esc(ACTION_LABELS[fresh.pre_learning.decision] || fresh.pre_learning.decision)}</div>
              <div class="prob">p ${pct(fresh.pre_learning.p_good)} · confidence ${pct(fresh.pre_learning.confidence)}</div>
            </div>
            <div class="compare-arrow">→</div>
            <div class="compare-side">
              <div class="when">after learning</div>
              <div class="what" style="color:var(--mint)">${esc(ACTION_LABELS[fresh.post_learning.decision] || fresh.post_learning.decision)}</div>
              <div class="prob">p ${pct(fresh.post_learning.p_good)} · confidence ${pct(fresh.post_learning.confidence)}</div>
            </div>
          </div>
          <div class="section-note">Source priors updated by outcome attribution; the same bureau conflict is now ${esc(fresh.post_learning.conflicts.map((c) => c.status).join(", ") || "absent")}.</div>
        </div>` : ""}

        <div class="report-grid">
          <div class="report-box">
            <h4>Historical decisions</h4>
            ${steps.map((s) => `<div class="report-step">
              <span class="name">${esc(s.case_name)}</span>
              <span class="verdict" style="color:${actionColor(s.decision)}">${esc(ACTION_LABELS[s.decision] || s.decision)}</span>
              <span class="sub">p ${pct(s.p_good)} → ${esc(s.actual_outcome)} · attribution ${esc(CAUSE_LABELS[s.attribution] || s.attribution)} · v${s.state_version_after}</span>
            </div>`).join("")}
          </div>
          <div class="report-box">
            <h4>Learning signal</h4>
            ${deltas.slice(0, 6).map((d) => `<div class="attr-row">
              <span class="code">${esc(d.name)}</span>
              <span class="num" style="color:${d.delta < 0 ? "var(--coral)" : "var(--mint)"}">${pct(d.before, 1)} → ${pct(d.after, 1)}</span>
            </div>`).join("") || `<div class="chart-empty">No source changes.</div>`}
            <div class="attr-row" style="margin-top:8px"><span class="code">calibration slope</span><span class="num">${Number(report.calibration.before.slope).toFixed(2)} → ${Number(report.calibration.after.slope).toFixed(2)}</span></div>
            <div class="attr-row"><span class="code">calibration intercept</span><span class="num">${Number(report.calibration.before.intercept).toFixed(2)} → ${Number(report.calibration.after.intercept).toFixed(2)}</span></div>
            <div class="attr-row"><span class="code">Brier</span><span class="num">${metrics.brier == null ? "—" : Number(metrics.brier).toFixed(3)}</span></div>
            <div class="attr-row"><span class="code">Brier after recalibration</span><span class="num" style="color:var(--mint)">${report.recalibration && report.recalibration.brier_after != null ? Number(report.recalibration.brier_after).toFixed(3) : "—"}</span></div>
            <div class="attr-row"><span class="code">ledger</span><span class="num" style="color:var(--mint)">${report.ledger.valid ? "valid" : "FAILED"}</span></div>
          </div>
        </div>

        <div class="modal-actions">
          <button class="cta secondary" data-action="close-modal">Close</button>
          ${fresh ? `<button class="cta" data-action="open-report-trace" data-id="${esc(fresh.post_learning.trace_id)}">Open fresh trace</button>` : ""}
        </div>
      </div>
    </div>`;
  document.body.style.overflow = "hidden";
}

function closeModal() {
  $("#modal-root").innerHTML = "";
  document.body.style.overflow = "";
}

/* ------------------------------------------------------------------ */
/* Trace export                                                        */
/* ------------------------------------------------------------------ */
async function copyTrace() {
  if (!S.record) return;
  const text = JSON.stringify(S.record.trace, null, 2);
  try {
    await navigator.clipboard.writeText(text);
    toast("Trace copied to clipboard", "ok");
  } catch (err) {
    toast("Clipboard unavailable; use Download instead", "err");
  }
}

function downloadTrace() {
  if (!S.record) return;
  const blob = new Blob([JSON.stringify(S.record.trace, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = S.record.trace.trace_id + ".json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  toast("Trace downloaded", "ok");
}
