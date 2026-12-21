/**
 * BenchLab Pro Frontend Controller (5-Tab SPA + Synthetic/Real-World + Gaming Matrix).
 */

const VIEW_TITLES = {
  dashboard: "1. Chuẩn bị & Môi trường Lab",
  offline: "2. Offline Installer (Game & Silent Apps)",
  perf: "3. Performance Benchmark (Tool Readiness · Synthetic · Real-World)",
  display: "4. Display & Color Calibration Lab",
  network: "5. Connectivity, I/O & System Latency Lab",
  monitor: "6. Live Execution Monitor",
  results: "7. Results & Runs Viewer",
};

let chartCtrl = null;
let logVizCtrl = null;
let suitesData = { presets: {}, tests: [] };
let activePreset = "";
let currentRunStatus = "IDLE";
let latestUpdateInfo = null;
let offlineConfig = {};
let offlineModule = "steam";
let offlineItems = [];
let offlinePollTimer = null;
let ws = null;

async function apiGet(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`GET ${path} -> ${res.status}`);
  return res.json();
}

async function apiPost(path, body = {}) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`POST ${path} -> ${res.status}`);
  return res.json();
}

function switchView(viewId) {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewId);
  });
  document.querySelectorAll(".view").forEach((el) => {
    el.classList.toggle("active", el.id === `view-${viewId}`);
  });
  document.getElementById("pageTitle").textContent = VIEW_TITLES[viewId] || viewId;

  if (viewId === "monitor" && chartCtrl) {
    setTimeout(() => chartCtrl.resize(), 30);
  }
  if (viewId === "results") {
    refreshRuns();
  }
  if (viewId === "offline") {
    loadOfflineConfig();
  }
}

function switchSubtab(subId) {
  document.querySelectorAll(".subtab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.subtab === subId);
  });
  document.querySelectorAll(".subtab-pane").forEach((el) => {
    el.classList.toggle("active", el.id === `subtab-${subId}`);
  });
}

function renderSystem(data) {
  const modeText = data.mode === "mock" ? "MOCK SIMULATION (macOS)" : "WINDOWS NATIVE";
  document.getElementById("modeBadge").textContent = modeText;
  document.getElementById("runPathPreview").textContent = data.run_path_preview;
  document.getElementById("inputMachineAlias").value = data.machine_info.machine_alias || "";
  document.getElementById("inputRunTag").value = data.run_tag || "AC_BestPerf";
  document.getElementById("mockToolbar").style.display = data.mode === "mock" ? "flex" : "none";

  const hw = data.machine_info.hardware;
  const sys = data.machine_info.system;
  const env = data.metadata.os_environment;
  const rows = [
    ["Máy / Model", `${sys.manufacturer} ${sys.model}`],
    ["CPU", `${hw.cpu.name} (${hw.cpu.physical_cores}C / ${hw.cpu.logical_threads}T)`],
    ["GPU Chính", `${hw.gpus[0].name} (${hw.gpus[0].vram_mb} MB VRAM)`],
    ["RAM", `${hw.memory.total_gb} GB ${hw.memory.type} @ ${hw.memory.speed_mts} MT/s`],
    ["Ổ đĩa đích", `${hw.storage_target.drive_letter} ${hw.storage_target.model}`],
    ["Màn hình & DPI", `${hw.display.resolution_physical} @ ${hw.display.refresh_rate_hz}Hz (${hw.display.windows_dpi_scale_pct}% DPI)`],
    ["Pin (Design / Full)", `${hw.battery.design_capacity_mwh} / ${hw.battery.full_charge_capacity_mwh} mWh (Wear ${hw.battery.wear_pct}%)`],
    ["OS / BIOS / Driver", `${env.os_name} · BIOS ${env.bios_version} · GPU ${env.gpu_driver_version}`],
  ];
  document.getElementById("hardwareSpecs").innerHTML = rows
    .map(([k, v]) => `<div class="spec-row"><span class="spec-key">${k}</span><span class="spec-val">${v}</span></div>`)
    .join("");

  document.getElementById("preflightList").innerHTML = data.preflight_checks
    .map(
      (c) => `
      <div class="preflight-item">
        <div>
          <div><strong>${c.label}</strong> — ${c.value}</div>
          <div class="pf-detail">${c.detail}</div>
        </div>
        <span class="badge badge-${c.status}">${c.status}</span>
      </div>`
    )
    .join("");

  const swList = data.software_checks || [];
  renderSoftwareTable(swList);

  const avList = data.antivirus || [];
  const avText = avList.length ? avList.map((a) => `${a.name} (${a.enabled ? "ON" : "OFF"})`).join(", ") : "Unknown";
  document.getElementById("avSummaryPill").textContent = `AV: ${avText}`;

  const pt = data.power_timeouts;
  const ptEl = document.getElementById("powerTimeoutSummary");
  const btnSleep = document.getElementById("btnDisableSleepScreen");
  if (pt && ptEl) {
    ptEl.innerHTML = `<strong>Screen Off:</strong> Pin (Battery) <code>${pt.screen_dc_label}</code> · Cắm sạc (Plug-in) <code>${pt.screen_ac_label}</code> &nbsp;|&nbsp; <strong>Sleep:</strong> Pin (Battery) <code>${pt.sleep_dc_label}</code> · Cắm sạc (Plug-in) <code>${pt.sleep_ac_label}</code>`;
    ptEl.style.color = pt.all_never ? "#86efac" : "#fcd34d";
  }
  if (pt && btnSleep) {
    btnSleep.textContent = pt.all_never ? "Sleep & Screen Off: Đang Tắt (Never)" : "Turn Off Sleep & Screen Off";
  }
}

const ICON_CHECK_SVG = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>`;
const ICON_DOWNLOAD_SVG = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line></svg>`;
const ICON_LINK_SVG = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path><polyline points="15 3 21 3 21 9"></polyline><line x1="10" y1="14" x2="21" y2="3"></line></svg>`;

const ICON_SPINNER_SVG = `<svg class="spin" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M21 12a9 9 0 1 1-6.219-8.56"></path></svg>`;

function _renderSwRows(items) {
  return items
    .map((s) => {
      const isReady = s.status === "pass";
      const nameCls = isReady ? "sw-name-ready" : "sw-name-missing";
      const verText = s.version ? s.version : (isReady ? "Sẵn sàng" : (s.group === "game" ? "Chưa cài" : "Missing"));
      const pathHtml = s.path
        ? `<div class="sw-path-line"><code title="${s.path}">${s.path}</code></div>`
        : `<div class="sw-path-line"><span class="pf-detail">${s.method || "—"}</span></div>`;

      let actionHtml = `<span class="sw-icon-ok" title="Đã sẵn sàng">${ICON_CHECK_SVG}</span>`;
      if (!isReady) {
        const isExternal = s.id === "cinebench_2024" || s.id === "3dmark_demo";
        if (s.can_auto_install) {
          const btnCls = isExternal ? "sw-btn-warn sw-btn-dl btn-install-tool" : "btn-primary sw-btn-dl btn-install-tool";
          actionHtml = `<button class="${btnCls}" data-tool-id="${s.id}" data-external="${isExternal ? "1" : "0"}" title="${isExternal ? "Mở trang tải / Store" : "Tải và cài đặt bản mới nhất"}">${ICON_DOWNLOAD_SVG}</button>`;
        } else if (s.manual_url) {
          actionHtml = `<a class="sw-btn-warn sw-btn-dl" href="${s.manual_url}" target="_blank" title="Mở trang tải / Steam">${ICON_LINK_SVG}</a>`;
        } else {
          actionHtml = `<span class="pf-detail">—</span>`;
        }
      }
      return `
      <tr>
        <td class="sw-cell-name">
          <div class="${nameCls}">${s.name}</div>
          ${pathHtml}
        </td>
        <td class="sw-ver">${verText}</td>
        <td class="sw-action-cell">${actionHtml}</td>
      </tr>`;
    })
    .join("");
}

function renderSoftwareTable(swList) {
  const readyCount = swList.filter((s) => s.status === "pass").length;
  document.getElementById("swReadyCount").textContent = `${readyCount}/${swList.length}`;
  document.getElementById("swSummaryPill").textContent = `Sẵn sàng: ${readyCount}/${swList.length} công cụ`;

  const groups = {
    core: { bodyId: "swBodyCore", countId: "swCountCore", items: [] },
    target: { bodyId: "swBodyTarget", countId: "swCountTarget", items: [] },
    game: { bodyId: "swBodyGame", countId: "swCountGame", items: [] },
  };
  for (const s of swList) {
    const g = groups[s.group] ? s.group : "core";
    groups[g].items.push(s);
  }

  for (const g of Object.values(groups)) {
    const ok = g.items.filter((x) => x.status === "pass").length;
    const countEl = document.getElementById(g.countId);
    if (countEl) countEl.textContent = `${ok}/${g.items.length}`;
    const bodyEl = document.getElementById(g.bodyId);
    if (bodyEl) bodyEl.innerHTML = _renderSwRows(g.items);
  }

  document.querySelectorAll(".btn-install-tool").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const tid = btn.dataset.toolId;
      const isExternal = btn.dataset.external === "1";
      if (!isExternal) {
        btn.disabled = true;
        btn.innerHTML = ICON_SPINNER_SVG;
      }
      try {
        const res = await apiPost("/api/software/install", { tool_id: tid });
        const didOpenExternal = (res.results || []).some((r) => r.opened_external);
        if (didOpenExternal) {
          btn.classList.remove("btn-primary");
          btn.classList.add("sw-btn-warn");
          btn.innerHTML = ICON_DOWNLOAD_SVG;
        } else {
          renderSoftwareTable(res.software_checks || []);
        }
      } catch (err) {
        btn.disabled = false;
        btn.innerHTML = ICON_DOWNLOAD_SVG;
      }
    });
  });
}

function updateSelectedCount() {
  const count = document.querySelectorAll(".test-checkbox:checked").length;
  document.getElementById("selectedCountPill").textContent = `Đã chọn: ${count} bài`;
}

function renderGroupedTests(targetId, tests) {
  const grouped = {};
  for (const t of tests) {
    if (!grouped[t.category]) grouped[t.category] = [];
    grouped[t.category].push(t);
  }
  document.getElementById(targetId).innerHTML = Object.entries(grouped)
    .map(
      ([cat, items]) => `
      <div class="test-group">
        <div class="test-group-title">${cat}</div>
        ${items
          .map(
            (t) => `
            <div class="test-item">
              <label>
                <input type="checkbox" class="test-checkbox" value="${t.id}" />
                <span>${t.name}</span>
              </label>
              <span class="badge badge-pass">${t.mode}</span>
            </div>`
          )
          .join("")}
      </div>`
    )
    .join("");
}

function renderPresetsForTier(targetId, tier) {
  const host = document.getElementById(targetId);
  host.innerHTML = Object.entries(suitesData.presets)
    .filter(([, p]) => p.tier === tier)
    .map(
      ([id, p]) => `
      <button class="preset-card ${id === activePreset ? "active" : ""}" data-preset="${id}">
        <div class="preset-title">${p.label}</div>
        <div class="preset-desc">${p.description}</div>
      </button>`
    )
    .join("");

  host.querySelectorAll(".preset-card").forEach((btn) => {
    btn.addEventListener("click", () => applyPreset(btn.dataset.preset));
  });
}

function renderSuites(data) {
  suitesData = data;
  renderPresetsForTier("presetGridSynthetic", "synthetic");
  renderPresetsForTier("presetGridRealWorld", "real_world");

  renderGroupedTests("testGroupsSynthetic", data.tests.filter((t) => t.suite_tier === "synthetic"));
  renderGroupedTests("testGroupsWork", data.tests.filter((t) => t.suite_tier === "real_work"));
  renderGroupedTests("testGroupsGame", data.tests.filter((t) => t.suite_tier === "real_game"));

  document.querySelectorAll(".test-checkbox").forEach((cb) => {
    cb.addEventListener("change", updateSelectedCount);
  });

  updateSelectedCount();
}

function applyPreset(presetId) {
  activePreset = presetId;
  const preset = suitesData.presets[presetId];
  if (!preset) return;
  document.querySelectorAll(".preset-card").forEach((c) => {
    c.classList.toggle("active", c.dataset.preset === presetId);
  });
  document.getElementById("inputLoops").value = preset.loops || 1;
  const setIds = new Set(preset.tests);
  document.querySelectorAll("#view-perf .test-checkbox").forEach((cb) => {
    cb.checked = setIds.has(cb.value);
  });
  updateSelectedCount();
}

function getGamingSettings() {
  const resolutions = Array.from(document.querySelectorAll(".game-res-cb:checked")).map((c) => c.value);
  return {
    resolutions: resolutions.length ? resolutions : ["1080p"],
    ray_tracing: document.getElementById("selRayTracing").value,
    upscaler: document.getElementById("selUpscaler").value,
    frame_gen: document.getElementById("chkFrameGen").checked,
  };
}

function updateTelemetryKPI(s) {
  document.getElementById("kpiCpuTemp").textContent = s.cpu_temp_c.toFixed(1);
  document.getElementById("kpiCpuPower").textContent = s.cpu_power_w.toFixed(1);
  document.getElementById("kpiCpuClock").textContent = Math.round(s.cpu_eff_clock_mhz);
  document.getElementById("kpiGpuTemp").textContent = s.gpu_temp_c > 0 ? s.gpu_temp_c.toFixed(1) : "SLEEP";
  document.getElementById("kpiGpuPower").textContent = s.gpu_power_w.toFixed(1);
  document.getElementById("kpiGpuHotspot").textContent = s.gpu_hotspot_c > 0 ? s.gpu_hotspot_c.toFixed(1) : "--";
  document.getElementById("kpiBatPct").textContent = s.battery_pct;
  document.getElementById("kpiDischarge").textContent = s.discharge_rate_w.toFixed(2);
  document.getElementById("kpiSsdTemp").textContent = s.ssd_temp_c.toFixed(1);

  document.getElementById("flagCpuTherm").classList.toggle("tripped", !!s.throttle_cpu_thermal);
  document.getElementById("flagCpuPl").classList.toggle("tripped", !!s.throttle_cpu_pl);
  document.getElementById("flagCpuEdp").classList.toggle("tripped", !!s.throttle_cpu_edp);
  document.getElementById("flagGpuPwr").classList.toggle("tripped", !!s.throttle_gpu_power);

  document.getElementById("profilePill").textContent = `Profile: ${s.profile}`;
  document.querySelectorAll("#mockToolbar .btn-chip").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.profile === s.profile);
  });

  const tpCpuT = document.getElementById("tpLiveCpuTemp");
  const tpGpuT = document.getElementById("tpLiveGpuTemp");
  const tpTime = document.getElementById("tpLiveTime");
  const tpCpuW = document.getElementById("tpLiveCpuPower");
  const tpGpuW = document.getElementById("tpLiveGpuPower");
  if (tpCpuT) tpCpuT.textContent = `${Number(s.cpu_temp_c || 0).toFixed(1)} °C`;
  if (tpGpuT) tpGpuT.textContent = s.gpu_temp_c > 0 ? `${Number(s.gpu_temp_c).toFixed(1)} °C` : "SLEEP";
  if (tpCpuW) tpCpuW.textContent = `${Number(s.cpu_power_w || 0).toFixed(1)} W`;
  if (tpGpuW) tpGpuW.textContent = `${Number(s.gpu_power_w || 0).toFixed(1)} W`;
  if (tpTime) {
    const tSec = Number(s.elapsed_sec || 0);
    const ts = s.timestamp_ms ? new Date(s.timestamp_ms).toLocaleTimeString("vi-VN", { hour12: false }) : "";
    tpTime.textContent = ts ? `${ts} (${Math.round(tSec)}s)` : `${Math.round(tSec)}s`;
  }
  const ckCpu = document.getElementById("ckLiveCpuClock");
  const ckGpu = document.getElementById("ckLiveGpuClock");
  if (ckCpu) ckCpu.textContent = `${Math.round(s.cpu_eff_clock_mhz || 0)} MHz`;
  if (ckGpu) ckGpu.textContent = `${Math.round(s.gpu_clock_mhz || 0)} MHz`;

  if (chartCtrl) chartCtrl.pushSample(s);
}

const ICON_PAUSE_SVG = `<svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>`;
const ICON_PLAY_SVG = `<svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>`;

function updateRunState(st) {
  currentRunStatus = st.status || "IDLE";
  const pill = document.getElementById("runStatePill");
  pill.textContent = currentRunStatus;
  pill.className = "pill " + (
    currentRunStatus === "RUNNING" ? "pill-running" :
    currentRunStatus === "PAUSED" ? "pill-info" :
    currentRunStatus === "ABORTED" ? "pill-danger" : "pill-neutral"
  );
  const playPauseBtn = document.getElementById("btnPauseRun");
  if (playPauseBtn) {
    if (currentRunStatus === "RUNNING") {
      playPauseBtn.className = "ctrl-btn ctrl-pause";
      playPauseBtn.innerHTML = `${ICON_PAUSE_SVG}<span class="ctrl-label">PAUSE</span>`;
    } else if (currentRunStatus === "PAUSED" || st.paused) {
      playPauseBtn.className = "ctrl-btn ctrl-pause is-paused";
      playPauseBtn.innerHTML = `${ICON_PLAY_SVG}<span class="ctrl-label">RESUME</span>`;
    } else {
      playPauseBtn.className = "ctrl-btn ctrl-play";
      playPauseBtn.innerHTML = `${ICON_PLAY_SVG}<span class="ctrl-label">PLAY</span>`;
    }
  }
  document.getElementById("runProgressBar").style.width = `${st.progress_pct || 0}%`;
  document.getElementById("runProgressText").textContent = st.current_test
    ? `${st.current_test} (${st.progress_pct}%)`
    : "Sẵn sàng";

  const manualModal = document.getElementById("manualConfirmModal");
  if (manualModal) {
    if (currentRunStatus === "WAITING_MANUAL" && st.manual_prompt) {
      document.getElementById("manualConfirmTitle").textContent = st.manual_prompt.title || "Thao tác thủ công (Visual GUI)";
      document.getElementById("manualConfirmMsg").textContent = st.manual_prompt.message || "Hãy tự làm bên máy tính rồi bấm Xác nhận.";
      manualModal.classList.remove("hidden");
      manualModal.style.display = "flex";
    } else {
      manualModal.classList.add("hidden");
      manualModal.style.display = "none";
    }
  }
}

function appendLog(entry) {
  for (const id of ["consoleLog", "consoleLogDash", "consoleLogTools", "consoleLogDisplay"]) {
    const box = document.getElementById(id);
    if (!box) continue;
    const line = document.createElement("div");
    line.className = "log-line";
    line.innerHTML = `<span class="log-time">[${entry.time}]</span><span class="log-${entry.level}">[${entry.level}]</span><span>${entry.message}</span>`;
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
  }
}

function formatDuration(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return "—";
  const s = Number(sec);
  if (s < 60) return `${s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  const rem = Math.round(s % 60);
  return `${m}m ${rem}s`;
}

async function refreshRuns() {
  const data = await apiGet("/api/runs");
  const container = document.getElementById("runsContainer");
  if (!data.runs.length) {
    container.innerHTML = "<div style='color:#94a0b8'>Chưa có phiên chạy nào. Hãy chọn bài test ở Tab 2 và bấm PLAY ở thanh đáy.</div>";
    return;
  }
  container.innerHTML = data.runs
    .map((r) => {
      const table = r.summary_scores && r.summary_scores.length
        ? `<table class="run-table">
            <thead><tr><th>Bài test</th><th>Điểm</th><th>Avg Power</th><th>Avg Temp</th><th>Thời gian</th><th>Trạng thái</th><th style="width:36px;"></th></tr></thead>
            <tbody>
              ${r.summary_scores
                .map((s) => {
                  const tempVal = s.avg_temp_c != null ? Number(s.avg_temp_c) : null;
                  const tempCls = tempVal == null ? "" : (tempVal >= 85 ? "temp-hot" : (tempVal >= 75 ? "temp-warm" : ""));
                  const tempStr = tempVal == null ? "—" : `${tempVal.toFixed(1)} °C`;
                  const durStr = formatDuration(s.duration_sec);
                  return `
                    <tr class="clickable-row" data-machine="${r.machine_slug}" data-run="${r.run_name}" data-testid="${s.test_id}" data-testname="${s.name}" title="Bấm để mở Log Visualizer chi tiết">
                      <td><strong>${s.name}</strong></td>
                      <td><strong>${s.score} ${s.unit}</strong></td>
                      <td>${s.avg_power_w} W</td>
                      <td class="${tempCls}">${tempStr}</td>
                      <td>${durStr}</td>
                      <td><span class="badge badge-pass">${s.status}</span></td>
                      <td style="text-align:center;color:#93c5fd;">📈</td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>`
        : "<div class='pf-detail'>Chưa có bảng điểm tổng hợp (đang chạy hoặc bị hủy giữa chừng).</div>";
      return `
        <div class="run-card">
          <div class="section-row" style="margin-bottom:6px;">
            <code>${r.relative_path}</code>
            <a class="btn-secondary" style="text-decoration:none;font-size:12px;padding:4px 10px;" href="/api/runs/${encodeURIComponent(r.machine_slug)}/${encodeURIComponent(r.run_name)}/download">Tải ZIP</a>
          </div>
          <div class="pf-detail">Thời điểm: ${r.timestamp_local || "--"} · Tag: ${r.run_tag || "--"}</div>
          ${table}
        </div>`;
    })
    .join("");

  container.querySelectorAll(".clickable-row").forEach((row) => {
    row.addEventListener("click", () => {
      if (logVizCtrl) {
        logVizCtrl.open(row.dataset.machine, row.dataset.run, row.dataset.testid, row.dataset.testname);
      }
    });
  });
}

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/live`);
  const dot = document.getElementById("wsDot");
  const label = document.getElementById("wsStatusText");

  ws.onopen = () => {
    dot.className = "dot online";
    label.textContent = "WS: Connected (500ms)";
  };

  ws.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    if (msg.type === "telemetry") {
      updateTelemetryKPI(msg.data);
    } else if (msg.type === "log") {
      appendLog(msg.data);
    } else if (msg.type === "run_state") {
      updateRunState(msg.data);
    } else if (msg.type === "init") {
      updateRunState(msg.data.run_state);
      for (const id of ["consoleLog", "consoleLogDash", "consoleLogTools", "consoleLogDisplay"]) {
        const el = document.getElementById(id);
        if (el) el.innerHTML = "";
      }
      (msg.data.logs || []).forEach(appendLog);
    }
  };

  ws.onclose = () => {
    dot.className = "dot offline";
    label.textContent = "WS: Reconnecting...";
    setTimeout(connectWebSocket, 1500);
  };
}

function renderSpyderStatus(data) {
  const pill = document.getElementById("spyderStatusPill");
  const devTxt = document.getElementById("spyderDeviceText");
  const devId = document.getElementById("spyderDeviceId");
  const swTxt = document.getElementById("spyderSwText");
  const swPath = document.getElementById("spyderSwPath");
  if (!pill || !devTxt) return;

  if (data.connected && data.devices && data.devices.length) {
    const d = data.devices[0];
    pill.textContent = `Đã kết nối: ${d.model}`;
    pill.className = "pill pill-running";
    devTxt.textContent = `${d.model} (${d.friendly_name})`;
    devTxt.style.color = "#86efac";
    devId.textContent = `${d.instance_id} · Status: ${d.status}`;
  } else {
    pill.textContent = "Chưa phát hiện Spyder";
    pill.className = "pill pill-neutral";
    devTxt.textContent = "Chưa có thiết bị Datacolor Spyder nào cắm qua USB";
    devTxt.style.color = "#fcd34d";
    devId.textContent = "Hãy cắm thiết bị Spyder vào cổng USB rồi bấm Quét thiết bị.";
  }

  if (data.software_installed) {
    swTxt.textContent = "Đã cài đặt sẵn sàng";
    swTxt.style.color = "#86efac";
    swPath.textContent = data.software_path || "";
  } else {
    swTxt.textContent = "Chưa cài đặt phần mềm Spyder";
    swTxt.style.color = "#fcd34d";
    swPath.textContent = `Sẽ tải từ: ${data.download_url || "https://goto.datacolor.com/downloads/win/sxu200"}`;
  }
}

async function scanSpyder() {
  const pill = document.getElementById("spyderStatusPill");
  if (pill) pill.textContent = "Đang quét USB...";
  try {
    const data = await apiGet("/api/display/spyder");
    renderSpyderStatus(data);
    return data;
  } catch (err) {
    if (pill) pill.textContent = "Lỗi quét thiết bị";
    return null;
  }
}

function renderUpdateStatus(info) {
  latestUpdateInfo = info;
  const pill = document.getElementById("updateStatusPill");
  const cardPill = document.getElementById("updateCardPill");
  const txtEl = document.getElementById("updateSummaryText");
  const notesEl = document.getElementById("updateNotesBox");
  const btnApply = document.getElementById("btnApplyUpdate");
  if (!info) return;

  const cur = info.current_version || "?";
  const lat = info.latest_version || cur;
  if (!info.ok) {
    if (pill) { pill.textContent = `v${cur}`; pill.className = "pill pill-neutral"; }
    if (cardPill) { cardPill.textContent = `v${cur}`; cardPill.className = "pill pill-neutral"; }
    if (txtEl) {
      txtEl.textContent = `Phiên bản hiện tại: v${cur} · ${info.error || "Không kiểm tra được bản mới."}`;
      txtEl.style.color = "#94a3b8";
    }
    if (notesEl) notesEl.style.display = "none";
    if (btnApply) btnApply.style.display = "none";
    return;
  }

  if (info.update_available) {
    const sizeMb = info.asset_size ? ` (${(info.asset_size / (1024 * 1024)).toFixed(1)} MB)` : "";
    if (pill) {
      pill.textContent = `Có bản mới v${lat} — Bấm Update`;
      pill.className = "pill pill-warn";
      pill.style.cursor = "pointer";
    }
    if (cardPill) { cardPill.textContent = `v${cur} → v${lat}`; cardPill.className = "pill pill-warn"; }
    if (txtEl) {
      txtEl.innerHTML = `Hiện tại: <code>v${cur}</code> → Có phiên bản mới: <code>v${lat}</code>${sizeMb}`;
      txtEl.style.color = "#fcd34d";
    }
    if (notesEl && info.release_notes) {
      notesEl.textContent = info.release_notes;
      notesEl.style.display = "block";
    }
    if (btnApply) {
      btnApply.style.display = "inline-flex";
      btnApply.textContent = `Tự tải & Update v${lat}`;
    }
  } else {
    if (pill) {
      pill.textContent = `v${cur} (Mới nhất)`;
      pill.className = "pill pill-success";
      pill.style.cursor = "default";
    }
    if (cardPill) { cardPill.textContent = `v${cur} (Mới nhất)`; cardPill.className = "pill pill-success"; }
    if (txtEl) {
      txtEl.innerHTML = `Phiên bản hiện tại: <code>v${cur}</code> (Đã là bản mới nhất trên GitHub).`;
      txtEl.style.color = "#86efac";
    }
    if (notesEl) notesEl.style.display = "none";
    if (btnApply) btnApply.style.display = "none";
  }
}

async function checkForAppUpdates(silent = false) {
  const txtEl = document.getElementById("updateSummaryText");
  if (!silent && txtEl) {
    txtEl.textContent = "Đang kiểm tra phiên bản mới trên GitHub...";
    txtEl.style.color = "#94a3b8";
  }
  try {
    const info = await apiGet("/api/system/update-check");
    renderUpdateStatus(info);
    return info;
  } catch (err) {
    if (!silent && txtEl) txtEl.textContent = `Lỗi kiểm tra update: ${err.message}`;
    return null;
  }
}

async function waitAndReloadAfterUpdate(prevVersion) {
  const txtEl = document.getElementById("updateSummaryText");
  for (let i = 0; i < 45; i++) {
    await new Promise((r) => setTimeout(r, 1400));
    try {
      const h = await apiGet("/api/health");
      if (h && h.status === "ok" && (i >= 2 || h.version !== prevVersion)) {
        if (txtEl) txtEl.textContent = `Đã cập nhật sang v${h.version}! Đang tải lại giao diện...`;
        location.reload();
        return;
      }
    } catch (_e) {
      // Server đang swap EXE và khởi động lại
    }
  }
  if (txtEl) txtEl.textContent = "Bản mới đang khởi động lại — hãy F5 trình duyệt nếu cần.";
}

async function bootstrap() {
  chartCtrl = new window.LiveChartController(
    document.getElementById("chartTempPower"),
    document.getElementById("chartClocks")
  );
  if (typeof window.LogVisualizerController === "function") {
    logVizCtrl = new window.LogVisualizerController();
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.querySelectorAll(".subtab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchSubtab(btn.dataset.subtab));
  });

  document.getElementById("btnSaveAlias").addEventListener("click", async () => {
    const res = await apiPost("/api/system/alias", {
      machine_alias: document.getElementById("inputMachineAlias").value,
      run_tag: document.getElementById("inputRunTag").value,
    });
    document.getElementById("runPathPreview").textContent = res.run_path_preview;
  });

  document.querySelectorAll("#mockToolbar .btn-chip").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await apiPost("/api/mock/profile", { profile: btn.dataset.profile });
    });
  });

  document.getElementById("btnClearSelection").addEventListener("click", () => {
    document.querySelectorAll(".test-checkbox").forEach((cb) => {
      cb.checked = false;
    });
    document.querySelectorAll(".preset-card").forEach((c) => c.classList.remove("active"));
    updateSelectedCount();
  });

  async function startAllSelected() {
    const selected = Array.from(document.querySelectorAll(".test-checkbox:checked")).map((c) => c.value);
    if (!selected.length) {
      alert("Vui lòng chọn ít nhất 1 bài test ở Tab 3 (Performance) hoặc Tab 4 (Đo màu) trước khi bấm PLAY.");
      switchView("perf");
      return;
    }
    const loops = parseInt(document.getElementById("inputLoops").value, 10) || 3;
    const maxMinutes = parseFloat(document.getElementById("inputMaxMinutes").value) || 10.0;
    const cooldown = parseFloat(document.getElementById("inputCooldown").value) || 52.0;
    const visualGui = document.getElementById("chkVisualGuiMode").checked;
    const runTag = document.getElementById("inputRunTag").value || "AC_BestPerf";
    await apiPost("/api/run/start", {
      preset: activePreset,
      selected_tests: selected,
      loops,
      max_minutes_per_test: maxMinutes,
      cooldown_temp_c: cooldown,
      visual_gui_mode: visualGui,
      gaming_settings: getGamingSettings(),
      run_tag: runTag,
    });
    switchView("monitor");
  }

  document.getElementById("btnPauseRun").addEventListener("click", async () => {
    if (currentRunStatus === "RUNNING" || currentRunStatus === "PAUSED") {
      await apiPost("/api/run/pause");
    } else {
      await startAllSelected();
    }
  });
  document.getElementById("btnEmergencyStop").addEventListener("click", () => apiPost("/api/run/emergency-stop"));
  document.getElementById("btnRestartServer").addEventListener("click", async () => {
    if (!confirm("Khởi động lại BenchLab Pro trên máy chạy?")) return;
    await apiPost("/api/system/restart");
    appendLog({ time: "--:--:--", level: "WARN", message: "Đang khởi động lại server... Tự kết nối lại sau 2 giây." });
    setTimeout(() => location.reload(), 2200);
  });
  document.getElementById("btnShutdownServer").addEventListener("click", async () => {
    if (!confirm("Tắt hẳn BenchLab Pro Server trên máy chạy?")) return;
    await apiPost("/api/system/shutdown");
    appendLog({ time: "--:--:--", level: "ERROR", message: "Server đã tắt." });
  });
  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.shiftKey && e.key === "F12") {
      e.preventDefault();
      apiPost("/api/run/emergency-stop");
    }
  });

  document.getElementById("btnRefreshRuns").addEventListener("click", refreshRuns);

  document.getElementById("btnRefreshSoftware").addEventListener("click", async () => {
    const btn = document.getElementById("btnRefreshSoftware");
    btn.disabled = true;
    btn.textContent = "Đang quét...";
    try {
      const sysData = await apiGet("/api/system?refresh=1");
      renderSoftwareTable(sysData.software_checks || []);
    } finally {
      btn.disabled = false;
      btn.textContent = "Quét lại";
    }
  });

  document.getElementById("btnInstallAllMissing").addEventListener("click", async () => {
    const btn = document.getElementById("btnInstallAllMissing");
    btn.disabled = true;
    btn.textContent = "Đang cài tất cả...";
    try {
      const res = await apiPost("/api/software/install", { tool_id: "all_missing" });
      renderSoftwareTable(res.software_checks || []);
    } finally {
      btn.disabled = false;
      btn.textContent = "Cài tất cả phần mềm tự động";
    }
  });

  const btnClearToolsLog = document.getElementById("btnClearToolsLog");
  if (btnClearToolsLog) {
    btnClearToolsLog.addEventListener("click", () => {
      const box = document.getElementById("consoleLogTools");
      if (box) box.innerHTML = "";
    });
  }

  const btnScanSpyder = document.getElementById("btnScanSpyder");
  if (btnScanSpyder) {
    btnScanSpyder.addEventListener("click", scanSpyder);
  }
  const btnSetupSpyder = document.getElementById("btnSetupSpyder");
  if (btnSetupSpyder) {
    btnSetupSpyder.addEventListener("click", async () => {
      btnSetupSpyder.disabled = true;
      btnSetupSpyder.textContent = "Đang tải & cài...";
      try {
        const res = await apiPost("/api/display/spyder/install", {});
        if (res.state) renderSpyderStatus(res.state);
        if (res.ok && !res.opened_external) {
          btnSetupSpyder.textContent = "Đang mở Spyder...";
          await apiPost("/api/display/spyder/launch", {});
        }
      } finally {
        btnSetupSpyder.disabled = false;
        btnSetupSpyder.textContent = "Tải & Cài + Tự mở";
      }
    });
  }
  const btnLaunchSpyder = document.getElementById("btnLaunchSpyder");
  if (btnLaunchSpyder) {
    btnLaunchSpyder.addEventListener("click", async () => {
      btnLaunchSpyder.disabled = true;
      try {
        await apiPost("/api/display/spyder/launch", {});
      } finally {
        btnLaunchSpyder.disabled = false;
      }
    });
  }

  document.querySelectorAll(".sw-col-header").forEach((hdr) => {
    hdr.addEventListener("click", () => {
      if (window.innerWidth >= 1024) return;
      const box = hdr.closest(".sw-col-box");
      if (!box) return;
      const collapsed = box.classList.toggle("is-collapsed");
      hdr.setAttribute("aria-expanded", collapsed ? "false" : "true");
    });
  });

  const refreshSys = async (force = false) => renderSystem(await apiGet(force ? "/api/system?refresh=1" : "/api/system"));
  document.getElementById("btnRecheckLab").addEventListener("click", async () => {
    const btn = document.getElementById("btnRecheckLab");
    btn.disabled = true;
    btn.textContent = "Đang kiểm tra...";
    try {
      await refreshSys(true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Kiểm tra Môi trường Lab";
    }
  });
  document.getElementById("btnOpenSecurity").addEventListener("click", async () => {
    const res = await apiPost("/api/system/open-security");
    if (!res.ok) alert(res.message || "Không mở được Windows Security");
  });
  document.getElementById("btnOpenUac").addEventListener("click", async () => {
    const res = await apiPost("/api/system/open-uac");
    if (!res.ok) alert(res.message || "Không mở được UAC Settings");
  });
  const btnDisableSleep = document.getElementById("btnDisableSleepScreen");
  if (btnDisableSleep) {
    btnDisableSleep.addEventListener("click", async () => {
      btnDisableSleep.disabled = true;
      btnDisableSleep.textContent = "Đang áp dụng...";
      try {
        const res = await apiPost("/api/system/disable-sleep-screen");
        await refreshSys(true);
        if (!res.ok) alert(res.message || "Không tắt được Sleep & Screen Off");
      } finally {
        btnDisableSleep.disabled = false;
      }
    });
  }

  const btnCheckUpdate = document.getElementById("btnCheckUpdate");
  if (btnCheckUpdate) {
    btnCheckUpdate.addEventListener("click", async () => {
      btnCheckUpdate.disabled = true;
      btnCheckUpdate.textContent = "Đang kiểm tra...";
      try {
        await checkForAppUpdates(false);
      } finally {
        btnCheckUpdate.disabled = false;
        btnCheckUpdate.textContent = "Kiểm tra Update";
      }
    });
  }

  const btnApplyUpdate = document.getElementById("btnApplyUpdate");
  if (btnApplyUpdate) {
    btnApplyUpdate.addEventListener("click", async () => {
      const info = latestUpdateInfo || {};
      const targetVer = info.latest_version || "mới";
      if (!confirm(`Tự tải và cập nhật BenchLab Pro lên v${targetVer} ngay bây giờ? App sẽ tự khởi động lại.`)) return;
      btnApplyUpdate.disabled = true;
      btnApplyUpdate.textContent = "Đang tải & Update...";
      const txtEl = document.getElementById("updateSummaryText");
      if (txtEl) {
        txtEl.textContent = `Đang tải bản cập nhật v${targetVer}... vui lòng không tắt cửa sổ.`;
        txtEl.style.color = "#fcd34d";
      }
      try {
        const res = await apiPost("/api/system/update-apply", {
          download_url: info.download_url || null,
          asset_name: info.asset_name || null,
          latest_version: info.latest_version || null,
        });
        if (!res.ok) {
          alert(res.message || "Không thể tự động update");
          btnApplyUpdate.disabled = false;
          btnApplyUpdate.textContent = `Tự tải & Update v${targetVer}`;
          return;
        }
        if (res.updating) {
          if (txtEl) txtEl.textContent = res.message || "Đang thay thế EXE & khởi động lại...";
          waitAndReloadAfterUpdate(info.current_version || "");
        } else {
          if (txtEl) txtEl.textContent = res.message || "Hoàn tất.";
          btnApplyUpdate.disabled = false;
        }
      } catch (err) {
        alert(`Lỗi update: ${err.message}`);
        btnApplyUpdate.disabled = false;
        btnApplyUpdate.textContent = `Tự tải & Update v${targetVer}`;
      }
    });
  }

  const updatePill = document.getElementById("updateStatusPill");
  if (updatePill) {
    updatePill.addEventListener("click", () => {
      if (latestUpdateInfo && latestUpdateInfo.update_available) {
        switchView("dashboard");
      }
    });
  }

  const [sysData, suiteData, histData] = await Promise.all([
    apiGet("/api/system"),
    apiGet("/api/suites"),
    apiGet("/api/telemetry/history"),
  ]);
  renderSystem(sysData);
  renderSuites(suiteData);
  chartCtrl.loadHistory(histData.samples || []);
  updateRunState(histData.run_state);
  scanSpyder();
  checkForAppUpdates(true);
  initOfflineInstallerUI();
  loadOfflineConfig();

  const btnManualConfirmDone = document.getElementById("btnManualConfirmDone");
  if (btnManualConfirmDone) {
    btnManualConfirmDone.addEventListener("click", async () => {
      const inp = document.getElementById("manualScoreInput");
      const raw = inp ? inp.value.trim() : "";
      const score = raw ? Number(raw) : null;
      await api("/api/run/manual-confirm", { method: "POST", body: JSON.stringify({ score }) });
      if (inp) inp.value = "";
    });
  }
  connectWebSocket();
}

function renderOfflineClients(clients) {
  if (!clients) return;
  const map = [
    ["offClientSteam", "Steam", clients.steam],
    ["offClientRiot", "Riot Client", clients.riot],
    ["offClientDelta", "Delta Force / Garena", clients.delta_garena],
  ];
  for (const [id, label, info] of map) {
    const el = document.getElementById(id);
    if (!el) continue;
    if (info && info.installed) {
      el.textContent = `${label}: Đã cài`;
      el.className = "pill pill-success";
      el.title = info.path || "";
    } else {
      el.textContent = `${label}: Chưa cài`;
      el.className = "pill pill-warn";
      el.title = "";
    }
  }
}

const offlineScanCache = { steam: [], riot: [], delta: [], copy: [], apps: [] };
let browserTargetInputId = null;
let browserCurrentPath = "";
let browserParentPath = null;

function applyOfflineConfigToInputs() {
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el && !el.value && val) el.value = val;
  };
  setVal("offSrc_steam", offlineConfig.steam_source || "D:/test/Steam");
  setVal("offDst_steam", offlineConfig.steam_dest || "C:/Program Files (x86)/Steam");
  setVal("offSrc_riot", offlineConfig.riot_source || "D:/test/Riot Games");
  setVal("offDst_riot", offlineConfig.riot_dest || "C:/Riot Games");
  setVal("offSrc_delta", offlineConfig.delta_source || "D:/test/Delta Force");
  setVal("offDst_delta", offlineConfig.delta_dest || "C:/Delta Force");
  setVal("offSrc_copy", offlineConfig.copy_source || "");
  setVal("offDst_copy", offlineConfig.copy_dest || "");
  setVal("offSrc_apps", offlineConfig.app_source || "");
}

function renderOfflineModuleTable(mod, items) {
  offlineScanCache[mod] = items || [];
  const wrap = document.getElementById(`offTableWrap_${mod}`);
  if (!wrap) return;
  const list = offlineScanCache[mod];
  if (!list.length) {
    wrap.innerHTML = '<div style="padding:8px 10px;font-size:12px;color:#94a3b8;background:rgba(15,23,42,0.45);border-radius:6px;">Chưa có dữ liệu quét. Bấm "Lưu &amp; Quét" để liệt kê.</div>';
    return;
  }
  const rows = list
    .map(
      (it) => `
      <tr style="border-top:1px solid var(--border);">
        <td style="padding:6px 8px;width:32px;"><input type="checkbox" class="off-chk-${mod}" value="${it.id}" checked /></td>
        <td style="padding:6px 8px;"><strong>${it.name}</strong></td>
        <td style="padding:6px 8px;width:90px;"><span class="pill pill-info">${it.type}</span></td>
        <td style="padding:6px 8px;width:100px;white-space:nowrap;">${it.size_label || "--"}</td>
        <td style="padding:6px 8px;font-family:monospace;font-size:11px;color:#cbd5e1;">${it.detail || ""}</td>
      </tr>`
    )
    .join("");
  wrap.innerHTML = `
    <div style="overflow-x:auto;border:1px solid var(--border);border-radius:8px;">
      <table style="width:100%;border-collapse:collapse;font-size:12px;">
        <thead>
          <tr style="background:rgba(148,163,184,0.08);text-align:left;">
            <th style="padding:6px 8px;width:32px;"><input type="checkbox" class="off-chk-all" data-mod="${mod}" checked /></th>
            <th style="padding:6px 8px;">Tên</th>
            <th style="padding:6px 8px;width:90px;">Loại</th>
            <th style="padding:6px 8px;width:100px;">Dung lượng</th>
            <th style="padding:6px 8px;">Chi tiết / Lệnh</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
  const chkAll = wrap.querySelector(".off-chk-all");
  if (chkAll) {
    chkAll.addEventListener("change", () => {
      wrap.querySelectorAll(`.off-chk-${mod}`).forEach((cb) => { cb.checked = chkAll.checked; });
    });
  }
}

function renderOfflineStatus(st) {
  if (!st) return;
  const pill = document.getElementById("offStatusPill");
  const txt = document.getElementById("offProgressText");
  const stats = document.getElementById("offProgressStats");
  const fill = document.getElementById("offProgressFill");
  const logBox = document.getElementById("consoleLogOffline");
  if (pill) {
    const s = (st.status || "idle").toUpperCase();
    pill.textContent = s;
    pill.className = s === "RUNNING" ? "pill pill-running" : s === "COMPLETED" ? "pill pill-success" : s === "ERROR" ? "pill pill-danger" : s === "CANCELLED" ? "pill pill-warn" : "pill pill-neutral";
  }
  if (txt) txt.textContent = st.message || "Sẵn sàng.";
  if (stats) stats.textContent = `${st.percent || 0}% · ${st.speed_text || "0.0 MB/s"} · ETA ${st.eta_text || "--:--"}`;
  if (fill) fill.style.width = `${Math.min(100, Math.max(0, st.percent || 0))}%`;
  if (logBox && Array.isArray(st.logs)) {
    logBox.innerHTML = st.logs
      .map((l) => `<div class="log-line log-${(l.level || "INFO").toLowerCase()}"><span class="log-time">[${l.time}]</span> <span class="log-lvl">[${l.level}]</span> ${l.message}</div>`)
      .join("");
    logBox.scrollTop = logBox.scrollHeight;
  }
  if (st.status === "running" && !offlinePollTimer) {
    offlinePollTimer = setInterval(async () => {
      try {
        const cur = await apiGet("/api/offline/status");
        renderOfflineStatus(cur);
        if (cur.status !== "running") {
          clearInterval(offlinePollTimer);
          offlinePollTimer = null;
          loadOfflineConfig();
        }
      } catch (_e) {
        clearInterval(offlinePollTimer);
        offlinePollTimer = null;
      }
    }, 600);
  }
}

async function loadOfflineConfig() {
  try {
    const res = await apiGet("/api/offline/config");
    offlineConfig = res.config || {};
    applyOfflineConfigToInputs();
    renderOfflineClients(res.clients);
    renderOfflineStatus(res.status);
    if (res.scans) {
      for (const mod of ["steam", "riot", "delta", "copy", "apps"]) {
        if (Array.isArray(res.scans[mod]) && (res.scans[mod].length > 0 || !offlineScanCache[mod].length)) {
          renderOfflineModuleTable(mod, res.scans[mod]);
        }
      }
    }
  } catch (_e) {}
}

async function scanOfflineModule(mod) {
  const src = (document.getElementById(`offSrc_${mod}`)?.value || "").trim();
  const dst = (document.getElementById(`offDst_${mod}`)?.value || "").trim();
  const btn = document.querySelector(`.btn-off-scan[data-mod="${mod}"]`);
  if (btn) { btn.disabled = true; btn.textContent = "Đang quét..."; }
  try {
    const res = await apiPost("/api/offline/scan", { module: mod, source_dir: src, dest_dir: dst });
    if (!res.ok) alert(res.message || "Lỗi quét thư mục");
    renderOfflineModuleTable(mod, res.items || []);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Lưu & Quét"; }
  }
}

async function deployOfflineModule(mod) {
  const selected = Array.from(document.querySelectorAll(`.off-chk-${mod}:checked`)).map((c) => c.value);
  if (!selected.length) {
    alert("Hãy bấm Lưu & Quét rồi tích chọn ít nhất 1 mục.");
    return;
  }
  const src = (document.getElementById(`offSrc_${mod}`)?.value || "").trim();
  const dst = (document.getElementById(`offDst_${mod}`)?.value || "").trim();
  const res = await apiPost("/api/offline/start", { module: mod, source_dir: src, dest_dir: dst, selected });
  if (!res.ok) alert(res.message || "Không thể bắt đầu deploy.");
  else renderOfflineStatus(await apiGet("/api/offline/status"));
}

async function openRemoteBrowser(targetInputId) {
  browserTargetInputId = targetInputId;
  const modal = document.getElementById("offlineBrowserModal");
  if (!modal) return;
  modal.style.display = "flex";
  const initialPath = (document.getElementById(targetInputId)?.value || "").trim();
  await browseRemotePath(initialPath);
}

function closeRemoteBrowser() {
  const modal = document.getElementById("offlineBrowserModal");
  if (modal) modal.style.display = "none";
  browserTargetInputId = null;
}

async function browseRemotePath(pathStr) {
  const listEl = document.getElementById("browserList");
  const pathInp = document.getElementById("browserPathInput");
  if (listEl) listEl.innerHTML = '<div style="padding:14px;color:#94a3b8;">Đang đọc thư mục trên máy chạy...</div>';
  try {
    const res = await apiGet(`/api/offline/browse?path=${encodeURIComponent(pathStr || "")}`);
    browserCurrentPath = res.path || "";
    browserParentPath = res.parent;
    if (pathInp) pathInp.value = browserCurrentPath || "(Danh sách ổ đĩa)";
    if (res.error) {
      if (listEl) listEl.innerHTML = `<div style="padding:14px;color:#fca5a5;">${res.error}</div>`;
      return;
    }
    const entries = res.entries || [];
    if (!entries.length) {
      if (listEl) listEl.innerHTML = '<div style="padding:14px;color:#94a3b8;">Thư mục trống.</div>';
      return;
    }
    if (listEl) {
      listEl.innerHTML = entries
        .map((e) => {
          const icon = e.kind === "drive" ? "💾" : e.kind === "dir" ? "📁" : "📄";
          const clickable = e.kind !== "file" ? `data-bpath="${e.path}" style="cursor:pointer;"` : 'style="opacity:0.7;"';
          return `<div class="browser-row" ${clickable} style="display:flex;justify-content:space-between;align-items:center;padding:8px 12px;border-bottom:1px solid rgba(148,163,184,0.12);font-size:13px;"><span>${icon} ${e.name}</span><span style="color:#94a3b8;font-size:11px;">${e.detail || ""}</span></div>`;
        })
        .join("");
      listEl.querySelectorAll(".browser-row[data-bpath]").forEach((row) => {
        row.addEventListener("click", () => browseRemotePath(row.dataset.bpath));
      });
    }
  } catch (err) {
    if (listEl) listEl.innerHTML = `<div style="padding:14px;color:#fca5a5;">Lỗi: ${err.message}</div>`;
  }
}

function initOfflineInstallerUI() {
  document.querySelectorAll("#offlineMainTabs .subtab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#offlineMainTabs .subtab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      const isGames = btn.dataset.offtab === "games";
      const pg = document.getElementById("offPaneGames");
      const pc = document.getElementById("offPaneCopy");
      if (pg) pg.style.display = isGames ? "" : "none";
      if (pc) pc.style.display = isGames ? "none" : "";
    });
  });
  const btnRef = document.getElementById("btnOfflineRefreshClients");
  if (btnRef) btnRef.addEventListener("click", loadOfflineConfig);
  document.querySelectorAll(".btn-off-scan").forEach((btn) => {
    btn.addEventListener("click", () => scanOfflineModule(btn.dataset.mod));
  });
  document.querySelectorAll(".btn-off-deploy").forEach((btn) => {
    btn.addEventListener("click", () => deployOfflineModule(btn.dataset.mod));
  });
  document.querySelectorAll(".btn-browse").forEach((btn) => {
    btn.addEventListener("click", () => openRemoteBrowser(btn.dataset.target));
  });
  const btnCancel = document.getElementById("btnOfflineCancel");
  if (btnCancel) {
    btnCancel.addEventListener("click", async () => {
      const res = await apiPost("/api/offline/cancel");
      renderOfflineStatus(res.status);
    });
  }
  const btnBClose = document.getElementById("btnBrowserClose");
  const btnBCancel = document.getElementById("btnBrowserCancel");
  const btnBDrives = document.getElementById("btnBrowserDrives");
  const btnBUp = document.getElementById("btnBrowserUp");
  const btnBSelect = document.getElementById("btnBrowserSelect");
  if (btnBClose) btnBClose.addEventListener("click", closeRemoteBrowser);
  if (btnBCancel) btnBCancel.addEventListener("click", closeRemoteBrowser);
  if (btnBDrives) btnBDrives.addEventListener("click", () => browseRemotePath(""));
  if (btnBUp) btnBUp.addEventListener("click", () => { if (browserParentPath !== null) browseRemotePath(browserParentPath); });
  if (btnBSelect) {
    btnBSelect.addEventListener("click", () => {
      if (browserTargetInputId && browserCurrentPath) {
        const el = document.getElementById(browserTargetInputId);
        if (el) el.value = browserCurrentPath;
      }
      closeRemoteBrowser();
    });
  }
}

window.addEventListener("DOMContentLoaded", bootstrap);
