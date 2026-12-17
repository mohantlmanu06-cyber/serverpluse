/* SERVERPULSE Frontend Telemetry & UI Controller */

(() => {
  "use strict";

  const PAGE = document.body.dataset.page || "overview";
  const MAX_LIVE_POINTS = 25;
  const LAST_ALERT_STORAGE_KEY = "serverpulse_last_alert_id";
  const THEME_STORAGE_KEY = "serverpulse_theme";

  let pollTimerId = null;
  let refreshIntervalSec = 2;
  let lastSeenAlertId = Number(localStorage.getItem(LAST_ALERT_STORAGE_KEY) || "0");

  const charts = {
    overviewCpuRam: null,
    overviewNet: null,
    analyticsCpu: null,
    analyticsRam: null,
    analyticsDisk: null,
    analyticsNet: null,
  };

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function statusClassFor(status) {
    const norm = String(status || "Normal").toLowerCase();
    if (norm === "critical" || norm === "stopped") return "status-critical";
    if (norm === "warning") return "status-warning";
    if (norm === "running") return "status-running";
    return "status-normal";
  }

  function progressClassFor(status) {
    const norm = String(status || "Normal").toLowerCase();
    if (norm === "critical") return "critical";
    if (norm === "warning") return "warning";
    return "";
  }

  function setStatusBadge(el, label, statusKey) {
    if (!el) return;
    el.className = `status-badge ${statusClassFor(statusKey || label)}`;
    el.innerHTML = `<span class="dot"></span> ${escapeHtml(label)}`;
  }

  function setProgress(el, percent, status) {
    if (!el) return;
    const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
    el.style.width = `${clamped}%`;
    el.className = `progress-fill ${progressClassFor(status)}`.trim();
  }

  function updateSidebarBadge(count) {
    const badge = document.getElementById("sidebar-alert-badge");
    if (!badge) return;
    const n = Number(count) || 0;
    badge.textContent = String(n);
    badge.classList.toggle("hidden", n <= 0);
  }

  function setConnectionState(online, timestampText) {
    const topStatus = document.getElementById("topbar-server-status");
    const topUpdated = document.getElementById("topbar-last-updated");
    const pulseDot = document.getElementById("sidebar-pulse-dot");
    const connText = document.getElementById("sidebar-connection-text");
    const cardStatus = document.getElementById("card-server-status");

    if (online) {
      setStatusBadge(topStatus, "Running", "running");
      if (cardStatus) setStatusBadge(cardStatus, "Running", "running");
      if (pulseDot) pulseDot.classList.remove("offline");
      if (connText) connText.textContent = "Live Telemetry Active";
      if (topUpdated && timestampText) {
        topUpdated.textContent = timestampText.split(" ")[1] || timestampText;
      }
    } else {
      setStatusBadge(topStatus, "Stopped", "stopped");
      if (cardStatus) setStatusBadge(cardStatus, "Stopped", "stopped");
      if (pulseDot) pulseDot.classList.add("offline");
      if (connText) connText.textContent = "Connection Lost";
    }
  }

  function showBanner(elId, message, type = "info") {
    const el = document.getElementById(elId);
    if (!el) return;
    el.textContent = message;
    el.className = `banner ${type}`;
  }

  function hideBanner(elId) {
    const el = document.getElementById(elId);
    if (!el) return;
    el.className = "banner hidden";
  }

  function showAlertPopup(alert) {
    if (!alert) return;
    const stack = document.getElementById("alert-toast-stack");
    if (!stack) return;

    const sev = String(alert.severity || "Warning").toLowerCase();
    const toast = document.createElement("div");
    toast.className = `alert-toast ${sev === "critical" ? "critical" : "warning"}`;
    toast.innerHTML = `
      <div class="alert-toast-header">
        <span class="status-badge ${statusClassFor(alert.severity)}"><span class="dot"></span> ${escapeHtml(alert.severity)} Alert</span>
        <button type="button" class="alert-toast-close" aria-label="Dismiss">&times;</button>
      </div>
      <div class="alert-toast-title">${escapeHtml(alert.title)}</div>
      <div class="alert-toast-desc">${escapeHtml(alert.description)}</div>
      <div class="alert-toast-actions">
        <span class="mono metric-sub">${escapeHtml(alert.timestamp || "")}</span>
        <div style="display:flex; gap:6px;">
          <a href="/alerts" class="btn btn-secondary btn-sm">View Alerts</a>
          <button type="button" class="btn btn-primary btn-sm toast-ack-btn">Acknowledge</button>
        </div>
      </div>
    `;

    const dismiss = () => {
      if (toast.parentNode) toast.remove();
    };

    toast.querySelector(".alert-toast-close")?.addEventListener("click", dismiss);
    toast.querySelector(".toast-ack-btn")?.addEventListener("click", async () => {
      if (alert.id) {
        try {
          const res = await fetchJson("/api/alerts/acknowledge", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ alert_id: alert.id }),
          });
          updateSidebarBadge(res.active_count);
          if (PAGE === "alerts") loadAlertsPage();
        } catch (_) {
          // Non-fatal
        }
      }
      dismiss();
    });

    stack.appendChild(toast);
    while (stack.children.length > 3) {
      stack.firstElementChild?.remove();
    }
    setTimeout(dismiss, 12000);

    // Optional OS desktop pop-up if browser notifications were granted
    if (typeof Notification !== "undefined" && Notification.permission === "granted") {
      try {
        new Notification(`SERVERPULSE ${alert.severity}: ${alert.title}`, {
          body: alert.description,
        });
      } catch (_) {
        // Ignore browser notification restrictions
      }
    }
  }

  function maybeTriggerAlertPopup(metrics) {
    const popupEnabled = metrics?.thresholds?.popup_alerts_enabled !== false;
    const latest = metrics?.latest_alert;
    if (!latest || !latest.id) return;

    const latestId = Number(latest.id);
    if (latestId > lastSeenAlertId) {
      lastSeenAlertId = latestId;
      localStorage.setItem(LAST_ALERT_STORAGE_KEY, String(latestId));

      if (popupEnabled && (latest.severity === "Warning" || latest.severity === "Critical") && !latest.acknowledged) {
        showAlertPopup(latest);
        if (PAGE === "alerts") {
          loadAlertsPage();
          loadEmailLogs();
        }
      }
    }
  }

  async function fetchJson(url, options = {}) {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    return data;
  }

  function getChartThemeColors() {
    const isLight = document.documentElement.dataset.theme === "light";
    return isLight
      ? {
          legend: "#334155",
          xTicks: "#64748b",
          yTicks: "#475569",
          grid: "rgba(148, 163, 184, 0.28)",
        }
      : {
          legend: "#cbd5e1",
          xTicks: "#64748b",
          yTicks: "#94a3b8",
          grid: "rgba(35, 47, 70, 0.45)",
        };
  }

  function refreshChartTheme() {
    const palette = getChartThemeColors();
    Object.values(charts).forEach((chart) => {
      if (!chart) return;
      if (chart.options?.plugins?.legend?.labels) {
        chart.options.plugins.legend.labels.color = palette.legend;
      }
      if (chart.options?.scales?.x) {
        chart.options.scales.x.ticks.color = palette.xTicks;
        chart.options.scales.x.grid.color = palette.grid;
      }
      if (chart.options?.scales?.y) {
        chart.options.scales.y.ticks.color = palette.yTicks;
        chart.options.scales.y.grid.color = palette.grid;
      }
      chart.update("none");
    });
  }

  function applyTheme(theme) {
    const mode = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = mode;
    localStorage.setItem(THEME_STORAGE_KEY, mode);
    const icon = document.getElementById("theme-toggle-icon");
    const label = document.getElementById("theme-toggle-label");
    if (icon) icon.innerHTML = mode === "light" ? "&#9790;" : "&#9728;";
    if (label) label.textContent = mode === "light" ? "Dark" : "Light";
    refreshChartTheme();
  }

  function initThemeToggle() {
    const current = localStorage.getItem(THEME_STORAGE_KEY) || "light";
    applyTheme(current);
    document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      applyTheme(next);
    });
  }

  function buildLineChart(canvas, datasets, yMax = 100, yUnit = "%") {
    if (!canvas || typeof Chart === "undefined") return null;
    const palette = getChartThemeColors();
    return new Chart(canvas.getContext("2d"), {
      type: "line",
      data: { labels: [], datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: 250 },
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: {
            labels: { color: palette.legend, boxWidth: 12, font: { size: 11 } },
          },
        },
        scales: {
          x: {
            ticks: { color: palette.xTicks, maxTicksLimit: 8, font: { size: 10 } },
            grid: { color: palette.grid },
          },
          y: {
            beginAtZero: true,
            suggestedMax: yMax,
            ticks: {
              color: palette.yTicks,
              font: { size: 11 },
              callback: (v) => `${v}${yUnit}`,
            },
            grid: { color: palette.grid },
          },
        },
      },
    });
  }

  function pushLivePoint(chart, label, values) {
    if (!chart) return;
    chart.data.labels.push(label);
    values.forEach((val, idx) => {
      chart.data.datasets[idx].data.push(val);
    });
    if (chart.data.labels.length > MAX_LIVE_POINTS) {
      chart.data.labels.shift();
      chart.data.datasets.forEach((ds) => ds.data.shift());
    }
    chart.update("none");
  }

  function shortTime(ts) {
    if (!ts) return "--:--:--";
    const parts = String(ts).split(" ");
    return parts.length > 1 ? parts[1] : ts;
  }

  // ------------------------------------------------------------------
  // Overview Page
  // ------------------------------------------------------------------
  function initOverviewCharts() {
    const cpuRamCanvas = document.getElementById("overviewCpuRamChart");
    const netCanvas = document.getElementById("overviewNetChart");

    charts.overviewCpuRam = buildLineChart(
      cpuRamCanvas,
      [
        {
          label: "CPU %",
          data: [],
          borderColor: "#38bdf8",
          backgroundColor: "rgba(56, 189, 248, 0.14)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 1.5,
        },
        {
          label: "RAM %",
          data: [],
          borderColor: "#10b981",
          backgroundColor: "rgba(16, 185, 129, 0.10)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 1.5,
        },
      ],
      100,
      "%"
    );

    charts.overviewNet = buildLineChart(
      netCanvas,
      [
        {
          label: "Upload (KB/s)",
          data: [],
          borderColor: "#38bdf8",
          backgroundColor: "rgba(56, 189, 248, 0.12)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 1.5,
        },
        {
          label: "Download (KB/s)",
          data: [],
          borderColor: "#10b981",
          backgroundColor: "rgba(16, 185, 129, 0.12)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 1.5,
        },
      ],
      10,
      ""
    );
  }

  async function seedOverviewChartsFromHistory() {
    try {
      const data = await fetchJson("/api/history?limit=20");
      const rows = (data.history || []).slice().reverse();
      rows.forEach((row) => {
        const label = shortTime(row.timestamp);
        pushLivePoint(charts.overviewCpuRam, label, [row.cpu_percent, row.ram_percent]);
        pushLivePoint(charts.overviewNet, label, [row.net_upload_kbps, row.net_download_kbps]);
      });
    } catch (_) {
      // Non-fatal if history empty
    }
  }

  function renderOverviewMetrics(m) {
    // CPU
    const cpuEl = document.getElementById("cpu-percent");
    if (cpuEl) cpuEl.textContent = `${m.cpu.percent.toFixed(1)}%`;
    setProgress(document.getElementById("cpu-progress"), m.cpu.percent, m.cpu.status);
    setStatusBadge(document.getElementById("cpu-status-badge"), m.cpu.status);
    const coresEl = document.getElementById("cpu-cores-logical");
    if (coresEl) coresEl.textContent = `${m.cpu.cores_logical} logical / ${m.cpu.cores_physical} physical`;
    const threshEl = document.getElementById("cpu-thresholds-text");
    if (threshEl && m.thresholds) {
      threshEl.textContent = `${m.thresholds.cpu_warning_threshold}% / ${m.thresholds.cpu_critical_threshold}%`;
    }

    // RAM
    const ramEl = document.getElementById("ram-percent");
    if (ramEl) ramEl.textContent = `${m.memory.percent.toFixed(1)}%`;
    setProgress(document.getElementById("ram-progress"), m.memory.percent, m.memory.status);
    setStatusBadge(document.getElementById("ram-status-badge"), m.memory.status);
    const ramUsedEl = document.getElementById("ram-used-total");
    if (ramUsedEl) ramUsedEl.textContent = `${m.memory.used_gb} / ${m.memory.total_gb} GB`;
    const ramAvailEl = document.getElementById("ram-available");
    if (ramAvailEl) ramAvailEl.textContent = `${m.memory.available_gb} GB`;

    // Disk
    const diskEl = document.getElementById("disk-percent");
    if (diskEl) diskEl.textContent = `${m.disk.percent.toFixed(1)}%`;
    setProgress(document.getElementById("disk-progress"), m.disk.percent, m.disk.status);
    setStatusBadge(document.getElementById("disk-status-badge"), m.disk.status);
    const diskUsedEl = document.getElementById("disk-used-total");
    if (diskUsedEl) diskUsedEl.textContent = `${m.disk.used_gb} / ${m.disk.total_gb} GB`;
    const diskFreeEl = document.getElementById("disk-free");
    if (diskFreeEl) diskFreeEl.textContent = `${m.disk.free_gb} GB`;

    // Network
    const netBadge = document.getElementById("net-status-badge");
    setStatusBadge(
      netBadge,
      m.network.available ? "Active" : "Unavailable",
      m.network.available ? "normal" : "warning"
    );
    const upEl = document.getElementById("net-upload");
    if (upEl) upEl.textContent = `${m.network.upload_kbps.toFixed(2)} KB/s`;
    const downEl = document.getElementById("net-download");
    if (downEl) downEl.textContent = `${m.network.download_kbps.toFixed(2)} KB/s`;
    const sentEl = document.getElementById("net-sent-total");
    if (sentEl) sentEl.textContent = `${m.network.sent_mb.toFixed(2)} MB`;
    const recvEl = document.getElementById("net-recv-total");
    if (recvEl) recvEl.textContent = `${m.network.recv_mb.toFixed(2)} MB`;

    // Server Status
    const uptimeEl = document.getElementById("server-uptime");
    if (uptimeEl) uptimeEl.textContent = m.uptime;
    const cardUpdated = document.getElementById("card-last-updated");
    if (cardUpdated) cardUpdated.textContent = m.timestamp;
    const cardAlerts = document.getElementById("card-active-alerts");
    if (cardAlerts) cardAlerts.textContent = String(m.active_alerts ?? 0);

    // Live charts
    const label = shortTime(m.timestamp);
    pushLivePoint(charts.overviewCpuRam, label, [m.cpu.percent, m.memory.percent]);
    pushLivePoint(charts.overviewNet, label, [m.network.upload_kbps, m.network.download_kbps]);
  }

  async function refreshOverviewAlerts() {
    const tbody = document.getElementById("overview-alerts-body");
    if (!tbody) return;
    try {
      const data = await fetchJson("/api/alerts?limit=5");
      const alerts = data.alerts || [];
      if (!alerts.length) {
        tbody.innerHTML = '<tr><td colspan="4" class="empty-state">No alerts recorded yet.</td></tr>';
        return;
      }
      tbody.innerHTML = alerts
        .map(
          (a) => `
          <tr>
            <td><span class="status-badge ${statusClassFor(a.severity)}"><span class="dot"></span> ${escapeHtml(a.severity)}</span></td>
            <td><strong>${escapeHtml(a.title)}</strong></td>
            <td style="color: var(--text-secondary);">${escapeHtml(a.description)}</td>
            <td class="mono tabular-nums">${escapeHtml(a.timestamp)}</td>
          </tr>`
        )
        .join("");
    } catch (_) {
      // Ignore transient poll errors
    }
  }

  // ------------------------------------------------------------------
  // Server Health Page
  // ------------------------------------------------------------------
  async function loadServerHealth() {
    try {
      const info = await fetchJson("/api/server-info");
      document.getElementById("health-hostname").textContent = info.hostname;
      document.getElementById("health-os").textContent = info.os;
      document.getElementById("health-arch").textContent = info.architecture;
      document.getElementById("health-cpu-cores").textContent = `${info.cpu_cores_logical} Logical (${info.cpu_cores_physical} Physical)`;
      document.getElementById("health-python").textContent = `Python ${info.python_version}`;
      document.getElementById("health-cpu-freq").textContent = info.cpu_freq_mhz ? `${info.cpu_freq_mhz} MHz` : "N/A";
      document.getElementById("health-total-ram").textContent = `${info.total_ram_gb} GB Total (${info.available_ram_gb} GB Free)`;
      document.getElementById("health-uptime").textContent = info.uptime;
      document.getElementById("health-boot-time").textContent = info.boot_time;
      setStatusBadge(document.getElementById("health-status-badge"), info.server_status, "running");

      if (info.containerized) {
        showBanner(
          "health-env-banner",
          "Container Mode Active: Metrics reflect container-visible resources. Host-level telemetry requires host namespace/volume permissions.",
          "info"
        );
      } else {
        hideBanner("health-env-banner");
      }

      const tbody = document.getElementById("health-disks-body");
      const disks = info.disks || [];
      if (!disks.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="empty-state">No accessible disk partitions found.</td></tr>';
        return;
      }

      tbody.innerHTML = disks
        .map((d) => {
          const sev = d.percent > 90 ? "critical" : d.percent > 80 ? "warning" : "";
          return `
            <tr>
              <td class="mono">${escapeHtml(d.device)}</td>
              <td class="mono">${escapeHtml(d.mountpoint)}</td>
              <td>${escapeHtml(d.fstype)}</td>
              <td class="tabular-nums">${d.total_gb} GB</td>
              <td class="tabular-nums">${d.used_gb} GB</td>
              <td class="tabular-nums">${d.free_gb} GB</td>
              <td style="min-width: 150px;">
                <div style="display:flex; align-items:center; gap:8px;">
                  <div class="progress-track" style="margin:0; flex:1;">
                    <div class="progress-fill ${sev}" style="width:${Math.min(100, d.percent)}%"></div>
                  </div>
                  <span class="tabular-nums mono">${d.percent.toFixed(1)}%</span>
                </div>
              </td>
            </tr>`;
        })
        .join("");
    } catch (err) {
      setStatusBadge(document.getElementById("health-status-badge"), "Stopped", "stopped");
    }
  }

  // ------------------------------------------------------------------
  // Performance Analytics Page
  // ------------------------------------------------------------------
  function initAnalyticsCharts() {
    charts.analyticsCpu = buildLineChart(
      document.getElementById("analyticsCpuChart"),
      [
        {
          label: "CPU Usage %",
          data: [],
          borderColor: "#38bdf8",
          backgroundColor: "rgba(56, 189, 248, 0.16)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 2,
        },
      ],
      100,
      "%"
    );

    charts.analyticsRam = buildLineChart(
      document.getElementById("analyticsRamChart"),
      [
        {
          label: "RAM Usage %",
          data: [],
          borderColor: "#10b981",
          backgroundColor: "rgba(16, 185, 129, 0.16)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 2,
        },
      ],
      100,
      "%"
    );

    const diskCanvas = document.getElementById("analyticsDiskChart");
    if (diskCanvas && typeof Chart !== "undefined") {
      const palette = getChartThemeColors();
      charts.analyticsDisk = new Chart(diskCanvas.getContext("2d"), {
        type: "bar",
        data: {
          labels: [],
          datasets: [
            {
              label: "Disk Usage %",
              data: [],
              backgroundColor: "rgba(245, 158, 11, 0.65)",
              borderColor: "#f59e0b",
              borderWidth: 1,
              borderRadius: 4,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { labels: { color: palette.legend, font: { size: 11 } } },
          },
          scales: {
            x: {
              ticks: { color: palette.xTicks, maxTicksLimit: 8, font: { size: 10 } },
              grid: { color: palette.grid },
            },
            y: {
              beginAtZero: true,
              max: 100,
              ticks: { color: palette.yTicks, callback: (v) => `${v}%` },
              grid: { color: palette.grid },
            },
          },
        },
      });
    }

    charts.analyticsNet = buildLineChart(
      document.getElementById("analyticsNetChart"),
      [
        {
          label: "Upload (KB/s)",
          data: [],
          borderColor: "#38bdf8",
          backgroundColor: "rgba(56, 189, 248, 0.14)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 2,
        },
        {
          label: "Download (KB/s)",
          data: [],
          borderColor: "#a78bfa",
          backgroundColor: "rgba(167, 139, 250, 0.14)",
          tension: 0.3,
          fill: true,
          borderWidth: 2,
          pointRadius: 2,
        },
      ],
      10,
      ""
    );
  }

  async function loadAnalyticsHistory() {
    const limitSel = document.getElementById("analytics-limit");
    const limit = limitSel ? Number(limitSel.value) : 60;
    try {
      const data = await fetchJson(`/api/history?limit=${limit}`);
      const rows = (data.history || []).slice().reverse();
      const labels = rows.map((r) => shortTime(r.timestamp));

      if (charts.analyticsCpu) {
        charts.analyticsCpu.data.labels = [...labels];
        charts.analyticsCpu.data.datasets[0].data = rows.map((r) => r.cpu_percent);
        charts.analyticsCpu.update();
      }
      if (charts.analyticsRam) {
        charts.analyticsRam.data.labels = [...labels];
        charts.analyticsRam.data.datasets[0].data = rows.map((r) => r.ram_percent);
        charts.analyticsRam.update();
      }
      if (charts.analyticsDisk) {
        charts.analyticsDisk.data.labels = [...labels];
        charts.analyticsDisk.data.datasets[0].data = rows.map((r) => r.disk_percent);
        charts.analyticsDisk.update();
      }
      if (charts.analyticsNet) {
        charts.analyticsNet.data.labels = [...labels];
        charts.analyticsNet.data.datasets[0].data = rows.map((r) => r.net_upload_kbps);
        charts.analyticsNet.data.datasets[1].data = rows.map((r) => r.net_download_kbps);
        charts.analyticsNet.update();
      }
    } catch (_) {
      // Non-fatal
    }
  }

  function updateAnalyticsLive(m) {
    const limitSel = document.getElementById("analytics-limit");
    const maxPts = limitSel ? Number(limitSel.value) : 60;
    const label = shortTime(m.timestamp);

    const pushBounded = (chart, values) => {
      if (!chart) return;
      chart.data.labels.push(label);
      values.forEach((v, i) => chart.data.datasets[i].data.push(v));
      while (chart.data.labels.length > maxPts) {
        chart.data.labels.shift();
        chart.data.datasets.forEach((ds) => ds.data.shift());
      }
      chart.update("none");
    };

    pushBounded(charts.analyticsCpu, [m.cpu.percent]);
    pushBounded(charts.analyticsRam, [m.memory.percent]);
    pushBounded(charts.analyticsDisk, [m.disk.percent]);
    pushBounded(charts.analyticsNet, [m.network.upload_kbps, m.network.download_kbps]);

    setStatusBadge(document.getElementById("analytics-cpu-latest"), `${m.cpu.percent.toFixed(1)}%`, m.cpu.status);
    setStatusBadge(document.getElementById("analytics-ram-latest"), `${m.memory.percent.toFixed(1)}%`, m.memory.status);
    setStatusBadge(document.getElementById("analytics-disk-latest"), `${m.disk.percent.toFixed(1)}%`, m.disk.status);
    const netLatest = document.getElementById("analytics-net-latest");
    if (netLatest) {
      netLatest.textContent = `↑ ${m.network.upload_kbps.toFixed(1)} / ↓ ${m.network.download_kbps.toFixed(1)} KB/s`;
    }
  }

  // ------------------------------------------------------------------
  // Alerts Page
  // ------------------------------------------------------------------
  async function loadAlertsPage() {
    const severity = document.getElementById("alerts-severity-filter")?.value || "all";
    const dateVal = document.getElementById("alerts-date-filter")?.value || "";
    const params = new URLSearchParams({ severity, limit: "200" });
    if (dateVal) params.set("date", dateVal);

    try {
      const [alertsData, settingsData] = await Promise.all([
        fetchJson(`/api/alerts?${params.toString()}`),
        fetchJson("/api/settings"),
      ]);

      const summary = alertsData.summary || {};
      document.getElementById("alerts-count-critical").textContent = String(summary.critical ?? 0);
      document.getElementById("alerts-count-warning").textContent = String(summary.warning ?? 0);
      document.getElementById("alerts-count-normal").textContent = String(summary.normal ?? 0);
      updateSidebarBadge(summary.active_count ?? 0);

      const threshEl = document.getElementById("alerts-threshold-summary");
      if (threshEl) {
        threshEl.textContent = `Thresholds: CPU > ${settingsData.cpu_warning_threshold}% (Warn) / ${settingsData.cpu_critical_threshold}% (Crit) | RAM > ${settingsData.ram_warning_threshold}% | Disk > ${settingsData.disk_warning_threshold}%`;
      }

      const tbody = document.getElementById("alerts-table-body");
      const rows = alertsData.alerts || [];
      if (!rows.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="empty-state">No alerts match the selected filter.</td></tr>';
        return;
      }

      tbody.innerHTML = rows
        .map((a) => {
          const metricLabel = a.metric_value != null && a.metric_type !== "system"
            ? `${escapeHtml(String(a.metric_type).toUpperCase())} (${Number(a.metric_value).toFixed(1)}%)`
            : "System";
          const ackLabel = a.acknowledged ? "Acknowledged" : "Active";
          const ackClass = a.acknowledged ? "status-normal" : "status-warning";
          return `
            <tr>
              <td><span class="status-badge ${statusClassFor(a.severity)}"><span class="dot"></span> ${escapeHtml(a.severity)}</span></td>
              <td><strong>${escapeHtml(a.title)}</strong></td>
              <td style="color: var(--text-secondary);">${escapeHtml(a.description)}</td>
              <td class="mono tabular-nums">${metricLabel}</td>
              <td class="mono tabular-nums">${escapeHtml(a.timestamp)}</td>
              <td><span class="status-badge ${ackClass}">${ackLabel}</span></td>
            </tr>`;
        })
        .join("");
    } catch (err) {
      showBanner("alerts-feedback-banner", `Failed to load alerts: ${err.message}`, "error");
    }
  }

  function populateAlertsNotificationFields(cfg) {
    const emailEl = document.getElementById("alerts_email_to");
    if (!emailEl) return;
    emailEl.value = cfg.alert_email_to || "";
    document.getElementById("alerts_email_enabled").checked = Boolean(cfg.alert_email_enabled);
    document.getElementById("alerts_popup_enabled").checked = cfg.popup_alerts_enabled !== false;
    document.getElementById("alerts_desktop_enabled").checked = cfg.desktop_alerts_enabled !== false;
    document.getElementById("alerts_smtp_host").value = cfg.smtp_host || "smtp.gmail.com";
    document.getElementById("alerts_smtp_port").value = cfg.smtp_port || 587;
    document.getElementById("alerts_smtp_username").value = cfg.smtp_username || "";
    document.getElementById("alerts_smtp_password").value = "";
    const statusEl = document.getElementById("alerts_smtp_password_status");
    if (statusEl) {
      statusEl.textContent = cfg.smtp_password_set
        ? "A password is saved (leave blank to keep it)."
        : "No SMTP password saved yet.";
    }
  }

  async function loadEmailLogs() {
    const tbody = document.getElementById("email-logs-body");
    if (!tbody) return;
    try {
      const data = await fetchJson("/api/email-logs?limit=15");
      const logs = data.logs || [];
      if (!logs.length) {
        tbody.innerHTML = '<tr><td colspan="5" class="empty-state">No email delivery attempts recorded yet.</td></tr>';
        return;
      }
      tbody.innerHTML = logs
        .map((log) => {
          const badgeCls = log.status === "Sent" ? "status-normal" : "status-critical";
          return `
            <tr>
              <td><span class="status-badge ${badgeCls}"><span class="dot"></span> ${escapeHtml(log.status)}</span></td>
              <td class="mono">${escapeHtml(log.recipient)}</td>
              <td style="color: var(--text-secondary);">${escapeHtml(log.detail || "")}</td>
              <td>${escapeHtml(log.subject)}</td>
              <td class="mono tabular-nums">${escapeHtml(log.timestamp)}</td>
            </tr>`;
        })
        .join("");
    } catch (_) {
      // Non-fatal
    }
  }

  function initAlertsPage() {
    document.getElementById("alerts-severity-filter")?.addEventListener("change", loadAlertsPage);
    document.getElementById("alerts-date-filter")?.addEventListener("change", loadAlertsPage);
    document.getElementById("alerts-reset-filter")?.addEventListener("click", () => {
      document.getElementById("alerts-severity-filter").value = "all";
      document.getElementById("alerts-date-filter").value = "";
      loadAlertsPage();
    });
    document.getElementById("alerts-ack-all-btn")?.addEventListener("click", async () => {
      try {
        const res = await fetchJson("/api/alerts/acknowledge", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        updateSidebarBadge(res.active_count);
        showBanner("alerts-feedback-banner", "All active alerts acknowledged.", "success");
        await loadAlertsPage();
      } catch (err) {
        showBanner("alerts-feedback-banner", `Could not acknowledge alerts: ${err.message}`, "error");
      }
    });

    const getEmailFormPayload = () => {
      const payload = {
        alert_email_to: document.getElementById("alerts_email_to").value.trim(),
        alert_email_enabled: document.getElementById("alerts_email_enabled").checked,
        popup_alerts_enabled: document.getElementById("alerts_popup_enabled").checked,
        desktop_alerts_enabled: document.getElementById("alerts_desktop_enabled").checked,
        smtp_host: document.getElementById("alerts_smtp_host").value.trim(),
        smtp_port: Number(document.getElementById("alerts_smtp_port").value || 587),
        smtp_username: document.getElementById("alerts_smtp_username").value.trim(),
      };
      const pwd = document.getElementById("alerts_smtp_password").value;
      if (pwd) payload.smtp_password = pwd;
      return payload;
    };

    document.getElementById("alerts-email-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await fetchJson("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(getEmailFormPayload()),
        });
        populateAlertsNotificationFields(res.settings);
        showBanner(
          "alerts-feedback-banner",
          res.settings.alert_email_enabled
            ? `Email alerts enabled for ${res.settings.alert_email_to}.`
            : "Notification preferences saved.",
          "success"
        );
      } catch (err) {
        showBanner("alerts-feedback-banner", `Could not save email settings: ${err.message}`, "error");
      }
    });

    document.getElementById("send-test-email-btn")?.addEventListener("click", async () => {
      const recipient = document.getElementById("alerts_email_to").value.trim();
      if (!recipient) {
        showBanner("alerts-feedback-banner", "Please enter a destination email address first.", "error");
        return;
      }
      try {
        await fetchJson("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(getEmailFormPayload()),
        });
        const res = await fetchJson("/api/alerts/test-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ recipient }),
        });
        showBanner("alerts-feedback-banner", res.message, "success");
      } catch (err) {
        showBanner("alerts-feedback-banner", err.message, "error");
      } finally {
        await loadEmailLogs();
      }
    });

    document.getElementById("test-popup-alert-btn")?.addEventListener("click", async () => {
      try {
        const res = await fetchJson("/api/alerts/test", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ severity: "Warning" }),
        });
        if (res.alert && res.alert.id) {
          lastSeenAlertId = Math.max(lastSeenAlertId, Number(res.alert.id));
          localStorage.setItem(LAST_ALERT_STORAGE_KEY, String(lastSeenAlertId));
          showAlertPopup(res.alert);
        }
        updateSidebarBadge(res.active_count);
        await loadAlertsPage();
        await loadEmailLogs();
      } catch (err) {
        showBanner("alerts-feedback-banner", `Test alert failed: ${err.message}`, "error");
      }
    });

    document.getElementById("enable-desktop-notif-btn")?.addEventListener("click", async () => {
      if (typeof Notification === "undefined") {
        showBanner("alerts-feedback-banner", "Browser desktop notifications are not supported here; in-app pop-ups remain active.", "info");
        return;
      }
      const perm = await Notification.requestPermission();
      if (perm === "granted") {
        showBanner("alerts-feedback-banner", "Browser desktop pop-up notifications enabled.", "success");
      } else {
        showBanner("alerts-feedback-banner", `Browser notification permission: ${perm}. In-app pop-ups will still appear.`, "info");
      }
    });

    fetchJson("/api/settings").then(populateAlertsNotificationFields).catch(() => {});
    loadAlertsPage();
    loadEmailLogs();
  }

  // ------------------------------------------------------------------
  // Monitoring History Page
  // ------------------------------------------------------------------
  async function loadHistoryPage() {
    const dateVal = document.getElementById("history-date-filter")?.value || "";
    const params = new URLSearchParams({ limit: "200" });
    if (dateVal) params.set("date", dateVal);

    try {
      const data = await fetchJson(`/api/history?${params.toString()}`);
      const metricsRows = data.history || [];
      const alertRows = data.alerts || [];

      document.getElementById("history-metrics-count").textContent = `${metricsRows.length} records`;
      document.getElementById("history-alerts-count").textContent = `${alertRows.length} alerts`;

      const metricsBody = document.getElementById("history-metrics-body");
      metricsBody.innerHTML = metricsRows.length
        ? metricsRows
            .map(
              (r) => `
              <tr>
                <td class="mono tabular-nums">${escapeHtml(r.timestamp)}</td>
                <td class="tabular-nums">${Number(r.cpu_percent).toFixed(1)}%</td>
                <td class="tabular-nums">${Number(r.ram_percent).toFixed(1)}%</td>
                <td class="tabular-nums">${r.ram_used_gb} / ${r.ram_total_gb} GB</td>
                <td class="tabular-nums">${Number(r.disk_percent).toFixed(1)}%</td>
                <td class="tabular-nums">${r.disk_used_gb} / ${r.disk_total_gb} GB</td>
                <td class="tabular-nums mono">↑ ${Number(r.net_upload_kbps).toFixed(1)} / ↓ ${Number(r.net_download_kbps).toFixed(1)}</td>
              </tr>`
            )
            .join("")
        : '<tr><td colspan="7" class="empty-state">No monitoring records found for the selected filter.</td></tr>';

      const alertsBody = document.getElementById("history-alerts-body");
      alertsBody.innerHTML = alertRows.length
        ? alertRows
            .map(
              (a) => `
              <tr>
                <td><span class="status-badge ${statusClassFor(a.severity)}"><span class="dot"></span> ${escapeHtml(a.severity)}</span></td>
                <td><strong>${escapeHtml(a.title)}</strong></td>
                <td style="color: var(--text-secondary);">${escapeHtml(a.description)}</td>
                <td class="mono tabular-nums">${escapeHtml(a.timestamp)}</td>
              </tr>`
            )
            .join("")
        : '<tr><td colspan="4" class="empty-state">No alert records found for the selected filter.</td></tr>';
    } catch (err) {
      showBanner("history-banner", `Failed to load monitoring history: ${err.message}`, "error");
    }
  }

  function initHistoryPage() {
    const tabs = document.querySelectorAll("[data-history-tab]");
    const metricsPanel = document.getElementById("history-metrics-panel");
    const alertsPanel = document.getElementById("history-alerts-panel");

    tabs.forEach((btn) => {
      btn.addEventListener("click", () => {
        tabs.forEach((t) => t.classList.remove("active"));
        btn.classList.add("active");
        const target = btn.dataset.historyTab;
        metricsPanel.style.display = target === "metrics" ? "block" : "none";
        alertsPanel.style.display = target === "alerts" ? "block" : "none";
      });
    });

    document.getElementById("history-date-filter")?.addEventListener("change", loadHistoryPage);
    document.getElementById("history-reset-btn")?.addEventListener("click", () => {
      document.getElementById("history-date-filter").value = "";
      loadHistoryPage();
    });
    document.getElementById("history-refresh-btn")?.addEventListener("click", loadHistoryPage);

    const modal = document.getElementById("clear-history-modal");
    document.getElementById("history-clear-btn")?.addEventListener("click", () => {
      modal.classList.remove("hidden");
    });
    document.getElementById("cancel-clear-btn")?.addEventListener("click", () => {
      modal.classList.add("hidden");
    });
    document.getElementById("confirm-clear-btn")?.addEventListener("click", async () => {
      const scope = document.getElementById("clear-scope-select").value;
      try {
        const res = await fetchJson("/api/history", {
          method: "DELETE",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ scope }),
        });
        modal.classList.add("hidden");
        updateSidebarBadge(res.active_count ?? 0);
        showBanner("history-banner", "Monitoring history cleared successfully.", "success");
        await loadHistoryPage();
      } catch (err) {
        modal.classList.add("hidden");
        showBanner("history-banner", `Failed to clear history: ${err.message}`, "error");
      }
    });

    loadHistoryPage();
  }

  // ------------------------------------------------------------------
  // Settings Page
  // ------------------------------------------------------------------
  async function loadSettingsForm() {
    try {
      const cfg = await fetchJson("/api/settings");
      document.getElementById("cpu_warning_threshold").value = cfg.cpu_warning_threshold;
      document.getElementById("cpu_critical_threshold").value = cfg.cpu_critical_threshold;
      document.getElementById("ram_warning_threshold").value = cfg.ram_warning_threshold;
      document.getElementById("disk_warning_threshold").value = cfg.disk_warning_threshold;
      document.getElementById("refresh_interval").value = cfg.refresh_interval;
      document.getElementById("alert_email_to").value = cfg.alert_email_to || "";
      document.getElementById("alert_email_enabled").checked = Boolean(cfg.alert_email_enabled);
      document.getElementById("popup_alerts_enabled").checked = cfg.popup_alerts_enabled !== false;
      document.getElementById("desktop_alerts_enabled").checked = cfg.desktop_alerts_enabled !== false;
      document.getElementById("smtp_host").value = cfg.smtp_host || "smtp.gmail.com";
      document.getElementById("smtp_port").value = cfg.smtp_port || 587;
      document.getElementById("smtp_username").value = cfg.smtp_username || "";
      document.getElementById("smtp_password").value = "";
      const pwdHint = document.getElementById("settings_smtp_password_status");
      if (pwdHint) {
        pwdHint.textContent = cfg.smtp_password_set
          ? "A password is saved (leave blank to keep it)."
          : "No SMTP password saved yet.";
      }
    } catch (err) {
      showBanner("settings-banner", `Failed to load settings: ${err.message}`, "error");
    }
  }

  function initSettingsPage() {
    const form = document.getElementById("settings-form");
    form?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        cpu_warning_threshold: Number(document.getElementById("cpu_warning_threshold").value),
        cpu_critical_threshold: Number(document.getElementById("cpu_critical_threshold").value),
        ram_warning_threshold: Number(document.getElementById("ram_warning_threshold").value),
        disk_warning_threshold: Number(document.getElementById("disk_warning_threshold").value),
        refresh_interval: Number(document.getElementById("refresh_interval").value),
        alert_email_to: document.getElementById("alert_email_to").value.trim(),
        alert_email_enabled: document.getElementById("alert_email_enabled").checked,
        popup_alerts_enabled: document.getElementById("popup_alerts_enabled").checked,
        desktop_alerts_enabled: document.getElementById("desktop_alerts_enabled").checked,
        smtp_host: document.getElementById("smtp_host").value.trim(),
        smtp_port: Number(document.getElementById("smtp_port").value || 587),
        smtp_username: document.getElementById("smtp_username").value.trim(),
      };
      const pwd = document.getElementById("smtp_password").value;
      if (pwd) payload.smtp_password = pwd;

      try {
        const res = await fetchJson("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        await loadSettingsForm();
        applyPollingInterval(res.settings.refresh_interval);
        showBanner("settings-banner", "Settings saved persistently to SQLite.", "success");
      } catch (err) {
        showBanner("settings-banner", `Validation error: ${err.message}`, "error");
      }
    });

    document.getElementById("reset-defaults-btn")?.addEventListener("click", async () => {
      const defaults = {
        cpu_warning_threshold: 80,
        cpu_critical_threshold: 90,
        ram_warning_threshold: 85,
        disk_warning_threshold: 90,
        refresh_interval: 2,
      };
      try {
        const res = await fetchJson("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(defaults),
        });
        await loadSettingsForm();
        applyPollingInterval(res.settings.refresh_interval);
        showBanner("settings-banner", "Default thresholds and 2s refresh interval restored.", "info");
      } catch (err) {
        showBanner("settings-banner", `Failed to restore defaults: ${err.message}`, "error");
      }
    });

    loadSettingsForm();
  }

  // ------------------------------------------------------------------
  // Global Polling Loop & Bootstrap
  // ------------------------------------------------------------------
  async function pollOnce() {
    try {
      const metrics = await fetchJson("/api/metrics");
      setConnectionState(true, metrics.timestamp);
      updateSidebarBadge(metrics.active_alerts);
      maybeTriggerAlertPopup(metrics);

      if (metrics.thresholds && metrics.thresholds.refresh_interval) {
        const configuredSec = Number(metrics.thresholds.refresh_interval);
        if (configuredSec >= 1 && configuredSec !== refreshIntervalSec) {
          applyPollingInterval(configuredSec);
        }
      }

      if (PAGE === "overview") {
        renderOverviewMetrics(metrics);
        refreshOverviewAlerts();
      } else if (PAGE === "analytics") {
        updateAnalyticsLive(metrics);
      } else if (PAGE === "health") {
        const upEl = document.getElementById("health-uptime");
        if (upEl) upEl.textContent = metrics.uptime;
      }
    } catch (_) {
      setConnectionState(false, null);
    }
  }

  function applyPollingInterval(seconds) {
    const safeSec = Math.max(1, Math.min(60, Number(seconds) || 2));
    refreshIntervalSec = safeSec;
    const intervalEl = document.getElementById("sidebar-interval");
    if (intervalEl) intervalEl.textContent = String(safeSec);

    if (pollTimerId) clearInterval(pollTimerId);
    pollTimerId = setInterval(pollOnce, safeSec * 1000);
  }

  function initSidebarToggle() {
    const sidebar = document.getElementById("sidebar");
    const toggle = document.getElementById("menu-toggle");
    toggle?.addEventListener("click", () => {
      sidebar?.classList.toggle("open");
    });
  }

  async function bootstrap() {
    initSidebarToggle();
    initThemeToggle();

    try {
      const settings = await fetchJson("/api/settings");
      refreshIntervalSec = Number(settings.refresh_interval) || 2;
    } catch (_) {
      refreshIntervalSec = 2;
    }

    if (PAGE === "overview") {
      initOverviewCharts();
      await seedOverviewChartsFromHistory();
    } else if (PAGE === "health") {
      await loadServerHealth();
      document.getElementById("refresh-health-btn")?.addEventListener("click", loadServerHealth);
    } else if (PAGE === "analytics") {
      initAnalyticsCharts();
      await loadAnalyticsHistory();
      document.getElementById("analytics-limit")?.addEventListener("change", loadAnalyticsHistory);
      document.getElementById("analytics-refresh-btn")?.addEventListener("click", loadAnalyticsHistory);
    } else if (PAGE === "alerts") {
      initAlertsPage();
    } else if (PAGE === "history") {
      initHistoryPage();
    } else if (PAGE === "settings") {
      initSettingsPage();
    }

    await pollOnce();
    applyPollingInterval(refreshIntervalSec);
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
