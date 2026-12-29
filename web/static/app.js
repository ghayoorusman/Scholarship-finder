/* Scholarship Finder Dashboard Client */

const state = {
  tab: "dashboard",
  students: [],
  runs: [],
  schedule: null,
  settings: null,
  runStatus: null,
  selectedRunStudentIds: new Set(),
  runStudentInitialized: false,
  lastStatus: "idle",
};

const TAB_META = {
  dashboard: ["Overview", "Run eligibility checks across your student roster and review live logs."],
  students: ["Students", "Manage student profiles individually or import a CSV/JSON roster."],
  results: ["Results", "Inspect saved opportunities, filter by student, and audit rejected listings."],
  schedule: ["Auto Schedule", "Set a custom repeat cadence—minutes, hours, daily, days, or weekly."],
};

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function initials(name) {
  const parts = String(name || "?").trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p.charAt(0).toUpperCase()).join("") || "?";
}

function toast(msg, kind = "ok") {
  const stack = document.getElementById("toast-stack");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatElapsed(startedIso, finishedIso) {
  if (!startedIso) return "—";
  const start = new Date(startedIso).getTime();
  const end = finishedIso ? new Date(finishedIso).getTime() : Date.now();
  const sec = Math.max(0, Math.floor((end - start) / 1000));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

function describeSchedule(s) {
  if (!s) return "—";
  const mode = s.mode || "weekly";
  const n = Math.max(1, parseInt(s.interval || 1, 10) || 1);
  const t = s.time || "09:00";
  const dayCap = (s.day_of_week || "monday").charAt(0).toUpperCase() + (s.day_of_week || "monday").slice(1);
  if (mode === "minutes") return `Every ${n} min`;
  if (mode === "hours") return `Every ${n} hr${n === 1 ? "" : "s"}`;
  if (mode === "daily") return `Daily · ${t}`;
  if (mode === "days") return `Every ${n}d · ${t}`;
  return `${dayCap} · ${t}`;
}

// ---------------- Navigation ----------------

function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tab}`);
  });
  const [title, subtitle] = TAB_META[tab] || TAB_META.dashboard;
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = subtitle;
}

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

// ---------------- Data Loading ----------------

async function loadAll() {
  try {
    const [studentsRes, resultsRes, schedRes, settingsRes, statusRes] = await Promise.all([
      api("/api/students"),
      api("/api/results"),
      api("/api/schedule"),
      api("/api/settings"),
      api("/api/run/status"),
    ]);
    state.students = studentsRes.students || [];
    state.runs = resultsRes.runs || [];
    state.schedule = schedRes;
    state.settings = settingsRes;
    state.runStatus = statusRes;

    if (!state.runStudentInitialized) {
      state.selectedRunStudentIds = new Set(
        state.students.filter((s) => s.active).map((s) => s.id)
      );
      state.runStudentInitialized = true;
    }

    renderSettings();
    renderStudents();
    renderRunSelectors();
    renderMetrics();
    renderResultsFilters();
    renderResults();
    renderSchedule();
    renderRunStatus();
  } catch (err) {
    toast(`Failed to load data: ${err.message}`, "err");
  }
}

async function refreshStudents() {
  const res = await api("/api/students");
  state.students = res.students || [];
  const validIds = new Set(state.students.map((s) => s.id));
  for (const id of Array.from(state.selectedRunStudentIds)) {
    if (!validIds.has(id)) state.selectedRunStudentIds.delete(id);
  }
  renderStudents();
  renderRunSelectors();
  renderScheduleStudentChecks();
  renderMetrics();
}

async function refreshResults() {
  const res = await api("/api/results");
  state.runs = res.runs || [];
  renderResultsFilters();
  renderResults();
  renderMetrics();
}

// ---------------- Rendering ----------------

function renderSettings() {
  const s = state.settings;
  if (!s) return;
  document.getElementById("env-health").innerHTML = `
    <div class="health-row"><span class="dot ${s.gemini_configured ? "ok" : "err"}"></span> Gemini: ${s.gemini_configured ? "Connected" : "Missing"}</div>
    <div class="health-row"><span class="dot ${s.serper_configured ? "ok" : "warn"}"></span> Serper: ${s.serper_configured ? "Connected" : "Optional"}</div>
    <div class="health-row"><span class="dot ${s.email_configured ? "ok" : "warn"}"></span> Email (${esc(s.email_method)}): ${s.email_configured ? "Ready" : "Off"}</div>
  `;
  document.getElementById("metric-sources").textContent = s.source_count ?? 27;
  document.getElementById("metric-sources-hint").textContent = `${s.fixed_source_count ?? 0} fixed · ${s.search_source_count ?? 0} search`;
}

function renderMetrics() {
  const activeCount = state.students.filter((s) => s.active).length;
  document.getElementById("metric-students").textContent = activeCount;
  document.getElementById("metric-students-hint").textContent = `${state.students.length} total uploaded`;
  document.getElementById("nav-student-count").textContent = state.students.length;

  const latest = state.runs[0];
  if (latest) {
    const totalMatches = (latest.student_results || []).reduce((acc, r) => acc + (r.passed_count || 0), 0);
    const totalNew = (latest.student_results || []).reduce((acc, r) => acc + (r.new_count || 0), 0);
    document.getElementById("metric-matches").textContent = totalMatches;
    document.getElementById("metric-matches-hint").textContent = `${totalNew} new in last run`;
    document.getElementById("nav-result-count").textContent = totalMatches;
  } else {
    document.getElementById("metric-matches").textContent = "—";
    document.getElementById("metric-matches-hint").textContent = "No runs yet";
    document.getElementById("nav-result-count").textContent = "0";
  }

  const sched = state.schedule;
  const dot = document.getElementById("nav-sched-dot");
  const metricBtn = document.getElementById("metric-sched-toggle-btn");
  if (sched && sched.enabled) {
    document.getElementById("metric-schedule").textContent = describeSchedule(sched);
    document.getElementById("metric-schedule-hint").textContent = sched.next_run_at
      ? `Next: ${formatDateTime(sched.next_run_at)}`
      : "Active";
    metricBtn.textContent = "Pause";
    metricBtn.className = "btn btn-xs btn-danger";
    dot.classList.add("on");
  } else {
    document.getElementById("metric-schedule").textContent = "Paused";
    document.getElementById("metric-schedule-hint").textContent = sched
      ? `Timer: ${describeSchedule(sched)}`
      : "Configure schedule";
    metricBtn.textContent = "Resume";
    metricBtn.className = "btn btn-xs btn-ghost";
    dot.classList.remove("on");
  }
}

function renderRunSelectors() {
  const container = document.getElementById("run-student-list");
  if (!state.students.length) {
    container.innerHTML = `<div style="padding:14px;color:var(--ink-3);font-size:13px;">No students configured yet. Add one in Students.</div>`;
    return;
  }
  container.innerHTML = state.students
    .map((s) => {
      const checked = state.selectedRunStudentIds.has(s.id) ? "checked" : "";
      return `
        <label class="stu-check-row">
          <input type="checkbox" data-run-stu="${esc(s.id)}" ${checked} />
          <span><strong>${esc(s.name)}</strong></span>
          <span class="meta">${esc(s.nationality)} · ${esc(s.degree_level)}</span>
        </label>
      `;
    })
    .join("");
  container.querySelectorAll("input[data-run-stu]").forEach((cb) => {
    cb.addEventListener("change", () => {
      if (cb.checked) state.selectedRunStudentIds.add(cb.dataset.runStu);
      else state.selectedRunStudentIds.delete(cb.dataset.runStu);
    });
  });
}

function renderStudents() {
  const list = document.getElementById("students-grid");
  if (!state.students.length) {
    list.innerHTML = `
      <div class="empty-state" style="border:none;">
        <strong>No students in roster</strong>
        <div>Upload a CSV/JSON file above or click Add Student.</div>
      </div>
    `;
    return;
  }
  list.innerHTML = state.students
    .map((s) => `
      <div class="roster-row ${s.active ? "" : "inactive"}">
        <div class="avatar">${esc(initials(s.name))}</div>
        <div>
          <div class="roster-name">
            <span>${esc(s.name)}</span>
            <span class="tag ${s.active ? "ok" : ""}">${s.active ? "Active" : "Paused"}</span>
          </div>
          <div class="roster-sub">${esc(s.email || "No email address")}</div>
        </div>
        <div class="roster-meta">
          <div>${esc(s.nationality)} · ${esc(s.degree_level)} · ${esc(s.major)}</div>
          <div style="color:var(--ink-3);font-size:12px;">${esc(s.university || s.semester)} · ${s.seen_count || 0} seen</div>
        </div>
        <div class="roster-actions">
          <button class="btn btn-ghost btn-sm" data-run-one="${esc(s.id)}" type="button">Run</button>
          <button class="btn btn-ghost btn-sm" data-edit-stu="${esc(s.id)}" type="button">Edit</button>
          <button class="btn btn-ghost btn-sm" data-reset-seen="${esc(s.id)}" type="button">Reset</button>
          <button class="btn btn-danger btn-sm" data-del-stu="${esc(s.id)}" type="button">Delete</button>
        </div>
      </div>
    `)
    .join("");

  list.querySelectorAll("[data-edit-stu]").forEach((b) =>
    b.addEventListener("click", () => openStudentModal(b.dataset.editStu))
  );
  list.querySelectorAll("[data-del-stu]").forEach((b) =>
    b.addEventListener("click", () => handleDeleteStudent(b.dataset.delStu))
  );
  list.querySelectorAll("[data-reset-seen]").forEach((b) =>
    b.addEventListener("click", () => handleResetSeen(b.dataset.resetSeen))
  );
  list.querySelectorAll("[data-run-one]").forEach((b) =>
    b.addEventListener("click", () => startRun([b.dataset.runOne]))
  );
}

function renderRunStatus() {
  const st = state.runStatus;
  if (!st) return;

  const isRunning = st.status === "running";
  const pill = document.getElementById("global-status-pill");
  pill.className = `status-pill ${st.status}`;
  pill.textContent = st.status;

  document.getElementById("start-run-btn").classList.toggle("hidden", isRunning);
  document.getElementById("stop-run-btn").classList.toggle("hidden", !isRunning);
  const qbtn = document.getElementById("quick-run-btn");
  qbtn.disabled = isRunning;
  qbtn.querySelector("span").textContent = isRunning ? "Running…" : "Run Now";

  document.getElementById("progress-message").textContent = st.message || "Ready.";
  document.getElementById("progress-phase").textContent = `Phase: ${st.phase || "idle"}`;
  document.getElementById("progress-student").textContent = st.current_student
    ? `Student: ${st.current_student} (${st.student_index}/${st.student_total})`
    : "Student: —";
  document.getElementById("progress-elapsed").textContent = `Elapsed: ${formatElapsed(st.started_at, st.finished_at)}`;

  let pct = 0;
  if (st.status === "completed") pct = 100;
  else if (st.phase === "search" && st.total > 0) pct = Math.round((st.current / st.total) * 30);
  else if (st.phase === "filter" && st.total > 0 && st.student_total > 0) {
    const share = 65 / st.student_total;
    const done = Math.max(0, (st.student_index || 1) - 1);
    pct = Math.round(30 + done * share + (st.current / st.total) * share);
  } else if (st.phase === "notify") pct = 96;
  pct = Math.max(0, Math.min(100, pct));

  document.getElementById("progress-fill").style.width = `${pct}%`;
  document.getElementById("progress-pct").textContent = `${pct}%`;

  const logBox = document.getElementById("run-logs");
  if (st.logs && st.logs.length) {
    const atBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 40;
    logBox.innerHTML = st.logs.map((line) => `<div class="log-line">${esc(line)}</div>`).join("");
    if (atBottom) logBox.scrollTop = logBox.scrollHeight;
  } else {
    logBox.innerHTML = `<div class="log-empty">Execution logs will stream here during a run.</div>`;
  }

  if (state.lastStatus === "running" && !isRunning) {
    refreshResults();
    refreshStudents();
    if (st.status === "completed") toast("Run completed. View results in the Results tab.", "ok");
    else if (st.status === "error") toast(`Run error: ${st.error}`, "err");
    else if (st.status === "cancelled") toast("Run cancelled.", "err");
  }
  state.lastStatus = st.status;
}

function renderResultsFilters() {
  const runSel = document.getElementById("run-select");
  const prevRunId = runSel.value;
  if (!state.runs.length) {
    runSel.innerHTML = `<option value="">No runs yet</option>`;
    document.getElementById("result-student-select").innerHTML = `<option value="all">All students</option>`;
    return;
  }
  runSel.innerHTML = state.runs
    .map((r) => `<option value="${esc(r.id)}">${esc(formatDateTime(r.started_at))} · ${esc(r.trigger)} · ${esc(r.status)}</option>`)
    .join("");
  if (prevRunId && state.runs.some((r) => r.id === prevRunId)) runSel.value = prevRunId;
  populateResultStudentSelect();
}

function populateResultStudentSelect() {
  const runId = document.getElementById("run-select").value;
  const run = state.runs.find((r) => r.id === runId);
  const stuSel = document.getElementById("result-student-select");
  const prev = stuSel.value;
  const opts = [`<option value="all">All students</option>`];
  if (run && run.student_results) {
    run.student_results.forEach((sr) => {
      opts.push(`<option value="${esc(sr.student_id)}">${esc(sr.student_name)} (${sr.passed_count})</option>`);
    });
  }
  stuSel.innerHTML = opts.join("");
  if (prev && Array.from(stuSel.options).some((o) => o.value === prev)) stuSel.value = prev;
}

function renderResults() {
  const grid = document.getElementById("results-grid");
  const summaryBar = document.getElementById("run-summary-bar");
  const runId = document.getElementById("run-select").value;
  const stuFilter = document.getElementById("result-student-select").value;
  const viewMode = document.getElementById("result-view-select").value;
  const q = document.getElementById("result-search").value.trim().toLowerCase();

  const run = state.runs.find((r) => r.id === runId);
  if (!run) {
    summaryBar.classList.add("hidden");
    grid.innerHTML = `
      <div class="empty-state">
        <strong>No saved runs yet</strong>
        <div>Start a run from Overview to save matched and rejected opportunities here.</div>
      </div>
    `;
    return;
  }

  const sResults = (run.student_results || []).filter(
    (sr) => stuFilter === "all" || sr.student_id === stuFilter
  );
  const totalPassed = sResults.reduce((a, r) => a + (r.passed_count || 0), 0);
  const totalNew = sResults.reduce((a, r) => a + (r.new_count || 0), 0);
  const totalRej = sResults.reduce((a, r) => a + (r.rejected_count || 0), 0);

  summaryBar.classList.remove("hidden");
  summaryBar.innerHTML = `
    <span><strong>Scraped:</strong> ${run.scraped_count || 0}</span>
    <span><strong>Eligible:</strong> ${totalPassed}</span>
    <span><strong>New:</strong> ${totalNew}</span>
    <span><strong>Rejected:</strong> ${totalRej}</span>
    <span><strong>Trigger:</strong> ${esc(run.trigger)}</span>
    <span><strong>Email:</strong> ${sResults.map((r) => `${esc(r.student_name)}: ${esc(r.email_status || "—")}`).join(" · ")}</span>
  `;

  if (viewMode === "rejected") {
    const items = [];
    sResults.forEach((sr) => {
      (sr.rejected || []).forEach((rej) => {
        const hay = `${rej.title} ${rej.reason} ${sr.student_name}`.toLowerCase();
        if (!q || hay.includes(q)) items.push({ ...rej, student_name: sr.student_name });
      });
    });
    if (!items.length) {
      grid.innerHTML = `<div class="empty-state"><strong>No rejected items</strong><div>Nothing matched your filter.</div></div>`;
      return;
    }
    grid.innerHTML = items
      .map((item) => `
        <div class="rejected-row">
          <div>
            <div class="rej-title">${esc(item.title)} <span class="tag">${esc(item.student_name)}</span></div>
            <div class="rej-reason">${esc(item.reason)}</div>
          </div>
          ${item.url ? `<a class="btn btn-ghost btn-sm" href="${esc(item.url)}" target="_blank" rel="noopener">Open</a>` : ""}
        </div>
      `)
      .join("");
    return;
  }

  const cards = [];
  sResults.forEach((sr) => {
    (sr.opportunities || []).forEach((opp) => {
      if (viewMode === "new" && !opp.is_new) return;
      const hay = `${opp.program_name} ${opp.organization} ${opp.field} ${opp.location} ${opp.description} ${sr.student_name}`.toLowerCase();
      if (q && !hay.includes(q)) return;
      cards.push({ ...opp, student_name: sr.student_name });
    });
  });

  if (!cards.length) {
    grid.innerHTML = `<div class="empty-state"><strong>No matches found</strong><div>Try changing the student or search filter.</div></div>`;
    return;
  }

  grid.innerHTML = cards
    .map((o) => {
      const urg = String(o.urgency || "").toLowerCase();
      const urgTag = urg === "high" ? `<span class="tag err">Urgent</span>`
        : urg === "medium" ? `<span class="tag warn">Approaching</span>` : "";
      const legit = String(o.legitimacy_score || "").toLowerCase();
      const applyUrl = o.application_url || o.url;
      return `
        <article class="opp-card ${o.is_new ? "new-item" : ""}">
          <div class="opp-main">
            <div class="tag-row">
              ${o.is_new ? `<span class="tag ok">New</span>` : `<span class="tag">Seen</span>`}
              ${urgTag}
              <span class="tag info">${esc(o.field || "CS")}</span>
              <span class="tag ${legit === "high" ? "ok" : "warn"}">${esc(legit || "medium")} trust</span>
              <span class="tag">${esc(o.student_name)}</span>
            </div>
            <div>
              <div class="opp-title">${esc(o.program_name || o.title)}</div>
              <div class="opp-org">${esc(o.organization || "Organization not specified")}${o.opportunity_type ? ` · ${esc(o.opportunity_type)}` : ""}</div>
            </div>
            <div class="opp-desc">${esc(o.description || "")}</div>
            <div class="opp-reason"><strong>Eligibility:</strong> ${esc(o.reasoning || o.eligibility_summary || "")}</div>
          </div>
          <div class="opp-side">
            <div class="opp-fact"><strong>Deadline</strong>${esc(o.deadline || "Not specified")}</div>
            <div class="opp-fact"><strong>Location</strong>${esc(o.location || "Not specified")}</div>
            <div class="opp-fact"><strong>Duration</strong>${esc(o.duration || "Not specified")}</div>
            <div class="opp-fact"><strong>Funding</strong>${esc(o.funding_details || "Not specified")}</div>
            <div class="opp-actions">
              ${o.url ? `<a class="btn btn-ghost btn-sm" href="${esc(o.url)}" target="_blank" rel="noopener">Info Page</a>` : ""}
              ${applyUrl && applyUrl !== o.url ? `<a class="btn btn-primary btn-sm" href="${esc(applyUrl)}" target="_blank" rel="noopener">Apply</a>` : ""}
            </div>
          </div>
        </article>
      `;
    })
    .join("");
}

function updateScheduleModeFields() {
  const mode = document.getElementById("sched-mode").value;
  document.querySelectorAll("#sched-mode-seg .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });

  const intervalWrap = document.getElementById("sched-interval-wrap");
  const intervalLabel = document.getElementById("sched-interval-label");
  const dayWrap = document.getElementById("sched-day-wrap");
  const timeWrap = document.getElementById("sched-time-wrap");

  intervalWrap.classList.toggle("hidden", !["minutes", "hours", "days"].includes(mode));
  dayWrap.classList.toggle("hidden", mode !== "weekly");
  timeWrap.classList.toggle("hidden", ["minutes", "hours"].includes(mode));

  if (mode === "minutes") intervalLabel.textContent = "Every X minutes";
  else if (mode === "hours") intervalLabel.textContent = "Every X hours";
  else if (mode === "days") intervalLabel.textContent = "Every X days";

  const preview = describeSchedule({
    mode,
    interval: document.getElementById("sched-interval").value,
    day_of_week: document.getElementById("sched-day").value,
    time: document.getElementById("sched-time").value,
  });
  document.getElementById("sched-preview").textContent = `Runs: ${preview}`;
}

function renderSchedule() {
  const s = state.schedule;
  if (!s) return;
  document.getElementById("sched-enabled").checked = Boolean(s.enabled);
  document.getElementById("sched-mode").value = s.mode || "weekly";
  document.getElementById("sched-interval").value = s.interval || 1;
  document.getElementById("sched-day").value = s.day_of_week || "monday";
  document.getElementById("sched-time").value = s.time || "09:00";
  document.getElementById("sched-email").checked = Boolean(s.send_email);

  document.getElementById("sched-state-label").textContent = s.enabled ? "Active" : "Paused";
  document.getElementById("sched-freq-label").textContent = describeSchedule(s);
  document.getElementById("sched-next-label").textContent = s.next_run_at ? formatDateTime(s.next_run_at) : "—";
  document.getElementById("sched-last-label").textContent = s.last_run_at ? formatDateTime(s.last_run_at) : "Never";

  const prBtn = document.getElementById("sched-pause-resume-btn");
  prBtn.textContent = s.enabled ? "Pause" : "Resume";
  prBtn.className = s.enabled ? "btn btn-danger" : "btn btn-primary";

  updateScheduleModeFields();
  renderScheduleStudentChecks();
}

function renderScheduleStudentChecks() {
  const container = document.getElementById("sched-student-list");
  const selectedIds = new Set((state.schedule && state.schedule.student_ids) || []);
  if (!state.students.length) {
    container.innerHTML = `<div style="padding:14px;color:var(--ink-3);font-size:13px;">No students configured yet.</div>`;
    return;
  }
  container.innerHTML = state.students
    .map((s) => `
      <label class="stu-check-row">
        <input type="checkbox" data-sched-stu="${esc(s.id)}" ${selectedIds.has(s.id) ? "checked" : ""} />
        <span><strong>${esc(s.name)}</strong></span>
        <span class="meta">${s.active ? "Active" : "Paused"}</span>
      </label>
    `)
    .join("");
}

// ---------------- Actions ----------------

async function startRun(explicitIds = null) {
  const ids = explicitIds || Array.from(state.selectedRunStudentIds);
  if (!ids.length) {
    toast("Select at least one student to check.", "err");
    return;
  }
  const sendEmail = document.getElementById("run-send-email").checked;
  try {
    await api("/api/run", {
      method: "POST",
      body: JSON.stringify({ student_ids: ids, send_email: sendEmail }),
    });
    switchTab("dashboard");
    toast("Run started.", "ok");
    pollStatus();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function stopRun() {
  try {
    await api("/api/run/stop", { method: "POST", body: "{}" });
    toast("Stopping after current step…", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function pollStatus() {
  try {
    state.runStatus = await api("/api/run/status");
    renderRunStatus();
  } catch {
    // Ignore transient poll errors
  }
}

function openStudentModal(studentId = null) {
  const stu = studentId ? state.students.find((s) => s.id === studentId) : null;
  document.getElementById("modal-title").textContent = stu ? "Edit Student" : "Add Student";
  document.getElementById("stu-id").value = stu ? stu.id : "";
  document.getElementById("stu-name").value = stu ? stu.name : "";
  document.getElementById("stu-email").value = stu ? stu.email : "";
  document.getElementById("stu-nationality").value = stu ? stu.nationality : "Pakistani";
  document.getElementById("stu-university").value = stu ? stu.university : "";
  document.getElementById("stu-degree").value = stu ? stu.degree_level : "Undergraduate";
  document.getElementById("stu-semester").value = stu ? stu.semester : "";
  document.getElementById("stu-major").value = stu ? stu.major : "Computer Science";
  document.getElementById("stu-interests").value = stu ? stu.interests : "";
  document.getElementById("stu-seeking").value = stu ? stu.seeking : "";
  document.getElementById("stu-notes").value = stu ? stu.notes : "";
  document.getElementById("stu-active").checked = stu ? Boolean(stu.active) : true;
  document.getElementById("student-modal").classList.remove("hidden");
}

function closeStudentModal() {
  document.getElementById("student-modal").classList.add("hidden");
}

async function handleSaveStudent(e) {
  e.preventDefault();
  const id = document.getElementById("stu-id").value;
  const payload = {
    name: document.getElementById("stu-name").value.trim(),
    email: document.getElementById("stu-email").value.trim(),
    nationality: document.getElementById("stu-nationality").value.trim(),
    university: document.getElementById("stu-university").value.trim(),
    degree_level: document.getElementById("stu-degree").value,
    semester: document.getElementById("stu-semester").value.trim(),
    major: document.getElementById("stu-major").value.trim(),
    interests: document.getElementById("stu-interests").value.trim(),
    seeking: document.getElementById("stu-seeking").value.trim(),
    notes: document.getElementById("stu-notes").value.trim(),
    active: document.getElementById("stu-active").checked,
  };
  try {
    if (id) {
      await api(`/api/students/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("Student updated.", "ok");
    } else {
      const res = await api("/api/students", { method: "POST", body: JSON.stringify(payload) });
      if (res.student && res.student.active) state.selectedRunStudentIds.add(res.student.id);
      toast("Student added.", "ok");
    }
    closeStudentModal();
    await refreshStudents();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function handleDeleteStudent(id) {
  const stu = state.students.find((s) => s.id === id);
  if (!confirm(`Delete student "${stu ? stu.name : id}"?`)) return;
  try {
    await api(`/api/students/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast("Student deleted.", "ok");
    await refreshStudents();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function handleResetSeen(id) {
  try {
    await api(`/api/students/${encodeURIComponent(id)}/reset-seen`, { method: "POST", body: "{}" });
    toast("Seen history cleared.", "ok");
    await refreshStudents();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function handleFileUpload(file) {
  if (!file) return;
  const replace = document.getElementById("upload-replace").checked;
  const text = await file.text();
  try {
    const res = await api("/api/students/upload", {
      method: "POST",
      body: JSON.stringify({ filename: file.name, content_text: text, replace }),
    });
    const errs = res.errors && res.errors.length ? ` (${res.errors.length} errors)` : "";
    toast(`Imported ${res.imported_count} student(s)${errs}.`, "ok");
    (res.students || []).forEach((s) => {
      if (s.active) state.selectedRunStudentIds.add(s.id);
    });
    await refreshStudents();
  } catch (err) {
    toast(`Upload failed: ${err.message}`, "err");
  }
}

async function handleSaveSchedule(e) {
  e.preventDefault();
  const studentIds = Array.from(document.querySelectorAll("[data-sched-stu]:checked")).map((cb) => cb.dataset.schedStu);
  const payload = {
    enabled: document.getElementById("sched-enabled").checked,
    mode: document.getElementById("sched-mode").value,
    interval: Math.max(1, parseInt(document.getElementById("sched-interval").value || "1", 10) || 1),
    day_of_week: document.getElementById("sched-day").value,
    time: document.getElementById("sched-time").value,
    send_email: document.getElementById("sched-email").checked,
    student_ids: studentIds,
  };
  try {
    state.schedule = await api("/api/schedule", { method: "PUT", body: JSON.stringify(payload) });
    renderSchedule();
    renderMetrics();
    toast(payload.enabled ? `Schedule active (${describeSchedule(state.schedule)})` : "Schedule paused.", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function handleToggleSchedule() {
  const nextEnabled = !(state.schedule && state.schedule.enabled);
  try {
    state.schedule = await api("/api/schedule", { method: "PUT", body: JSON.stringify({ enabled: nextEnabled }) });
    renderSchedule();
    renderMetrics();
    toast(nextEnabled ? `Auto-run resumed (${describeSchedule(state.schedule)})` : "Auto-run paused.", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
}

// ---------------- Event Bindings ----------------

document.getElementById("quick-run-btn").addEventListener("click", () => startRun());
document.getElementById("start-run-btn").addEventListener("click", () => startRun());
document.getElementById("stop-run-btn").addEventListener("click", stopRun);

document.getElementById("toggle-all-run-students").addEventListener("click", () => {
  const activeIds = state.students.filter((s) => s.active).map((s) => s.id);
  const allSelected = activeIds.length > 0 && activeIds.every((id) => state.selectedRunStudentIds.has(id));
  state.selectedRunStudentIds = allSelected ? new Set() : new Set(activeIds);
  renderRunSelectors();
});

document.getElementById("add-student-btn").addEventListener("click", () => openStudentModal());
document.getElementById("close-modal-btn").addEventListener("click", closeStudentModal);
document.getElementById("cancel-modal-btn").addEventListener("click", closeStudentModal);
document.getElementById("student-modal").addEventListener("click", (e) => {
  if (e.target.id === "student-modal") closeStudentModal();
});
document.getElementById("student-form").addEventListener("submit", handleSaveStudent);

// Dropzone
const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("student-file-input");
document.getElementById("browse-file-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  fileInput.click();
});
dropzone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  handleFileUpload(fileInput.files[0]);
  fileInput.value = "";
});
["dragenter", "dragover"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  })
);
["dragleave", "drop"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
  })
);
dropzone.addEventListener("drop", (e) => {
  const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
  handleFileUpload(file);
});

// Results filters & segmented view
document.getElementById("run-select").addEventListener("change", () => {
  populateResultStudentSelect();
  renderResults();
});
document.getElementById("result-student-select").addEventListener("change", renderResults);
document.getElementById("result-search").addEventListener("input", renderResults);
document.querySelectorAll("#result-view-seg .seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#result-view-seg .seg-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("result-view-select").value = btn.dataset.view;
    renderResults();
  });
});

// Schedule segmented cadence & form
document.querySelectorAll("#sched-mode-seg .seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.getElementById("sched-mode").value = btn.dataset.mode;
    updateScheduleModeFields();
  });
});
document.getElementById("schedule-form").addEventListener("submit", handleSaveSchedule);
document.getElementById("metric-sched-toggle-btn").addEventListener("click", handleToggleSchedule);
document.getElementById("sched-pause-resume-btn").addEventListener("click", handleToggleSchedule);
["sched-mode", "sched-interval", "sched-day", "sched-time"].forEach((id) => {
  document.getElementById(id).addEventListener("input", updateScheduleModeFields);
  document.getElementById(id).addEventListener("change", updateScheduleModeFields);
});

loadAll();
setInterval(pollStatus, 2500);
