const I18N = __I18N_CATALOG__;
let chatHistory = [];
let openTicketDetails = new Set();
let configDetailsOpen = false;
let showCompleted = false;
let dragging = false;
let typing = false;
let queueOrder = [];
let queuePaths = [];
let dragName = null;
let lastState = null;
let currentLang = "en";
// AR-004: operation-outcome layers kept distinct from execution state.
let visualQaRefusal = null;      // retained GUI-Tester launch refusal
let visualQaPollGen = 0;         // invalidates outstanding state polls
let lastConfigStatus = null;     // authoritative configuration status
let rolesCatalogLoaded = false;  // a successful catalog load happened
let chatRoleEstablished = false; // the user established a selection
let chatRoleTracked = false;     // the change listener is attached
const CHAT_ROLE_UNAVAILABLE = "__unavailable__"; // lost established selection

// §17.3: built-in localization core (en/de/es). I18N is embedded from
// dashboard.I18N_CATALOG; every data-i18n / data-i18n-ph attribute below
// resolves through uiText() with an English fallback.
function uiText(key) {
  const table = I18N[currentLang] || I18N["en"];
  return table[key] || I18N["en"][key] || key;
}

function applyLanguage(lang) {
  currentLang = I18N[lang] ? lang : "en";
  document.querySelectorAll("[data-i18n]").forEach(function (el) {
    el.textContent = uiText(el.getAttribute("data-i18n"));
  });
  document.querySelectorAll("[data-i18n-ph]").forEach(function (el) {
    el.setAttribute("placeholder", uiText(el.getAttribute("data-i18n-ph")));
  });
  // the Helper label keeps its frozen markup; translate it by selector
  const helperLabel = document.querySelector('label[for="chat-role"]');
  if (helperLabel) helperLabel.textContent = uiText("helper");
  const sel = document.getElementById("lang-select");
  if (sel && sel.value !== currentLang) sel.value = currentLang;
  try { localStorage.setItem("harness_lang", currentLang); } catch (e) { /* private mode */ }
}

function initLanguage() {
  let lang = "en";
  try { lang = localStorage.getItem("harness_lang") || "en"; } catch (e) { /* private mode */ }
  applyLanguage(I18N[lang] ? lang : "en");
}

// render guard: pause DOM writes while dragging or typing
function renderGuard() { return dragging || typing; }

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function switchTab(name) {
  document.getElementById("tab-monitor").style.display = name === "monitor" ? "" : "none";
  document.getElementById("tab-architect").style.display = name === "architect" ? "" : "none";
  document.getElementById("tab-visualqa").style.display = name === "visualqa" ? "" : "none";
  document.getElementById("btn-monitor").classList.toggle("active", name === "monitor");
  document.getElementById("btn-architect").classList.toggle("active", name === "architect");
  document.getElementById("btn-visual-qa").classList.toggle("active", name === "visualqa");
}

function pillClass(status) {
  const s = String(status || "").toLowerCase();
  if (s === "done") return "pill pill-done";
  if (s === "blocked" || s === "failed") return "pill pill-blocked";
  return "pill pill-pending";
}

function statusLabel(s) {
  const v = String(s || "");
  const table = I18N[currentLang] || I18N["en"];
  return table["status_" + v] || v;
}

function handleToggle(el) {
  const tid = el.getAttribute("data-tid");
  if (!tid) return;
  if (el.open) openTicketDetails.add(tid);
  else openTicketDetails.delete(tid);
}
async function loadUserProfile(name) {
  const view = document.getElementById("user-profile-view");
  if (!view) return;
  try {
    const resp = await fetch("/api/user-profile?profile=" + encodeURIComponent(name || "default"));
    if (!resp.ok) throw new Error("profile load failed");
    const data = await resp.json();
    view.value = data.content || "";
  } catch (e) { /* keep the previously shown profile */ }
}

async function saveUserProfile() {
  const sel = document.getElementById("user-profile-select");
  const view = document.getElementById("user-profile-view");
  if (!sel || !view) return;
  try {
    const resp = await fetch("/api/user-profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile: sel.value, content: view.value })
    });
    if (!resp.ok) throw new Error("profile save failed");
  } catch (e) { /* the status banner surfaces save failures */ }
}

async function loadUserPreferences() {
  const view = document.getElementById("user-preferences-view");
  if (!view) return;
  try {
    const resp = await fetch("/api/user-preferences");
    if (!resp.ok) throw new Error("preferences load failed");
    const data = await resp.json();
    view.value = data.content || "";
  } catch (e) { /* keep the previously shown preferences */ }
}

async function saveUserPreferences() {
  const view = document.getElementById("user-preferences-view");
  if (!view) return;
  try {
    const resp = await fetch("/api/user-preferences", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: view.value })
    });
    if (!resp.ok) throw new Error("preferences save failed");
  } catch (e) { /* the status banner surfaces save failures */ }
}

async function reloadStudio() {
  const btn = document.getElementById("reload-studio-btn");
  if (btn) { btn.disabled = true; }
  document.getElementById("status-banner").textContent = "Reloading Studio...";
  try {
    await fetch("/api/server/restart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    });
  } catch (e) { /* the server may already be restarting - keep polling */ }
  let tries = 0;
  const poll = setInterval(async function () {
    tries += 1;
    try {
      const resp = await fetch("/api/state");
      if (resp.ok) {
        clearInterval(poll);
        window.location.reload();
        return;
      }
    } catch (e) { /* not back up yet */ }
    if (tries > 100) {
      clearInterval(poll);
      if (btn) { btn.disabled = false; }
      document.getElementById("status-banner").textContent =
        "Reload timed out - the server did not come back.";
    }
  }, 300);
}

async function loadState() {
  if (renderGuard()) return;
  try {
    const resp = await fetch("/api/state");
    const data = await resp.json();
    lastState = data;
    // AR-004: model-selection availability follows the authoritative
    // configuration status - deterioration disables the retained catalog,
    // a not-ok -> ok recovery transition repopulates it automatically,
    // and a failed catalog load is retried while the config is healthy.
    const cfgStatus = data.config_status
      || (data.config_error ? "error" : "ok");
    if (cfgStatus !== "ok") {
      setRolesUnavailable();
    } else if (lastConfigStatus && lastConfigStatus !== "ok") {
      loadRoles();
    } else if (!rolesCatalogLoaded) {
      loadRoles();
    }
    lastConfigStatus = cfgStatus;
    const gpu = data.gpu || {};
    const thermalPaused = !!(data.runtime && data.runtime.thermal_paused);
    const cfg = data.config || {};
    const tasks = data.tasks || [];
    const roles = cfg.roles || {};
    const implModel = (roles.implementer && roles.implementer.model) || "n/a";
    const planModel = (roles.planner_and_triage && roles.planner_and_triage.model) || "n/a";
    const doneCount = tasks.filter(function (t) { return t.status === "done"; }).length;
    const progress = typeof data.progress === "number" ? data.progress : 0;
    const pct = Math.round(progress * 100);
    const vramUsed = gpu.memory_used_mb || 0;
    const vramTotal = gpu.memory_total_mb || 0;
    const vramPct = vramTotal > 0 ? Math.min(100, Math.round((vramUsed / vramTotal) * 100)) : 0;
    const cutoff = (cfg.schedule && cfg.schedule.cutoff) || "";

    document.getElementById("gpu").innerHTML =
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Graphics Card</div>" +
        "<div class=\"kpi-value\">" + (gpu.available ? esc(gpu.temperature_c) + "&deg;C" : "Unavailable") + "</div>" +
        "<div class=\"kpi-sub\">" + (gpu.available ? "Memory used: " + esc(vramUsed) + " of " + esc(vramTotal) + " MB (" + vramPct + "%)" : "Not available on this machine") + "</div>" +
        (thermalPaused ? "<div class=\"thermal-paused-badge\">" + esc(uiText("thermal_badge")) + "</div>" : "") +
        "<div class=\"bar-bg\"><div class=\"bar-fill\" style=\"width:" + vramPct + "%\"></div></div>" +
      "</div>" +
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Project Progress</div>" +
        "<div class=\"kpi-value\">" + pct + "%</div>" +
        "<div class=\"kpi-sub\">" + doneCount + " of " + tasks.length + " tasks finished</div>" +
        "<div class=\"bar-bg\"><div class=\"bar-fill\" style=\"width:" + pct + "%\"></div></div>" +
      "</div>" +
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Coding Helper</div>" +
        "<div class=\"kpi-value\" style=\"font-size:0.95rem;\">" + esc(implModel) + "</div>" +
        "<div class=\"kpi-sub\">Writes your code</div>" +
      "</div>" +
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Planning Helper</div>" +
        "<div class=\"kpi-value\" style=\"font-size:0.95rem;\">" + esc(planModel) + "</div>" +
        "<div class=\"kpi-sub\">Plans and reviews</div>" +
      "</div>";

    // AR-004: a failed configuration resolution replaces the running
    // banner with the actionable diagnostic (config is null then).
    document.getElementById("status-banner").textContent =
      data.config_error
        ? "Configuration problem - " + data.config_error
        : "Running - " + doneCount + " of " + tasks.length + " tasks done - " +
          (cutoff ? "stops at " + cutoff : "no stop time") +
          (gpu.available ? " - Graphics " + gpu.temperature_c + "C" : "");

    renderTickets(tasks);
    renderQueue(data.queue || []);
    renderMerge(data);
    loadRuntimeState(data);

    const cfgDet = document.querySelector("#config details");
    if (cfgDet) configDetailsOpen = cfgDet.open;
    document.getElementById("config").innerHTML =
      "<details" + (configDetailsOpen ? " open" : "") + " ontoggle=\"configDetailsOpen=this.open\">" +
      "<summary>Technical configuration</summary><pre>" +
      esc(JSON.stringify(cfg, null, 2)) +
      "</pre></details>";
  } catch (e) {
    document.getElementById("tasks").textContent = String(e);
  }
}
function renderTickets(tasks) {
  document.querySelectorAll("#tasks details[data-tid]").forEach(function (d) {
    if (d.open) openTicketDetails.add(d.getAttribute("data-tid"));
    else openTicketDetails.delete(d.getAttribute("data-tid"));
  });
  const doneCount = tasks.filter(function (t) { return t.status === "done"; }).length;
  document.getElementById("show-completed").textContent = "Show Completed (" + doneCount + ")";
  document.getElementById("ticket-summary").textContent =
    doneCount + " done / " + (tasks.length - doneCount) + " remaining";
  const q = (document.getElementById("ticket-search").value || "").trim().toLowerCase();
  let visible = tasks;
  if (!showCompleted) {
    visible = visible.filter(function (t) { return t.status !== "done"; });
  }
  if (q) {
    visible = visible.filter(function (t) {
      return (String(t.id || "") + " " + String(t.title || "")).toLowerCase().indexOf(q) >= 0;
    });
  }
  let html = "<table><tr><th>#</th><th>Task</th><th>Status</th><th>Tests Passing</th></tr>";
  visible.forEach(function (t) {
    const tid = String(t.id || "");
    const isOpen = openTicketDetails.has(tid) ? " open" : "";
    html += "<tr>" +
      "<td class=\"mono\"><strong>" + esc(tid) + "</strong></td>" +
      "<td>" + esc(t.title || "") + "</td>" +
      "<td><span class=\"" + pillClass(t.status) + "\">" + esc(statusLabel(t.status)) + "</span></td>" +
      "<td class=\"mono\">" + esc(t.high_water_mark) + "</td>" +
      "</tr>";
    if (t.expandable) {
      html += "<tr><td colspan=\"4\" style=\"padding-top:0;\"><details data-tid=\"" + esc(tid) + "\"" +
        isOpen + " ontoggle=\"handleToggle(this)\"><summary>What happened (details)</summary><pre>" +
        esc((t.notes || "") + (t.result ? "\n\nResult:\n" + t.result : "")) +
        "</pre></details></td></tr>";
    }
  });
  html += "</table>";
  document.getElementById("tasks").innerHTML = html;
}

function renderQueue(projects) {
  queueOrder = projects.map(function (p) { return String(p.name || ""); });
  queuePaths = projects.map(function (p) { return String(p.path || ""); });
  const runnerBtn = document.getElementById("runner-btn");
  if (runnerBtn) runnerBtn.disabled = !projects.length;
  const box = document.getElementById("queue-list");
  if (!projects.length) {
    box.innerHTML = "<p class=\"muted\">Nothing queued yet - describe an idea in the Architect Studio.</p>" +
      "<button class=\"secondary\" onclick=\"switchTab('architect')\">Open the Architect Studio</button>" +
      "<p class=\"muted\">" + esc(uiText("queue_empty_hint")) + "</p>";
    return;
  }
  let html = "";
  projects.forEach(function (p, i) {
    const name = String(p.name || "");
    html += "<div class=\"queue-item\" draggable=\"true\" data-qname=\"" + esc(name) + "\">" +
      "<span class=\"mono\">" + (i + 1) + ". " + esc(name) + "</span>" +
      "<span class=\"muted mono\">position " + esc(p.priority) + "</span>" +
      "<span class=\"qbtns\">" +
      "<button class=\"secondary\" aria-label=\"Move up\" onclick=\"moveQueue('" + esc(name) + "', -1)\">&#8593;</button>" +
      "<button class=\"secondary\" aria-label=\"Move down\" onclick=\"moveQueue('" + esc(name) + "', 1)\">&#8595;</button>" +
      "<button class=\"secondary danger\" aria-label=\"" + esc(uiText("remove_project")) + "\" title=\"" + esc(uiText("remove_project")) + "\" onclick=\"removeQueueProject(" + i + ")\">&#10005;</button>" +
      "</span></div>";
  });
  box.innerHTML = html;
}
async function loadCommits() {
  try {
    const resp = await fetch("/api/commits?n=20");
    const data = await resp.json();
    const list = Array.isArray(data) ? data : (data.commits || []);
    if (!list.length) {
      document.getElementById("commits").innerHTML = "<p class=\"muted\">No changes recorded yet.</p>";
      return;
    }
    let html = "<table><tr><th>Ref</th><th>Change</th><th>By</th><th>When</th></tr>";
    list.forEach(function (c) {
      html += "<tr>" +
        "<td class=\"mono\" style=\"color:var(--accent);\">" + esc(c.short_hash || String(c.hash || "").slice(0, 7)) + "</td>" +
        "<td>" + esc(c.subject || c.message || "") + "</td>" +
        "<td class=\"muted\">" + esc(c.author || "") + "</td>" +
        "<td class=\"mono muted\">" + esc(c.date || "") + "</td>" +
        "</tr>";
    });
    html += "</table>";
    document.getElementById("commits").innerHTML = html;
  } catch (e) {
    document.getElementById("commits").textContent = String(e);
  }
}

async function loadReport() {
  const box = document.getElementById("report");
  try {
    const resp = await fetch("/api/report");
    if (resp.ok) {
      box.innerHTML = await resp.text();
    } else {
      box.innerHTML = "<p class=\"muted\">No report yet - it appears here after the run.</p>";
    }
  } catch (e) {
    box.textContent = String(e);
  }
}

let mergeReady = [];
let pendingMerge = -1;

function roleLabel(r) {
  const table = I18N[currentLang] || I18N["en"];
  return table["role_" + r] || r;
}

function renderMerge(data) {
  const box = document.getElementById("merge-list");
  const undoWrap = document.getElementById("undo-wrap");
  mergeReady = (data && data.merge_ready) || [];
  if (!mergeReady.length) {
    box.innerHTML = "<p class=\"muted\">No finished builds waiting - queued projects show up here once their build branch is ready.</p>";
  } else {
    let html = "";
    mergeReady.forEach(function (m, i) {
      html += "<div class=\"queue-item\">" +
        "<span class=\"mono\">" + esc(m.name) + "</span>" +
        "<span class=\"muted mono\">" + esc(m.branch) + "</span>" +
        "<span class=\"qbtns\"><button class=\"primary\" onclick=\"askMergeConfirm(" + i + ")\">Merge Finished Build Into Project</button></span>" +
        "</div>";
    });
    box.innerHTML = html;
  }
  undoWrap.style.display = (data && data.last_merge) ? "" : "none";
}

function askMergeConfirm(i) {
  pendingMerge = i;
  const m = mergeReady[i];
  if (!m) return;
  document.getElementById("merge-confirm-text").textContent =
    "Merge the finished build from " + m.branch + " into " + m.name +
    "? A backup is made automatically, and you can undo it with Undo Last Merge afterwards.";
  document.getElementById("merge-confirm").style.display = "";
}

function cancelMergeConfirm() {
  pendingMerge = -1;
  document.getElementById("merge-confirm").style.display = "none";
}

function doMerge() {
  const m = mergeReady[pendingMerge];
  cancelMergeConfirm();
  if (!m) return;
  const out = document.getElementById("merge-output");
  const testCmd = document.getElementById("merge-test-cmd").value.trim();
  const body = {project_path: m.path};
  if (testCmd) body.test_cmd = testCmd;
  out.innerHTML = "<span class=\"muted\">Merging the finished build into your project...</span>";
  fetch("/api/merge", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.write_guard_blocked) {
        showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
        out.innerHTML = '<span class="err-text">' + esc(data.error || 'Save blocked by the safety lock.') + '</span>';
        loadState();
        return;
      }
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(data.message || "Merged.") + "</span>";
      } else {
        out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The merge could not be completed.") + "</span>";
      }
      loadState();
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

function askUndoMergeConfirm() {
  document.getElementById("undo-confirm").style.display = "";
}

function cancelUndoMergeConfirm() {
  document.getElementById("undo-confirm").style.display = "none";
}

function doUndoMerge() {
  cancelUndoMergeConfirm();
  const out = document.getElementById("merge-output");
  out.innerHTML = "<span class=\"muted\">Undoing the last merge...</span>";
  fetch("/api/merge/rollback", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({})
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.write_guard_blocked) {
        showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
        out.innerHTML = '<span class="err-text">' + esc(data.error || 'Save blocked by the safety lock.') + '</span>';
        loadState();
        return;
      }
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(data.message || "Merge undone.") + "</span>";
      } else {
        out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The merge could not be undone.") + "</span>";
      }
      loadState();
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

function askRestoreCheckpointConfirm() {
  document.getElementById("checkpoint-confirm").style.display = "";
}

function cancelRestoreCheckpointConfirm() {
  document.getElementById("checkpoint-confirm").style.display = "none";
}

function doRestoreCheckpoint() {
  cancelRestoreCheckpointConfirm();
  const out = document.getElementById("merge-output");
  out.innerHTML = "<span class=\"muted\">Restoring the pre-run checkpoint...</span>";
  fetch("/api/checkpoint/restore", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({})
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(data.message || "Checkpoint restored.") + "</span>";
      } else {
        out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The checkpoint could not be restored.") + "</span>";
      }
      loadState();
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

async function adoptProject() {
  const out = document.getElementById("adopt-output");
  const btn = document.getElementById("adopt-btn");
  const targetInput = document.getElementById("compile-target");
  const target = targetInput ? targetInput.value : "";
  if (btn) btn.disabled = true;
  if (out) out.textContent = t("adopt_running");
  try {
    const resp = await fetch("/api/architect/adopt", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({target_path: target})});
    const data = await resp.json();
    if (out) out.textContent = data.ok ? "Adopted: " + (data.mode || "") + (data.merged ? " (merged)" : "") : (data.error || t("adopt_fail"));
  } catch (err) {
    if (out) out.textContent = t("adopt_fail");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshHealthScore() {
  const grid = document.getElementById("readiness-score");
  if (grid) grid.textContent = "...";
  try {
    const resp = await fetch("/api/health-score");
    const data = await resp.json();
    if (grid) grid.textContent = data.ok ? "Score: " + data.score + " / 100" : t("readiness_fail");
  } catch (err) {
    if (grid) grid.textContent = t("readiness_fail");
  }
}

async function formatPrompt() {
  const out = document.getElementById("format-prompt-output");
  const btn = document.getElementById("format-prompt-btn");
  const targetInput = document.getElementById("compile-target");
  const chatBox = document.getElementById("chat-messages");
  const request = (chatBox ? chatBox.textContent : "").trim();
  if (btn) btn.disabled = true;
  if (out) out.textContent = t("format_prompt_running");
  try {
    const resp = await fetch("/api/architect/format-prompt", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({request: request, target_path: targetInput ? targetInput.value : ""})});
    const data = await resp.json();
    if (out) out.textContent = data.ok ? (data.prompt || "") : t("format_prompt_fail");
  } catch (err) {
    if (out) out.textContent = t("format_prompt_fail");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function checkSystemSetup() {
  const out = document.getElementById("doctor-output");
  const btn = document.getElementById("doctor-btn");
  if (btn) btn.disabled = true;
  if (out) out.textContent = t("doctor_running");
  try {
    const resp = await fetch("/api/doctor", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({})});
    const data = await resp.json();
    if (out) out.textContent = (data.lines || []).join("\n");
  } catch (err) {
    if (out) out.textContent = t("doctor_fail");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function checkRepoHygiene() {
  const out = document.getElementById("hygiene-output");
  if (out) { out.textContent = "Checking the repository for raw secrets and home-path literals..."; out.className = "status-box"; }
  try {
    const resp = await fetch("/api/hygiene");
    const data = await resp.json();
    if (!out) return;
    if (data.ok) {
      out.textContent = "Repository is clean - no raw machine-fact literals found.";
      out.className = "status-box ok";
    } else {
      const rows = (data.findings || []).map(function (f) {
        return f.file + ":" + f.line + " " + f.kind + " " + f.text;
      });
      out.textContent = "Found " + (data.count || 0) + " hygiene issue(s): " + rows.slice(0, 3).join("; ");
      out.className = "status-box warn";
    }
  } catch (e) {
    if (out) { out.textContent = "Hygiene check failed: " + String(e); out.className = "status-box bad"; }
  }
}

function setRolesUnavailable() {
  // AR-004: the retained catalog stays visible but the select is
  // disabled - availability follows the configuration, not the catalog.
  const sel = document.getElementById("chat-role");
  if (sel) sel.disabled = true;
}

function setRolesAvailable() {
  const sel = document.getElementById("chat-role");
  if (sel) sel.disabled = false;
}

async function loadRoles() {
  const sel = document.getElementById("chat-role");
  if (!sel) return;
  if (!chatRoleTracked) {
    chatRoleTracked = true;
    sel.addEventListener("change", function () {
      chatRoleEstablished = true;
    });
  }
  try {
    const resp = await fetch("/api/roles");
    const data = await resp.json();
    if (resp.ok === false || !data || !data.roles) {
      // AR-004: a failed catalog load never empties the select - it marks
      // the retained catalog unavailable instead (fail closed), and it
      // invalidates catalog freshness so the next healthy configuration
      // poll retries the request (final bounded lifecycle correction).
      rolesCatalogLoaded = false;
      setRolesUnavailable();
      return;
    }
    const prevValue = sel.value;
    const hadOptions = sel.options.length > 0;
    let html = "";
    (data.roles || []).forEach(function (r) {
      html += "<option value=\"" + esc(r.role) + "\">" + esc(roleLabel(r.role)) +
        " - " + esc(r.model || "default model") + "</option>";
    });
    if (data.single_model_mode) {
      const sm = data.single_model || {};
      html += "<option value=\"\">" + esc(sm.model || "single model") + "</option>";
    }
    // T94 (§44): live discovered local models - each entry routes the
    // chat through an explicit model_override endpoint.
    const discovered = data.discovered_models || [];
    let discoveredHtml = "";
    discovered.forEach(function (m) {
      if (!m || !m.url || !m.model_id) return;
      discoveredHtml += "<option value=\"discovered::" + esc(m.model_id) +
        "\" data-url=\"" + esc(m.url) + "\">" + esc(m.model_id) +
        " - " + esc(m.engine || "local") + "</option>";
    });
    if (discoveredHtml) {
      html += "<optgroup label=\"Discovered Models\">" + discoveredHtml +
        "</optgroup>";
    }
    sel.innerHTML = html;
    // AR-004: restore the established selection intent - a configured
    // role value or an explicit discovered::<id> selection - by exact
    // match; a different model is never silently substituted.
    let restored = false;
    if (prevValue) {
      for (let i = 0; i < sel.options.length; i++) {
        if (sel.options[i].value === prevValue) {
          sel.selectedIndex = i;
          restored = true;
          break;
        }
      }
    }
    if (!restored && prevValue && hadOptions && chatRoleEstablished) {
      // The established selection is no longer available: communicate
      // the condition and require an explicit replacement selection -
      // the initial default may fall back freely, an established one
      // may not.
      const ph = document.createElement("option");
      ph.value = CHAT_ROLE_UNAVAILABLE;
      ph.textContent = "The previously selected model (" + prevValue +
        ") is no longer available - choose a model";
      sel.insertBefore(ph, sel.options[0] || null);
      sel.value = CHAT_ROLE_UNAVAILABLE;
    }
    rolesCatalogLoaded = true;
    // AR-004: an outstanding catalog response must not re-enable
    // selection against a newer invalid configuration state.
    if (!lastConfigStatus || lastConfigStatus === "ok") setRolesAvailable();
  } catch (e) {
    // AR-004: fail closed - keep the retained options but mark them
    // unavailable; the authoritative config status in loadState drives
    // recovery. Freshness is invalidated too, so a healthy poll retries
    // the failed request (final bounded lifecycle correction).
    rolesCatalogLoaded = false;
    setRolesUnavailable();
  }
}

function loadRuntimeState(data) {
  const cfg = (data && data.config) || {};
  const rt = (data && data.runtime) || {};
  const cfgSched = cfg.schedule || {};
  const rtSched = (rt.schedule && rt.schedule.cutoff !== undefined) ? rt.schedule : cfgSched;
  const cutoffVal = rtSched.cutoff;
  document.getElementById("cutoff-time").value = (typeof cutoffVal === "string") ? cutoffVal : "";
  document.getElementById("no-cutoff-toggle").checked = (cutoffVal === null);
  const cfgEsc = cfg.escalation || {};
  const rtEsc = rt.escalation || {};
  let tries = rtEsc.tries_per_temp;
  if (tries === undefined || tries === null) tries = cfgEsc.tries_per_temp;
  if (tries === undefined || tries === null) tries = 3;
  document.getElementById("tries-per-temp").value = tries;
  const cfgExp = cfg.expansion || {};
  const rtExp = rt.expansion || {};
  let expOn = rtExp.enabled;
  if (expOn === undefined || expOn === null) expOn = cfgExp.enabled;
  if (expOn === undefined || expOn === null) expOn = true;
  document.getElementById("expansion-enabled").checked = !!expOn;
  let rounds = rtExp.rounds_max;
  if (rounds === undefined || rounds === null) rounds = cfgExp.rounds_max;
  if (rounds === undefined || rounds === null) rounds = 4;
  document.getElementById("rounds-max").value = rounds;
  let polish = rt.polish_only;
  if (polish === undefined || polish === null) polish = cfg.polish_only;
  document.getElementById("polish-only-toggle").checked = !!polish;
}
function postRuntime(url, payload, okMsg) {
  const out = document.getElementById("runtime-output");
  fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(okMsg) + "</span>";
        loadState();
      } else {
        out.innerHTML = "<span class=\"err-text\">" +
          esc((data && data.error) || "update failed") + "</span>";
      }
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

function saveSchedule() {
  const noCut = document.getElementById("no-cutoff-toggle").checked;
  const cutoff = document.getElementById("cutoff-time").value.trim();
  const payload = noCut ? {no_cutoff: true} : {cutoff: cutoff};
  postRuntime("/api/schedule", payload, "Stop time saved.");
}

function toggleNoCutoff() {
  saveSchedule();
}

function saveTries() {
  const out = document.getElementById("runtime-output");
  const n = parseInt(document.getElementById("tries-per-temp").value, 10);
  if (isNaN(n) || n < 1 || n > 10) {
    out.innerHTML = "<span class=\"err-text\">How many times to retry must be a whole number from 1 to 10.</span>";
    return;
  }
  postRuntime("/api/runtime", {escalation: {tries_per_temp: n}}, "Retry settings saved.");
}

function saveExpansion() {
  const payload = {expansion: {enabled: document.getElementById("expansion-enabled").checked}};
  const rounds = parseInt(document.getElementById("rounds-max").value, 10);
  if (!isNaN(rounds)) {
    if (rounds < 0 || rounds > 12) {
      document.getElementById("runtime-output").innerHTML = "<span class=\"err-text\">Auto-improve rounds must be a whole number from 0 to 12.</span>";
      return;
    }
    payload.expansion.rounds_max = rounds;
  }
  postRuntime("/api/runtime", payload, "Auto-improve settings saved.");
}

function togglePolish() {
  postRuntime("/api/runtime",
    {polish_only: document.getElementById("polish-only-toggle").checked},
    "Tidy-up settings saved.");
}

function askStopConfirm() {
  document.getElementById("stop-confirm").style.display = "";
}

function cancelStopConfirm() {
  document.getElementById("stop-confirm").style.display = "none";
}

function doStopAfterCurrent() {
  cancelStopConfirm();
  postRuntime("/api/runtime", {stop_requested: true},
    "Stopping after the current attempt.");
}

function stopAllAndUnload() {
  const out = document.getElementById("runtime-output");
  out.textContent = "Stopping the run and unloading the model...";
  fetch("/api/shutdown", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({confirm: true})
  }).then(function () {
    out.textContent = "Run stopped - the dashboard is shutting down.";
  }).catch(function (e) {
    out.textContent = String(e);
  });
}

function toggleShowCompleted() {
  showCompleted = !showCompleted;
  if (lastState) renderTickets(lastState.tasks || []);
}

function filterTickets() {
  if (lastState) renderTickets(lastState.tasks || []);
}

function moveQueue(name, dir) {
  const i = queueOrder.indexOf(name);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= queueOrder.length) return;
  queueOrder.splice(i, 1);
  queueOrder.splice(j, 0, name);
  submitQueueOrder(false);
}

function submitQueueOrder(runNow) {
  const body = {order: queueOrder};
  if (runNow) body.run_now = true;
  fetch("/api/queue/reorder", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  }).then(function (resp) {
    return resp.json().then(function (data) {
      return {ok: resp.ok, status: resp.status, data: data};
    });
  })
    .then(function (result) {
      const data = result.data;
      // AR-004: a blocked runner launch is an operation outcome - the
      // actionable warning is presented in the queue pane next to the
      // runner controls (#runner-output), so its visibility never
      // depends on the collapsible Advanced section being expanded.
      // The element is dedicated to runner outcomes: no polling or
      // ordinary queue render path touches it, so a refusal remains
      // visible through polls and ordinary queue edits until the next
      // runner-related result. No module-level mirror exists - the DOM
      // outcome element is the single source of the warning.
      const out = document.getElementById("runner-output");
      if (data && data.runner_started === false && data.runner_warning) {
        if (out) out.innerHTML = "<span class=\"err-text\">" +
          esc(data.runner_warning) + "</span>";
      } else if (runNow) {
        // Supersede requires BOTH HTTP-level and application-level
        // success under the frozen contract (200 + ok:true, and never a
        // refusal-shaped body); an unexpected or malformed response
        // communicates its actual outcome instead of silently clearing
        // a retained refusal.
        if (result.ok && data && data.ok === true &&
            data.runner_started !== false) {
          // The frozen healthy body carries no runner_started field,
          // so a successful request never claims that execution is
          // running - the retained outcome is simply cleared.
          if (out && out.textContent) out.textContent = "";
        } else {
          if (out) out.innerHTML = "<span class=\"err-text\">" +
            esc((data && data.error) ||
                (result.ok
                  ? "the queue runner request returned an unexpected response"
                  : "the queue runner request failed (HTTP " + result.status +
                    ")")) + "</span>";
        }
      }
      loadState();
    })
    .catch(function (e) {
      // A transport failure of a runner request is a runner outcome in
      // the queue pane; an ordinary reorder failure stays a runtime
      // diagnostic in its existing location.
      if (runNow) {
        const out = document.getElementById("runner-output");
        if (out) out.innerHTML = "<span class=\"err-text\">" +
          esc("the queue runner request failed: " + String(e)) + "</span>";
      } else {
        document.getElementById("runtime-output").textContent = String(e);
      }
    });
}

function removeQueueProject(i) {
  const path = queuePaths[i];
  if (!path) return;
  fetch("/api/queue/remove", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({path: path})
  }).then(function (resp) {
    return resp.json().then(function (data) {
      return {ok: resp.ok, data: data};
    });
  }).then(function (result) {
    const out = document.getElementById("runtime-output");
    if (result.ok && result.data && result.data.removed === true) {
      loadState();
      return;
    }
    out.innerHTML = "<span class=\"err-text\">" + esc(uiText("queue_remove_failed")) + "</span>";
  }).catch(function (e) {
    document.getElementById("runtime-output").innerHTML =
      "<span class=\"err-text\">" + esc(String(e)) + "</span>";
  });
}

function startQueueRunner() {
  if (!queueOrder.length) {
    document.getElementById("runtime-output").textContent =
      "Queue is empty - nothing to run.";
    return;
  }
  submitQueueOrder(true);
}

function loadLogs() {
  const name = document.getElementById("log-name").value.trim() || "app.log";
  const lines = parseInt(document.getElementById("log-lines").value, 10) || 50;
  const pre = document.getElementById("log-tail");
  fetch("/api/logs?name=" + encodeURIComponent(name) + "&lines=" + lines)
    .then(function (resp) { return resp.json(); })
    .then(function (data) {
      pre.textContent = (data.lines || []).join("\n");
    })
    .catch(function (e) {
      pre.textContent = String(e);
    });
}
document.addEventListener("dragstart", function (e) {
  const item = e.target && e.target.closest ? e.target.closest(".queue-item") : null;
  if (item) {
    dragging = true;
    dragName = item.getAttribute("data-qname");
  }
});
document.addEventListener("dragend", function () {
  dragging = false;
  dragName = null;
});
document.addEventListener("dragover", function (e) { e.preventDefault(); });
document.addEventListener("drop", function (e) {
  const item = e.target && e.target.closest ? e.target.closest(".queue-item") : null;
  if (item && dragName) {
    const targetName = item.getAttribute("data-qname");
    if (targetName && targetName !== dragName) {
      queueOrder = queueOrder.filter(function (n) { return n !== dragName; });
      const idx = queueOrder.indexOf(targetName);
      queueOrder.splice(idx < 0 ? queueOrder.length : idx, 0, dragName);
      submitQueueOrder(false);
    }
  }
  dragName = null;
});
document.addEventListener("keydown", function (e) {
  const t = e.target;
  typing = !!(t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT"));
});
document.addEventListener("keyup", function () { typing = false; });

var studioMode = "plan";
var approvedPlanMessages = [];
var selfTargetDetected = false;

function setStudioMode(mode) {
  studioMode = (mode === "act") ? "act" : "plan";
  var btn = document.getElementById("studio-mode-toggle");
  if (btn) {
    btn.textContent = (studioMode === "act") ? "Act Mode" : "Plan Mode";
    btn.setAttribute("data-i18n", (studioMode === "act") ? "studio_mode_act" : "studio_mode_plan");
  }
}

function toggleStudioMode() {
  setStudioMode(studioMode === "plan" ? "act" : "plan");
}

function generatePlanSummary() {
  renderPlanCard();
}

function estimatePlanTaskCount() {
  var n = 0;
  for (var i = 0; i < chatHistory.length; i++) {
    if (chatHistory[i].role !== "assistant") continue;
    var lines = String(chatHistory[i].content).split("\n");
    for (var j = 0; j < lines.length; j++) {
      if (/^\s*([-*]|\d+[.)])\s+/.test(lines[j])) n++;
    }
  }
  return Math.max(1, Math.min(n, 12));
}

function renderPlanCard() {
  var card = document.getElementById("studio-plan-card");
  if (!card || !chatHistory.length) return;
  var goal = "";
  for (var i = 0; i < chatHistory.length; i++) {
    if (chatHistory[i].role === "user" && String(chatHistory[i].content).trim()) {
      goal = String(chatHistory[i].content).trim();
      break;
    }
  }
  if (goal.length > 220) goal = goal.slice(0, 220) + "...";
  var files = [];
  var tests = [];
  var fileRe = /\b[\w.-]+\.(py|md|json|ya?ml|txt|js|html|css|toml|ini)\b/g;
  var testRe = /\b(tests\/test_\w+\.py|test_\w+\.py)\b/g;
  for (var i = 0; i < chatHistory.length; i++) {
    var content = String(chatHistory[i].content);
    var m;
    while ((m = fileRe.exec(content)) !== null) {
      if (files.length < 12 && files.indexOf(m[0]) < 0) files.push(m[0]);
    }
    while ((m = testRe.exec(content)) !== null) {
      if (tests.length < 8 && tests.indexOf(m[0]) < 0) tests.push(m[0]);
    }
  }
  var target = "";
  var targetEl = document.getElementById("compile-target");
  if (targetEl) target = targetEl.value.trim();
  var goalEl = document.getElementById("plan-goal");
  if (goalEl) goalEl.textContent = goal || "-";
  var filesEl = document.getElementById("plan-files");
  if (filesEl) filesEl.textContent = files.length ? files.join(", ") : "-";
  var testsEl = document.getElementById("plan-tests");
  if (testsEl) testsEl.textContent = tests.length ? tests.join(", ") : "-";
  var folderBadge = document.getElementById("plan-badge-folder");
  if (folderBadge) folderBadge.textContent = "Project Folder: " + (target || "not chosen");
  var modeBadge = document.getElementById("plan-badge-mode");
  if (modeBadge) modeBadge.textContent = selfTargetDetected ? "Self-upgrade build" : "Standard build";
  var tasksBadge = document.getElementById("plan-badge-tasks");
  if (tasksBadge) tasksBadge.textContent = "About " + estimatePlanTaskCount() + " tasks";
  card.style.display = "";
}

var CONSENSUS_OPENING = "Here's the prompt that we're going to use at this time. Don't worry if it looks a bit technical, I can break it down for you if you like.";

function updateConsensusNotice() {
  var notice = document.getElementById("consensus-notice");
  if (!notice) return;
  var on = false;
  for (var i = chatHistory.length - 1; i >= 0; i--) {
    if (chatHistory[i].role === "assistant") {
      on = chatHistory[i].content.indexOf(CONSENSUS_OPENING) >= 0;
      break;
    }
  }
  notice.style.display = on ? "" : "none";
  if (on) renderPlanCard();
}

async function detectSelfTarget() {
  var target = document.getElementById("compile-target").value.trim();
  var badge = document.getElementById("self-badge");
  if (!badge) return;
  if (!target) { badge.style.display = "none"; return; }
  try {
    var resp = await fetch("/api/architect/detect-self", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target})
    });
    var data = await resp.json();
    selfTargetDetected = !!(data && data.self_target);
    badge.style.display = (data && data.self_target) ? "" : "none";
  } catch (e) {
    selfTargetDetected = false;
    badge.style.display = "none";
  }
}

async function loadCustomRules() {
  var out = document.getElementById("custom-arch-output");
  var target = document.getElementById("compile-target").value.trim();
  if (!target) {
    out.innerHTML = "<span class=\"err-text\">Choose a project folder first.</span>";
    return;
  }
  try {
    var resp = await fetch("/api/architect/custom-architecture", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, action: "read"})
    });
    var data = await resp.json();
    if (data && data.ok) {
      document.getElementById("custom-arch").value = data.content || "";
      out.innerHTML = data.exists
        ? "<span class=\"ok-text\">Loaded your project rules.</span>"
        : "<span class=\"muted\">No rules file yet - the starter template is loaded below. Save Rules to create it.</span>";
    } else {
      out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "Could not load the rules file.") + "</span>";
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">Could not load the rules file.</span>";
  }
}

async function saveCustomRules() {
  var out = document.getElementById("custom-arch-output");
  var target = document.getElementById("compile-target").value.trim();
  var content = document.getElementById("custom-arch").value;
  if (!target) {
    out.innerHTML = "<span class=\"err-text\">Choose a project folder first.</span>";
    return;
  }
  try {
    var resp = await fetch("/api/architect/custom-architecture", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, action: "write", content: content})
    });
    var data = await resp.json();
    if (data && data.ok) {
      out.innerHTML = "<span class=\"ok-text\">Project rules saved.</span>";
    } else {
      out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The rules could not be saved.") + "</span>";
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">The rules could not be saved.</span>";
  }
}

function renderChat() {
  updateConsensusNotice();
  const box = document.getElementById("chat-messages");
  if (!chatHistory.length) return;
  let html = "";
  chatHistory.forEach(function (m) {
    const cls = m.role === "user" ? "msg msg-user" : "msg msg-assistant";
    const label = m.role === "user" ? "You" : "Systems Architect";
    let cta = "";
    if (m.role !== "user" && m.content && m.content.indexOf("<spec>") !== -1) {
      cta = "<div class=\"inline-build-cta-wrap\"><button class=\"inline-build-cta\" onclick=\"approvePlan()\">" +
        esc(uiText("inline_build_cta")) + "</button></div>";
    }
    html += "<div class=\"" + cls + "\"><div class=\"msg-role\">" + label +
      "</div>" + esc(m.content) + cta + "</div>";
  });
  box.innerHTML = html;
  box.scrollTop = box.scrollHeight;
}

function clearChat() {
  chatHistory = [];
  approvedPlanMessages = [];
  setStudioMode("plan");
  var banner = document.getElementById("studio-approval-banner");
  if (banner) banner.style.display = "none";
  var card = document.getElementById("studio-plan-card");
  if (card) card.style.display = "none";
  document.getElementById("chat-messages").innerHTML =
    "<div class=\"msg msg-assistant\"><div class=\"msg-role\">Systems Architect</div>" +
    "Conversation cleared. Describe what you want to build next.</div>";
}

function askClearChatConfirm() {
  document.getElementById("chat-confirm").style.display = "";
}

function cancelClearChat() {
  document.getElementById("chat-confirm").style.display = "none";
}

function doClearChat() {
  cancelClearChat();
  clearChat();
}

function approvePlan() {
  if (!chatHistory.length) return;
  approvedPlanMessages = chatHistory.slice();
  chatHistory.push({role: "assistant", content: "Plan approved — building your project now. Scroll up anytime to review our discussion or ask questions below."});
  setStudioMode("act");
  var banner = document.getElementById("studio-approval-banner");
  if (banner) banner.style.display = "";
  var card = document.getElementById("studio-plan-card");
  if (card) card.style.display = "none";
  updateConsensusNotice();
  renderChat();
  approveAndBuild();
}

async function approveAndBuild() {
  var out = document.getElementById("compile-output");
  var target = document.getElementById("compile-target").value.trim();
  var msgs = approvedPlanMessages.length ? approvedPlanMessages : chatHistory;
  if (!msgs.length) return;
  if (!target) {
    if (out) out.innerHTML = "<span class=\"err-text\">Add a project folder first so the build knows where to write.</span>";
    return;
  }
  var transcript = msgs.map(function (m) {
    return m.role + ": " + m.content;
  }).join("\n");
  try {
    const resp = await fetch("/api/architect/approve-plan", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, transcript: transcript})
    });
    const data = await resp.json();
    if (!data || !data.ok) {
      if (out) out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The plan could not be approved.") + "</span>";
      return;
    }
  } catch (e) {
    if (out) out.innerHTML = "<span class=\"err-text\">The plan could not be approved (connection problem): " + esc(String(e)) + "</span>";
    return;
  }
  var banner = document.getElementById("studio-approval-banner");
  if (banner) banner.textContent = "Plan approved — conversational clutter cleared; building project files in isolated worktree...";
  compileProject();
}

function revisePlan() {
  var card = document.getElementById("studio-plan-card");
  if (card) card.style.display = "none";
  setStudioMode("plan");
  var input = document.getElementById("chat-input");
  if (input) input.focus();
}

let narrationSeenKeys = {};
let narrationPollTimer = null;
async function refreshBuildNarration() {
  const targetInput = document.getElementById("compile-target");
  const banner = document.getElementById("build-narration-banner");
  if (!targetInput || !banner) return;
  const target = targetInput.value.trim();
  if (!target) { banner.style.display = "none"; return; }
  let data;
  try {
    const resp = await fetch("/api/architect/build-feed?target_path=" + encodeURIComponent(target));
    if (!resp.ok) return;
    data = await resp.json();
  } catch (e) { return; }
  if (!data || !data.active) { banner.style.display = "none"; return; }
  banner.style.display = "";
  let status = banner.querySelector(".narration-status");
  if (!status) {
    status = document.createElement("div");
    status.className = "narration-status";
    banner.appendChild(status);
  }
  const eta = data.eta || {};
  const etaText = eta.eta_label ? " (" + eta.eta_label + ")" : "";
  status.textContent = uiText("build_narration_title") + ": " + String(data.current_step_plain || "") + etaText;
  let list = banner.querySelector(".narration-milestones");
  if (!list) {
    list = document.createElement("div");
    list.className = "narration-milestones";
    banner.appendChild(list);
  }
  const updates = data.milestone_updates || [];
  for (let i = 0; i < updates.length; i++) {
    const key = String(updates[i]);
    if (narrationSeenKeys[key]) continue;
    narrationSeenKeys[key] = true;
    const row = document.createElement("div");
    row.className = "msg msg-assistant";
    row.textContent = key;
    list.appendChild(row);
  }
  let note = banner.querySelector(".narration-note");
  if (eta.step_away_recommended && eta.step_away_note) {
    if (!note) {
      note = document.createElement("div");
      note.className = "narration-note muted";
      banner.appendChild(note);
    }
    note.textContent = eta.step_away_note;
  } else if (note) {
    note.textContent = "";
  }
}
function startBuildNarrationPoll() {
  if (narrationPollTimer) return;
  narrationPollTimer = setInterval(refreshBuildNarration, 3000);
}

async function sendChat() {
  const input = document.getElementById("chat-input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  chatHistory.push({role: "user", content: text});
  renderChat();
  const btn = document.getElementById("chat-send");
  const thinking = document.getElementById("chat-thinking");
  btn.disabled = true;
  if (thinking) thinking.style.display = "block";
  const roleSel = document.getElementById("chat-role");
  // AR-004: an established selection that is no longer available requires
  // an explicit replacement - sending is blocked with a communicated
  // condition instead of silently substituting a different model.
  if (roleSel && roleSel.value === CHAT_ROLE_UNAVAILABLE) {
    chatHistory.push({role: "assistant", content: "The previously selected model is no longer available - choose a model in the Helper selection before sending."});
    renderChat();
    btn.disabled = false;
    if (thinking) thinking.style.display = "none";
    input.focus();
    return;
  }
  const body = {messages: chatHistory};
  // T94 (§44): a Discovered Models selection routes through an explicit
  // model_override endpoint instead of the configured role.
  const roleOpt = roleSel && roleSel.selectedIndex >= 0
    ? roleSel.options[roleSel.selectedIndex] : null;
  if (roleOpt && roleOpt.value && roleOpt.value.indexOf("discovered::") === 0) {
    body.model_override = {
      url: roleOpt.getAttribute("data-url") || "",
      model: roleOpt.value.slice("discovered::".length)
    };
  } else if (roleSel && roleSel.value) {
    body.role = roleSel.value;
  }
  const targetEl = document.getElementById("compile-target");
  if (targetEl && targetEl.value.trim()) body.target_path = targetEl.value.trim();
  try {
    const resp = await fetch("/api/architect/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    const data = await resp.json();
    const reply = (data && (data.reply !== undefined ? data.reply : data.error)) ||
      "No reply received.";
    chatHistory.push({role: "assistant", content: String(reply)});
    renderChat();
    if (data && data.auto_build === true) {
      approvePlan();
      showAutoBuildNote();
    }
    if (data && data.batch_prompts === true) {
      queueBatchPrompts(true);
      if (!(data && data.auto_build === true)) showAutoBuildNote();
    }
  } catch (e) {
    chatHistory.push({role: "assistant", content: "Chat transport error: " + String(e)});
    renderChat();
  } finally {
    btn.disabled = false;
    if (thinking) thinking.style.display = "none";
    input.focus();
  }
}
function showAutoBuildNote() {
  var box = document.getElementById("chat-messages");
  if (!box) return;
  var note = document.createElement("div");
  note.className = "auto-build-note";
  note.textContent = uiText("auto_build_notice");
  box.appendChild(note);
  box.scrollTop = box.scrollHeight;
}
async function openBatchPrompts() {
  const panel = document.getElementById("batch-prompts-panel");
  const list = document.getElementById("batch-prompts-list");
  if (!panel || !list) return;
  panel.style.display = "block";
  list.innerHTML = "";
  const targetEl = document.getElementById("compile-target");
  const target = targetEl && targetEl.value.trim() ? targetEl.value.trim() : "";
  if (!target) {
    list.textContent = uiText("batch_prompts_none");
    return;
  }
  let data = null;
  try {
    const resp = await fetch("/api/architect/scan-prompts", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target})
    });
    data = await resp.json();
  } catch (e) {
    data = null;
  }
  const prompts = (data && Array.isArray(data.prompts)) ? data.prompts : [];
  if (!prompts.length) {
    list.textContent = uiText("batch_prompts_none");
    return;
  }
  prompts.forEach(function (p) {
    const row = document.createElement("label");
    row.className = "row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = true;
    cb.value = String(p.file || "");
    const span = document.createElement("span");
    let label = p.file + " - " + p.title;
    if (p.depends_on && p.depends_on.length) {
      label += " (after " + p.depends_on.join(", ") + ")";
    }
    span.textContent = label;
    row.appendChild(cb);
    row.appendChild(span);
    list.appendChild(row);
  });
}
function _batchPromptsChecked() {
  const list = document.getElementById("batch-prompts-list");
  const files = [];
  if (list) {
    list.querySelectorAll("input[type=checkbox]").forEach(function (cb) {
      if (cb.checked && cb.value) files.push(cb.value);
    });
  }
  return files;
}
async function queueBatchPrompts(fullMode) {
  const out = document.getElementById("batch-prompts-output");
  const targetEl = document.getElementById("compile-target");
  const target = targetEl && targetEl.value.trim() ? targetEl.value.trim() : "";
  if (!target) {
    if (out) out.textContent = uiText("batch_prompts_none");
    return;
  }
  let files = _batchPromptsChecked();
  if (!files.length && fullMode) {
    await openBatchPrompts();
    files = _batchPromptsChecked();
  }
  if (!files.length) {
    if (out) out.textContent = uiText("batch_prompts_none");
    return;
  }
  let data = null;
  try {
    const resp = await fetch("/api/architect/batch-prompts", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, selected: files})
    });
    data = await resp.json();
  } catch (e) {
    data = null;
  }
  if (out) {
    out.textContent = (data && data.ok) ? uiText("batch_prompts_done")
      : uiText("batch_prompts_none");
  }
}

async function publishBlueprints() {
  const out = document.getElementById("compile-output");
  const target = document.getElementById("compile-target").value.trim();
  if (!target) {
    out.innerHTML = '<span class="err-text">Choose a project folder first.</span>';
    return;
  }
  const btn = document.getElementById("publish-blueprints-btn");
  btn.disabled = true;
  out.innerHTML = '<span class="muted">Publishing blueprints to a local commit (nothing is pushed)...</span>';
  try {
    const resp = await fetch("/api/architect/publish-blueprints", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target})
    });
    const data = await resp.json();
    if (data && data.write_guard_blocked) {
      showWriteGuardModal(data.error || "The safety checks did not pass, so nothing was committed.");
      out.innerHTML = '<span class="err-text">' + esc(data.error || "Commit blocked by the safety checks.") + '</span>';
      return;
    }
    if (data && data.ok) {
      if (data.committed) {
        out.innerHTML = '<span class="ok-text">Blueprints committed locally on your current branch. Nothing was pushed - merging into main stays your decision.</span>';
      } else {
        out.innerHTML = '<span class="muted">' + esc(data.reason || "No blueprint changes to commit.") + '</span>';
      }
    } else {
      out.innerHTML = '<span class="err-text">' + esc((data && data.error) || "The publish could not be completed.") + '</span>';
    }
  } catch (e) {
    out.innerHTML = '<span class="err-text">Publish transport error: ' + esc(String(e)) + '</span>';
  } finally {
    btn.disabled = false;
  }
}
async function handoffCompiledBlueprint(data, target) {
  try {
    const resp = await fetch("/api/architect/handoff", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({project_path: target, branch: (data && data.branch) || null, worktree_path: (data && data.worktree_path) || null})
    });
    const res = await resp.json();
    if (res && res.ok) {
      const box = document.getElementById("compile-output");
      if (box) box.innerHTML += "<br><span class=\"ok-text\">Blueprint handoff complete - sanitized, merged with the red-test bypass, queued; the overnight runner takes it from here.</span>";
    } else if (res && res.error) {
      const box = document.getElementById("compile-output");
      if (box) box.innerHTML += "<br><span class=\"err-text\">" + esc(res.error) + "</span>";
    }
  } catch (e) {
    // best effort: the enqueue below still covers the queue handoff
  }
}
async function compileProject() {
  const out = document.getElementById("compile-output");
  const target = document.getElementById("compile-target").value.trim();
  if (!target) {
    out.innerHTML = "<span class=\"err-text\">Choose a project folder first.</span>";
    return;
  }
  if (!chatHistory.length && !approvedPlanMessages.length) {
    out.innerHTML = "<span class=\"err-text\">Describe your idea in the chat first so there is something to build from.</span>";
    return;
  }
  if (studioMode === "plan" && !approvedPlanMessages.length) {
    out.innerHTML = "<span class=\"err-text\">Plan Mode is on: review the plan card and press Approve Plan first, or switch to Act Mode.</span>";
    return;
  }
  let approved_plan = false;
  let transcript;
  if (approvedPlanMessages.length) {
    approved_plan = true;
    transcript = approvedPlanMessages.map(function (m) {
      return m.role + ": " + m.content;
    }).join("\n");
  } else {
    transcript = chatHistory.map(function (m) {
      return m.role + ": " + m.content;
    }).join("\n");
  }
  const mode = document.getElementById("compile-mode").value;
  const btn = document.getElementById("compile-btn");
  btn.disabled = true;
  var stageList = [
    "Stage 1 - Architecture (ARCHITECTURE.md)",
    "Stage 2 - Task Plan (tasks.json)",
    "Stage 3 - Red Tests (tests/)"
  ];
  var progressHtml =
    "<span class=\"muted\">Building project files in an isolated worktree...</span><br>";
  for (var s = 0; s < stageList.length; s++) {
    progressHtml += "<span class=\"muted\">[ ... ] " + stageList[s] +
      " - running</span><br>";
  }
  out.innerHTML = progressHtml;
  try {
    const resp = await fetch("/api/architect/compile", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({transcript: transcript, target_path: target, mode: mode, approved_plan: approved_plan, custom_rules: document.getElementById("custom-arch-apply").checked})
    });
    const data = await resp.json();
      if (data && data.write_guard_blocked) {
        showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
        out.innerHTML = '<span class="err-text">' + esc(data.error || 'Save blocked by the safety lock.') + '</span>';
        return;
      }
    if (data && data.ok) {
      let html = "<span class=\"ok-text\">Project files created. Written: " +
        esc((data.written || []).join(", ") || "none") + "</span>";
      html += "<br><span class=\"muted\">[ OK ] Stage 1 - Architecture " +
        "(ARCHITECTURE.md) | [ OK ] Stage 2 - Task Plan (tasks.json) | " +
        "[ OK ] Stage 3 - Red Tests (tests/)</span>";
      let tech = "";
      if (data.worktree_path) {
        tech += "<div class=\"mono muted\">worktree_path: " + esc(data.worktree_path) + "</div>";
      }
      if (data.backup_dir) {
        tech += "<div class=\"mono muted\">backup_dir: " + esc(data.backup_dir) + "</div>";
      }
      if (data.branch) {
        tech += "<div class=\"mono muted\">branch: " + esc(data.branch) + "</div>";
      }
      if (data.requested_mode) {
        tech += "<div class=\"muted\">requested mode: " + esc(data.requested_mode) +
          " (advisory - routing stayed on the continuation path, audited with git diff)</div>";
      }
      const errs = data.errors || [];
      if (errs.length) {
        tech += "<div class=\"err-text mono\">" + esc(errs.join("; ")) + "</div>";
      }
      tech += "<div class=\"mono muted\">Backups are kept for rollback; cleanup is manual.</div>";
      if (tech) {
        html += "<details class=\"tech-details\"><summary>Technical details</summary>" + tech + "</details>";
      }
      html += "<br><span class=\"ok-text\">Project queued for queue_runner - the overnight build takes it from here; no manual merge needed.</span>";
      out.innerHTML = html;
      document.getElementById("queue-path").value = target;
      const parts = target.split("/").filter(function (s) { return s; });
      if (parts.length) {
        document.getElementById("queue-name").value = parts[parts.length - 1];
      }
      // T70 (§20): seamless blueprint handoff - sanitize + bypass merge
      // + queue + spawn the runner in one click; the red Stage-3 tests
      // never block. Happens before the (dedupe-safe) enqueue.
      if (data.branch && data.branch.indexOf("agent/compile-") === 0) {
        await handoffCompiledBlueprint(data, target);
      }
      // T65 (§14.18): seamless handoff - queue the project for
      // queue_runner right away; no manual merge or second click.
      enqueueProject();
      out.innerHTML += "<br><div class=\"build-handoff-banner\"><button class=\"primary\" onclick=\"switchTab('monitor')\">" + esc(uiText("view_build_banner")) + "</button></div>";
    } else {
      const errMsg = (data && data.error) || "";
      const errList = (data && Array.isArray(data.errors)) ? data.errors.join("; ") : "";
      const stageHints = {
        "stage 1": "Recovery: build again, simplify the idea in chat, or name the six sections explicitly.",
        "stage 2": "Recovery: make the scope concrete in chat (files, tickets, verify commands), then build again.",
        "stage 3": "Recovery: review the planned test paths and signatures in chat, then build again."
      };
      const stageHit = (errMsg + " " + errList).match(/stage [123]/);
      let failHtml = "<span class=\"err-text\">The build could not be completed.";
      if (stageHit) {
        failHtml += " " + stageHit[0] + " failed.";
      }
      failHtml += "</span>";
      if (stageHit && stageHints[stageHit[0]]) {
        failHtml += "<br><span class=\"muted\">" + stageHints[stageHit[0]] + "</span>";
      }
      failHtml += "<details class=\"tech-details\"><summary>Technical details</summary>" +
        "<div class=\"err-text mono\">" + esc(errMsg || errList || "unknown error") + "</div>" +
        "</details>";
      out.innerHTML = failHtml;
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">The build could not be completed (connection problem): " + esc(String(e)) + "</span>";
  } finally {
    btn.disabled = false;
  }
}

async function enqueueProject() {
  const out = document.getElementById("queue-output");
  const name = document.getElementById("queue-name").value.trim();
  const path = document.getElementById("queue-path").value.trim();
  if (!name || !path) {
    out.innerHTML = "<span class=\"err-text\">Enter a project name and project folder.</span>";
    return;
  }
  const priority = parseInt(document.getElementById("queue-priority").value, 10);
  const body = {
    name: name,
    path: path,
    priority: (isNaN(priority) ? 1 : priority),
    run_now: document.getElementById("queue-run-now").checked
  };
  const btn = document.getElementById("queue-btn");
  btn.disabled = true;
  try {
    const resp = await fetch("/api/architect/queue", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    const data = await resp.json();
    if (data && data.queued) {
      out.innerHTML = "<span class=\"ok-text\">" +
        (data.duplicate ? "Already in the queue" : "Added to the queue") + " - " +
        esc(data.projects) + " project(s) total.</span>";
      loadState();
    } else {
      out.innerHTML = "<span class=\"err-text\">Could not add to the queue: " +
        esc((data && data.error) || "unknown") + "</span>";
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">Could not add to the queue (connection problem).</span>";
  } finally {
    btn.disabled = false;
  }
}
async function loadAll() {
  await loadState();
  loadCommits();
  loadReport();
  loadRoles();
  loadMorningPrompt();
  loadAnalytics();
}

// state poll every 5 seconds; the dashboard default port is 3000;
// backup dirs and compile worktrees are kept for rollback - cleanup stays manual
initLanguage();
loadAll();
setInterval(function () { loadState(); }, 5000);
startBuildNarrationPoll();

// ---- GUI Tester (visual QA) + write-guard warning modal (section 15) ----
let visualQaTimer = null;

function showWriteGuardModal(message) {
  const text = document.getElementById('write-guard-modal-text');
  if (text && message) text.textContent = message;
  document.getElementById('write-guard-modal').hidden = false;
}

function dismissWriteGuard() {
  document.getElementById('write-guard-modal').hidden = true;
}

function renderVisualQaState(state) {
  if (!state) return;
  // AR-004: a retained operation refusal is not execution state - no
  // state render (including an outstanding in-flight response) may
  // overwrite it.
  if (visualQaRefusal) return;
  const status = document.getElementById('visual-qa-status');
  const caption = document.getElementById('visual-qa-caption');
  const shot = document.getElementById('visual-qa-screenshot');
  const cursor = document.getElementById('visual-qa-cursor');
  const box = document.getElementById('visual-qa-prompt-box');
  if (status) {
    status.textContent = state.running ? 'Live walkthrough running...'
      : (state.stopped ? 'Stopped.'
        : (state.step ? 'Finished - ' + state.step + ' of ' + state.total + ' step(s) reviewed.'
          : 'Idle - press Test GUI Live to start the walkthrough.'));
  }
  if (caption) caption.textContent = state.caption || '';
  if (shot && state.screenshot) shot.src = state.screenshot;
  if (cursor) {
    if (state.running && state.cursor && shot && shot.naturalWidth && shot.naturalHeight) {
      cursor.hidden = false;
      cursor.style.left = (100 * state.cursor.x / shot.naturalWidth) + '%';
      cursor.style.top = (100 * state.cursor.y / shot.naturalHeight) + '%';
    } else {
      cursor.hidden = true;
    }
  }
  if (box && state.prompt) box.value = state.prompt;
}

async function pollVisualQaState() {
  const gen = visualQaPollGen;
  try {
    const resp = await fetch('/api/visual-qa/state');
    const state = await resp.json();
    // AR-004: discard outstanding responses that predate a newer
    // refusal or run attempt.
    if (gen !== visualQaPollGen || visualQaRefusal) return;
    renderVisualQaState(state);
    if (!state.running && visualQaTimer) {
      clearInterval(visualQaTimer);
      visualQaTimer = null;
    }
  } catch (e) { /* keep the last known state on a transient miss */ }
}

async function runVisualQa() {
  const status = document.getElementById('visual-qa-status');
  // AR-004: a new attempt dismisses a retained refusal; the generation
  // counter invalidates any outstanding state poll.
  visualQaRefusal = null;
  visualQaPollGen++;
  if (status) status.textContent = 'Starting the live walkthrough...';
  try {
    const resp = await fetch('/api/visual-qa/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
    const data = await resp.json();
    if (data && data.write_guard_blocked) {
      showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
    }
    // AR-004: distinguish execution state from operation outcome - a
    // refused launch is an outcome retained until dismissal or a
    // subsequent operation. No execution exists to poll, so the poll
    // loop must never start: idle state rendering would erase the
    // refusal (browser acceptance defect 1).
    if (resp.ok === false) {
      visualQaRefusal = 'The live test could not start: ' +
        String((data && data.error) ||
          ('the server refused the request (HTTP ' + resp.status + ')'));
      if (status) status.textContent = visualQaRefusal;
      if (visualQaTimer) { clearInterval(visualQaTimer); visualQaTimer = null; }
      return;
    }
  } catch (e) {
    visualQaRefusal = 'The live test could not start: ' + String(e);
    if (status) status.textContent = visualQaRefusal;
    if (visualQaTimer) { clearInterval(visualQaTimer); visualQaTimer = null; }
    return;
  }
  if (visualQaTimer) clearInterval(visualQaTimer);
  visualQaTimer = setInterval(pollVisualQaState, 1000);
  pollVisualQaState();
}

async function stopVisualQa() {
  const status = document.getElementById('visual-qa-status');
  // AR-004 (final bounded lifecycle correction): a refused launch is an
  // operation outcome, not proof that no execution exists - a retained
  // refusal must never prevent the independent Stop request from
  // reaching the server. Dismissal keeps the asynchronous response
  // protections: the generation bump invalidates outstanding polls.
  const gen = ++visualQaPollGen;
  visualQaRefusal = null;
  if (status) status.textContent = 'Stopping after the current step...';
  try {
    await fetch('/api/visual-qa/stop', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
  } catch (e) { /* reconciled against the authoritative state below */ }
  // AR-004 (unified outcome reconciliation): every Stop - regardless
  // of whether a launch refusal was previously retained - reconciles
  // its outcome against the authoritative persisted state. No active
  // polling loop is assumed to exist (a repeated Stop while idle has
  // none), and a refusal is never treated as execution-state evidence:
  // a refused launch may have masked a live execution, so the state
  // read is the single source of truth for any claim.
  try {
    const resp = await fetch('/api/visual-qa/state');
    const state = await resp.json();
    if (gen !== visualQaPollGen) return;  // superseded by a newer operation
    // An execution-state claim requires HTTP success AND an explicit
    // boolean state.running; absent or malformed evidence is never a
    // not-running proof (review finding: evidence validity).
    if (!resp.ok || !state || typeof state.running !== "boolean") {
      throw new Error("execution-state evidence unavailable");
    }
    if (state.running === true) {
      // authoritative evidence: an execution exists - surface the live
      // state and resume polling so the stop outcome is presented.
      if (!visualQaTimer) {
        visualQaTimer = setInterval(pollVisualQaState, 1000);
      }
      renderVisualQaState(state);
    } else if (status && state.running === false) {
      // Only the explicit boolean false establishes the not-running
      // outcome (every other shape was rejected above) - the claim is
      // grounded in the persisted state, not in the retained refusal.
      status.textContent = 'No walkthrough is running.';
    }
  } catch (e) {
    // An unsuccessful, malformed or unreachable state response leaves
    // execution state unconfirmed - surfaced as such, never as a false
    // absence claim and never as an indefinite stopping claim. The
    // generation guard keeps a superseded operation from writing.
    if (gen !== visualQaPollGen) return;
    if (status) status.textContent = 'Execution state unconfirmed - the walkthrough state could not be verified.';
  }
}

function copyVisualQaPrompt() {
  const box = document.getElementById('visual-qa-prompt-box');
  const text = box ? box.value : '';
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text);
  }
}

function sendVisualQaToStudio() {
  const box = document.getElementById('visual-qa-prompt-box');
  const input = document.getElementById('chat-input');
  if (box && input && box.value) input.value = box.value;
  switchTab('architect');
  if (input) input.focus();
}

// ---- §17.1/§17.2 scope-expansion handoff + §17.4 telemetry ----

function copyMorningPrompt() {
  const box = document.getElementById("morning-prompt-box");
  if (!box || !box.value) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(box.value);
  }
}

function sendToExpandScope(source) {
  let text = "";
  if (source === "visualqa") {
    const qa = document.getElementById("visual-qa-prompt-box");
    text = qa ? qa.value : "";
  } else {
    const box = document.getElementById("morning-prompt-box");
    text = box ? box.value : "";
  }
  if (!text) return;
  switchTab("architect");
  const input = document.getElementById("expand-scope-input");
  const target = document.getElementById("expand-scope-target");
  if (input) input.value = text;
  if (target && !target.value) {
    const src = document.getElementById("compile-target");
    if (src) target.value = src.value || "";
  }
  expandProjectScope();
}

let preReleaseAuditLast = null;

async function runPreReleaseAudit() {
  const target = document.getElementById("pre-release-audit-target");
  const output = document.getElementById("pre-release-audit-output");
  const btn = document.getElementById("pre-release-audit-btn");
  const folder = target ? target.value.trim() : "";
  if (!folder) {
    if (output) { output.textContent = "Project folder is required."; output.className = "status-box warn"; }
    return;
  }
  if (btn) btn.disabled = true;
  if (output) { output.textContent = "Auditing..."; output.className = "status-box"; }
  try {
    const resp = await fetch("/api/pre-release-audit", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: folder})
    });
    const data = await resp.json();
    preReleaseAuditLast = data;
    const cls = data.status === "ready" ? "ok" : (data.status === "blocked" ? "bad" : "warn");
    if (output) { output.textContent = (data.status || "unknown") + ": " + (data.summary || ""); output.className = "status-box " + cls; }
  } catch (err) {
    if (output) { output.textContent = "Audit failed - see the console."; output.className = "status-box bad"; }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function preReleaseAuditAutoFix() {
  const data = preReleaseAuditLast;
  const input = document.getElementById("expand-scope-input");
  if (!data || !data.fix_prompt) return;
  if (input) input.value = data.fix_prompt;
}

async function expandProjectScope(force) {
  const input = document.getElementById("expand-scope-input");
  const target = document.getElementById("expand-scope-target");
  const output = document.getElementById("expand-scope-output");
  const btn = document.getElementById("expand-scope-btn");
  const ideas = input ? input.value.trim() : "";
  const folder = target ? target.value.trim() : "";
  if (!ideas || !folder) {
    if (output) { output.textContent = "Feature ideas and a project folder are required."; output.className = "status-box warn"; }
    return;
  }
  if (btn) btn.disabled = true;
  if (output) { output.textContent = "Expanding scope..."; output.className = "status-box"; }
  try {
    const bodyObj = {target_path: folder, ideas: ideas};
    if (force) bodyObj.force_override = true;
    const res = await fetch("/api/architect/expand-scope", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(bodyObj)
    });
    if (res.status === 423) {
      showWriteGuardModal("Save blocked: the write guard failed.");
      if (output) { output.textContent = "Blocked by the write guard - nothing was changed."; output.className = "status-box bad"; }
      return;
    }
    const data = await res.json();
    if (data.ok) {
      if (output) { output.textContent = "Scope expanded: " + (data.written || []).join(", "); output.className = "status-box ok"; }
      if (input) input.value = "";
      loadAll();
    } else if (data.scope_blocked) {
      if (output) {
        output.innerHTML = esc(data.warning || "This request goes beyond the project's vision.")
          + '<div class="muted">Leaner alternative: ' + esc(data.lean_alternative || "Stick to the listed v1.0 ship criteria.") + "</div>"
          + '<button class="secondary" onclick="overrideVisionExpand()">Override Vision & Build Anyway</button>';
        output.className = "status-box warn";
      }
    } else {
      if (output) { output.textContent = (data.error || "Expansion failed") + ": " + ((data.errors || []).join("; ")); output.className = "status-box bad"; }
    }
  } catch (err) {
    if (output) { output.textContent = "Expansion request failed: " + err; output.className = "status-box bad"; }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function loadVision() {
  const out = document.getElementById("vision-output");
  const box = document.getElementById("vision-text");
  const target = document.getElementById("compile-target");
  const folder = target ? target.value.trim() : "";
  if (!folder) {
    if (out) { out.textContent = "Choose a project folder first."; out.className = "status-box warn"; }
    return;
  }
  if (out) { out.textContent = "Loading vision..."; out.className = "status-box"; }
  fetch("/api/architect/vision?target_path=" + encodeURIComponent(folder))
    .then(function (res) { return res.json(); })
    .then(function (data) {
      if (data && data.exists && box) {
        box.value = data.content || "";
        if (out) { out.textContent = "Vision loaded."; out.className = "status-box ok"; }
      } else {
        if (box) box.value = "";
        if (out) { out.textContent = "No VISION.md yet - describe the project's core purpose and MVP goal in the chat, or type it here and press Save Vision."; out.className = "status-box"; }
      }
    })
    .catch(function (e) {
      if (out) { out.textContent = "Vision load failed: " + e; out.className = "status-box bad"; }
    });
}

function saveVision() {
  const out = document.getElementById("vision-output");
  const box = document.getElementById("vision-text");
  const target = document.getElementById("compile-target");
  const folder = target ? target.value.trim() : "";
  if (!folder) {
    if (out) { out.textContent = "Choose a project folder first."; out.className = "status-box warn"; }
    return;
  }
  if (out) { out.textContent = "Saving vision..."; out.className = "status-box"; }
  fetch("/api/architect/vision", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({target_path: folder, content: box ? box.value : ""})
  })
    .then(function (res) { return res.json(); })
    .then(function (data) {
      if (data && data.ok) {
        if (out) { out.textContent = "Vision saved to VISION.md."; out.className = "status-box ok"; }
      } else {
        if (out) { out.textContent = (data && data.error) || "The vision could not be saved."; out.className = "status-box bad"; }
      }
    })
    .catch(function (e) {
      if (out) { out.textContent = "Vision save failed: " + e; out.className = "status-box bad"; }
    });
}

function overrideVisionExpand() {
  expandProjectScope(true);
}

async function loadMorningPrompt() {
  try {
    const res = await fetch("/api/morning-prompt");
    const data = await res.json();
    const box = document.getElementById("morning-prompt-box");
    if (box) box.value = data.prompt || "";
  } catch (e) { /* keep the previous prompt */ }
}

async function loadAnalytics() {
  const grid = document.getElementById("analytics-grid");
  if (!grid) return;
  try {
    const res = await fetch("/api/analytics");
    const data = await res.json();
    const entries = Object.entries(data.analytics || {});
    if (!entries.length) {
      grid.innerHTML = '<div class="kpi"><div class="k" data-i18n="no_telemetry">No telemetry yet</div></div>';
      applyLanguage(currentLang);
      return;
    }
    grid.innerHTML = entries.map(function (pair) {
      const tid = pair[0], e = pair[1];
      const temp = (e.peak_gpu_temp_c === null || e.peak_gpu_temp_c === undefined) ? "-" : e.peak_gpu_temp_c + "°C";
      return '<div class="kpi"><div class="k">' + esc(tid) + '</div>' +
        '<div class="v">' + esc(String(e.runs || 0)) + ' run(s)</div>' +
        '<div class="v" style="font-size:0.8rem;">' + esc(String(e.prompt_tokens || 0)) + ' in / ' +
        esc(String(e.completion_tokens || 0)) + ' out tokens · ' + esc(String(e.tokens_per_sec || 0)) + ' tok/s · ' +
        esc(String(e.elapsed_sec || 0)) + 's · peak ' + esc(temp) + '</div></div>';
    }).join("");
  } catch (e) { /* keep the previous grid */ }
}
