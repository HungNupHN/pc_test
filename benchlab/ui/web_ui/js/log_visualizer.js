/**
 * BenchLab Pro Log Visualizer (Synchronized multi-chart uPlot + Avg line + Peak marker + Sensor sidebar).
 */

class LogVisualizerController {
  constructor() {
    this.modal = document.getElementById("logVisualizerModal");
    this.chartsHost = document.getElementById("lvChartsHost");
    this.sensorListEl = document.getElementById("lvSensorList");
    this.searchInput = document.getElementById("lvSensorSearch");
    this.footerInfo = document.getElementById("lvFooterInfo");
    this.csvBtn = document.getElementById("lvDownloadCsv");
    this.titleEl = document.getElementById("lvTitle");

    this.data = null;
    this.activeSensors = new Set();
    this.plots = [];
    this.plotEntries = [];
    this.syncKey = typeof window.uPlot === "function" ? window.uPlot.sync("benchlab-lv") : null;

    document.getElementById("lvCloseBtn").addEventListener("click", () => this.close());
    document.getElementById("lvResetZoomBtn").addEventListener("click", () => this.resetView());
    this.searchInput.addEventListener("input", () => this._renderSensorSidebar());
    window.addEventListener("resize", () => this._resizePlots());
  }

  resetView() {
    if (!this.data || !this.data.timestamps.length) return;
    const minX = this.data.timestamps[0];
    const maxX = this.data.timestamps[this.data.timestamps.length - 1];
    for (const entry of this.plotEntries) {
      localStorage.removeItem(`benchlab_lv_h_${entry.id}`);
      entry.plot.setSize({ width: entry.plot.width, height: entry.defaultHeight });
      entry.plot.setScale("x", { min: minX, max: maxX });
    }
  }

  async open(machineSlug, runName, testId, testName) {
    this.titleEl.textContent = `${testName} — ${runName}`;
    this.chartsHost.innerHTML = `<div class="pf-detail" style="padding:24px;">Đang tải dữ liệu cảm biến...</div>`;
    this.modal.classList.add("open");

    const data = await fetch(
      `/api/runs/${encodeURIComponent(machineSlug)}/${encodeURIComponent(runName)}/telemetry/${encodeURIComponent(testId)}`
    ).then((r) => r.json());

    this.data = data;
    this.csvBtn.href = data.csv_download_url;
    this.footerInfo.textContent = `File: ${data.csv_filename} · ${data.point_count} data points · ${Object.keys(data.series).length} sensors`;

    // Default visible sensors: temp + clock + power + fan/throttle if non-zero
    this.activeSensors = new Set();
    for (const [key, s] of Object.entries(data.series)) {
      if (s.chart in { temp: 1, clock: 1, power: 1 } || s.max > 0) {
        if (key !== "ram_used_gb") this.activeSensors.add(key);
      }
    }

    this._renderSensorSidebar();
    this._renderCharts();
  }

  close() {
    this.modal.classList.remove("open");
    this._destroyPlots();
  }

  _destroyPlots() {
    for (const p of this.plots) {
      try {
        p.destroy();
      } catch (_) {}
    }
    this.plots = [];
    this.plotEntries = [];
  }

  _resizePlots() {
    const w = Math.max(360, (this.chartsHost.clientWidth || 720) - 24);
    for (const p of this.plots) {
      p.setSize({ width: w, height: p.height });
    }
  }

  _renderSensorSidebar() {
    if (!this.data) return;
    const q = (this.searchInput.value || "").trim().toLowerCase();
    const groups = {};
    for (const [key, s] of Object.entries(this.data.series)) {
      if (q && !s.label.toLowerCase().includes(q) && !key.toLowerCase().includes(q) && !s.group.toLowerCase().includes(q)) {
        continue;
      }
      if (!groups[s.group]) groups[s.group] = [];
      groups[s.group].push([key, s]);
    }

    this.sensorListEl.innerHTML = Object.entries(groups)
      .map(
        ([grp, items]) => `
        <div class="lv-sensor-group">
          <div class="test-group-title">${grp}</div>
          ${items
            .map(([key, s]) => {
              const checked = this.activeSensors.has(key) ? "checked" : "";
              return `
              <label class="lv-sensor-item">
                <input type="checkbox" class="lv-sensor-cb" value="${key}" ${checked} />
                <span class="lv-dot" style="background:${s.color}"></span>
                <span class="lv-sname">${s.label}</span>
                <span class="lv-sval">${s.max}${s.unit ? " " + s.unit : ""}</span>
              </label>`;
            })
            .join("")}
        </div>`
      )
      .join("");

    this.sensorListEl.querySelectorAll(".lv-sensor-cb").forEach((cb) => {
      cb.addEventListener("change", () => {
        if (cb.checked) this.activeSensors.add(cb.value);
        else this.activeSensors.delete(cb.value);
        this._renderCharts();
      });
    });
  }

  _renderCharts() {
    this._destroyPlots();
    this.chartsHost.innerHTML = "";
    if (!this.data || typeof window.uPlot !== "function") return;

    const chartDefs = [
      { id: "temp", title: "1. Temperature (°C)", defaultHeight: 295 },
      { id: "clock", title: "2. Effective Clocks (MHz)", defaultHeight: 280 },
      { id: "power", title: "3. Power Consumption (W)", defaultHeight: 280 },
      { id: "system", title: "4. Fan Speed & Throttling / Memory", defaultHeight: 280 },
    ];

    const width = Math.max(360, (this.chartsHost.clientWidth || 720) - 24);
    const ts = this.data.timestamps;
    const splinePaths = typeof window.uPlot.paths?.spline === "function" ? window.uPlot.paths.spline() : undefined;

    for (const def of chartDefs) {
      const keys = Object.keys(this.data.series).filter(
        (k) => this.activeSensors.has(k) && this.data.series[k].chart === def.id
      );
      if (!keys.length) continue;

      const savedH = Number(localStorage.getItem(`benchlab_lv_h_${def.id}`));
      const chartH = Number.isFinite(savedH) && savedH >= 140 && savedH <= 700 ? savedH : def.defaultHeight;

      const card = document.createElement("div");
      card.className = "lv-chart-card";
      card.innerHTML = `
        <div class="lv-chart-title">${def.title}</div>
        <div class="lv-chart-mount"></div>
        <div class="lv-resize-handle" title="Kéo lên/xuống để chỉnh chiều cao biểu đồ"></div>`;
      this.chartsHost.appendChild(card);
      const mount = card.querySelector(".lv-chart-mount");
      const resizeHandle = card.querySelector(".lv-resize-handle");

      const seriesCfg = [{ label: "Time", value: (_, v) => (v == null ? "--" : `${v.toFixed(1)}s`) }];
      const dataArr = [ts];
      const metaList = [];

      for (const k of keys) {
        const s = this.data.series[k];
        seriesCfg.push({
          label: `${s.label} (${s.unit})`,
          stroke: s.color,
          width: 2,
          paths: splinePaths,
          points: { show: false },
          value: (_, v) => (v == null ? "--" : `${v} ${s.unit}`),
        });
        dataArr.push(s.values);
        metaList.push(s);
      }

      // Primary series for Avg dashed line & Peak glowing marker (pick highest-avg series in chart)
      const primaryIdx = metaList.reduce((best, cur, idx) => (cur.avg > metaList[best].avg ? idx : best), 0);
      const primary = metaList[primaryIdx];

      const overlayPlugin = {
        hooks: {
          draw: [
            (u) => {
              const { ctx } = u;
              const { left, top, width: pw, height: ph } = u.bbox;
              ctx.save();
              ctx.beginPath();
              ctx.rect(left, top, pw, ph);
              ctx.clip();

              const dpr = window.uPlot.pxRatio || window.devicePixelRatio || 1;
              const fontPx = Math.round(13 * dpr);
              const padX = 8 * dpr;
              const padY = 4 * dpr;
              const radius = 5 * dpr;
              const margin = 4 * dpr;

              ctx.font = `700 ${fontPx}px Inter, -apple-system, BlinkMacSystemFont, sans-serif`;

              const drawPill = (text, rawX, rawY, textColor, borderColor) => {
                const textWidth = ctx.measureText(text).width;
                const boxW = textWidth + padX * 2;
                const boxH = fontPx + padY * 2;
                const boxX = Math.min(left + pw - boxW - margin, Math.max(left + margin, rawX));
                const boxY = Math.min(top + ph - boxH - margin, Math.max(top + margin, rawY));

                ctx.fillStyle = "rgba(15, 23, 42, 0.92)";
                ctx.strokeStyle = borderColor;
                ctx.lineWidth = 1.5 * dpr;
                ctx.beginPath();
                if (typeof ctx.roundRect === "function") {
                  ctx.roundRect(boxX, boxY, boxW, boxH, radius);
                } else {
                  ctx.rect(boxX, boxY, boxW, boxH);
                }
                ctx.fill();
                ctx.stroke();

                ctx.textAlign = "center";
                ctx.textBaseline = "middle";
                ctx.fillStyle = textColor;
                ctx.fillText(text, boxX + boxW / 2, boxY + boxH / 2);
              };

              // 1. Dashed Horizontal Average Line + dark pill badge
              const avgY = u.valToPos(primary.avg, "y", true);
              if (Number.isFinite(avgY)) {
                ctx.strokeStyle = "rgba(255, 255, 255, 0.55)";
                ctx.lineWidth = 1.5 * dpr;
                ctx.setLineDash([6 * dpr, 5 * dpr]);
                ctx.beginPath();
                ctx.moveTo(left, avgY);
                ctx.lineTo(left + pw, avgY);
                ctx.stroke();
                ctx.setLineDash([]);

                const avgTxt = `Avg: ${primary.avg}${primary.unit}`;
                const avgBoxW = ctx.measureText(avgTxt).width + padX * 2;
                const avgBoxH = fontPx + padY * 2;
                drawPill(
                  avgTxt,
                  left + pw - avgBoxW - 6 * dpr,
                  avgY - avgBoxH - 4 * dpr,
                  "#e2e8f0",
                  "rgba(148, 163, 184, 0.6)"
                );
              }

              // 2. Glowing Peak Marker dot + dark pill badge (auto-flip below dot if near top)
              const peakX = u.valToPos(ts[primary.max_index], "x", true);
              const peakY = u.valToPos(primary.max, "y", true);
              if (Number.isFinite(peakX) && Number.isFinite(peakY)) {
                ctx.shadowColor = primary.color;
                ctx.shadowBlur = 10 * dpr;
                ctx.fillStyle = primary.color;
                ctx.beginPath();
                ctx.arc(peakX, peakY, 5.5 * dpr, 0, Math.PI * 2);
                ctx.fill();

                ctx.shadowBlur = 0;
                ctx.strokeStyle = "#ffffff";
                ctx.lineWidth = 2 * dpr;
                ctx.stroke();

                const peakTxt = `Peak: ${primary.max}${primary.unit}`;
                const peakBoxH = fontPx + padY * 2;
                const rawPy = (peakY - peakBoxH - 8 * dpr < top + margin)
                  ? (peakY + 10 * dpr)
                  : (peakY - peakBoxH - 8 * dpr);
                drawPill(peakTxt, peakX + 10 * dpr, rawPy, "#fde047", primary.color);
              }

              ctx.restore();
            },
          ],
        },
      };

      const minX = ts[0];
      const maxX = ts[ts.length - 1];
      const minSpan = Math.min(2.0, (maxX - minX) * 0.05 || 1.0);

      const syncAllX = (nMin, nMax) => {
        for (const p of this.plots) {
          p.setScale("x", { min: nMin, max: nMax });
        }
      };

      const wheelZoomPanPlugin = {
        hooks: {
          ready: [
            (u) => {
              const over = u.over;
              over.style.cursor = "grab";

              // 1. Mouse wheel / Mac trackpad pinch zoom centered at cursor X
              over.addEventListener(
                "wheel",
                (e) => {
                  e.preventDefault();
                  const rect = over.getBoundingClientRect();
                  const leftX = e.clientX - rect.left;
                  const xVal = u.posToVal(leftX, "x");
                  const curMin = u.scales.x.min;
                  const curMax = u.scales.x.max;
                  const curRange = curMax - curMin;

                  const factor = e.deltaY < 0 ? 0.82 : 1.22;
                  let nextRange = Math.max(minSpan, Math.min(maxX - minX, curRange * factor));
                  const ratio = (xVal - curMin) / (curRange || 1);
                  let nMin = xVal - ratio * nextRange;
                  let nMax = nMin + nextRange;

                  if (nMin < minX) {
                    nMin = minX;
                    nMax = Math.min(maxX, nMin + nextRange);
                  }
                  if (nMax > maxX) {
                    nMax = maxX;
                    nMin = Math.max(minX, nMax - nextRange);
                  }
                  syncAllX(nMin, nMax);
                },
                { passive: false }
              );

              // 2. Left-click drag to Pan horizontally (clamped to [minX, maxX])
              over.addEventListener("mousedown", (e) => {
                if (e.button !== 0 || e.shiftKey) return;
                e.preventDefault();
                over.style.cursor = "grabbing";
                const startClientX = e.clientX;
                const startMin = u.scales.x.min;
                const startMax = u.scales.x.max;
                const span = startMax - startMin;
                const pxWidth = over.clientWidth || 1;
                const unitsPerPx = span / pxWidth;

                const onMove = (me) => {
                  const dxPx = me.clientX - startClientX;
                  let nMin = startMin - dxPx * unitsPerPx;
                  let nMax = nMin + span;
                  if (nMin < minX) {
                    nMin = minX;
                    nMax = minX + span;
                  }
                  if (nMax > maxX) {
                    nMax = maxX;
                    nMin = maxX - span;
                  }
                  syncAllX(nMin, nMax);
                };
                const onUp = () => {
                  over.style.cursor = "grab";
                  window.removeEventListener("mousemove", onMove);
                  window.removeEventListener("mouseup", onUp);
                };
                window.addEventListener("mousemove", onMove);
                window.addEventListener("mouseup", onUp);
              });

              // 3. Double-click to reset zoom across all charts
              over.addEventListener("dblclick", () => {
                syncAllX(minX, maxX);
              });
            },
          ],
        },
      };

      const plot = new window.uPlot(
        {
          width,
          height: chartH,
          cursor: {
            sync: this.syncKey ? { key: this.syncKey.key, setSeries: true } : undefined,
            drag: { x: false, y: false },
          },
          scales: {
            x: { time: false, min: minX, max: maxX },
            y: {
              range: (_u, min, max) => {
                const pad = (max - min) * 0.1 || 5;
                return [Math.max(0, min - pad), max + pad];
              },
            },
          },
          axes: [
            {
              stroke: "#94a0b8",
              grid: { stroke: "rgba(255,255,255,0.08)", width: 1, dash: [3, 4] },
              values: (_, ticks) => ticks.map((v) => `${Math.round(v)}s`),
            },
            {
              stroke: "#94a0b8",
              grid: { stroke: "rgba(255,255,255,0.08)", width: 1, dash: [3, 4] },
            },
          ],
          series: seriesCfg,
          plugins: [overlayPlugin, wheelZoomPanPlugin],
        },
        dataArr,
        mount
      );

      // Interactive vertical resize handle at bottom of each chart card
      resizeHandle.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const startY = e.clientY;
        const startH = plot.height;
        resizeHandle.classList.add("active");

        const onMove = (me) => {
          const nextH = Math.max(140, Math.min(700, Math.round(startH + (me.clientY - startY))));
          plot.setSize({ width: plot.width, height: nextH });
        };
        const onUp = () => {
          resizeHandle.classList.remove("active");
          localStorage.setItem(`benchlab_lv_h_${def.id}`, String(plot.height));
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      this.plots.push(plot);
      this.plotEntries.push({ plot, id: def.id, defaultHeight: def.defaultHeight });
    }
  }
}

window.LogVisualizerController = LogVisualizerController;
