/**
 * BenchLab Pro Live Telemetry Charts powered by uPlot (with offline Canvas fallback).
 */

function _fmtElapsed(sec) {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

function makeLiveTooltipPlugin(seriesUnits) {
  let tipEl = null;
  return {
    hooks: {
      ready: [
        (u) => {
          tipEl = document.createElement("div");
          tipEl.className = "live-uplot-tooltip";
          u.over.appendChild(tipEl);
          u.over.addEventListener("mouseleave", () => {
            if (tipEl) tipEl.style.display = "none";
          });
        },
      ],
      setCursor: [
        (u) => {
          if (!tipEl) return;
          const idx = u.cursor.idx;
          const left = u.cursor.left;
          const top = u.cursor.top;
          if (idx == null || left == null || left < 0 || u.data[0][idx] == null) {
            tipEl.style.display = "none";
            return;
          }
          const rows = [];
          for (let i = 1; i < u.series.length; i++) {
            const s = u.series[i];
            if (!s.show) continue;
            const raw = u.data[i][idx];
            const unit = seriesUnits[i - 1] || "";
            let valStr = "--";
            if (raw != null && !Number.isNaN(Number(raw))) {
              const num = Number(raw);
              valStr = unit === "MHz" ? `${Math.round(num).toLocaleString()} MHz` : `${num.toFixed(1)} ${unit}`;
            }
            const color = typeof s.stroke === "function" ? s.stroke(u, i) : s.stroke;
            rows.push(
              `<div class="lut-row"><span class="lut-pill" style="background:${color}"></span><span class="lut-lbl">${s.label}</span><strong class="lut-val">${valStr}</strong></div>`
            );
          }
          tipEl.innerHTML = `<div class="lut-time">${_fmtElapsed(u.data[0][idx])}</div>${rows.join("")}`;
          tipEl.style.display = "block";

          const overW = u.over.clientWidth || 400;
          const overH = u.over.clientHeight || 220;
          const tipW = tipEl.offsetWidth || 160;
          const tipH = tipEl.offsetHeight || 90;
          const x = left + 14 + tipW > overW ? Math.max(4, left - tipW - 12) : left + 14;
          const y = top + 14 + tipH > overH ? Math.max(4, top - tipH - 12) : Math.max(4, top + 10);
          tipEl.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
        },
      ],
    },
  };
}

class LiveChartController {
  constructor(tempPowerEl, clocksEl, maxPoints = 180) {
    this.tempPowerEl = tempPowerEl;
    this.clocksEl = clocksEl;
    this.maxPoints = maxPoints;

    // Parallel typed-friendly arrays for uPlot: [x_sec, s1, s2, ...]
    this.times = [];
    this.cpuTemp = [];
    this.gpuTemp = [];
    this.cpuPower = [];
    this.gpuPower = [];
    this.cpuClock = [];
    this.gpuClock = [];

    this.uTempPower = null;
    this.uClocks = null;
    this._initCharts();

    window.addEventListener("resize", () => this.resize());
  }

  _initCharts() {
    if (typeof window.uPlot !== "function") {
      this._renderFallbackNotice();
      return;
    }

    const commonAxes = [
      {
        stroke: "#94a0b8",
        grid: { stroke: "rgba(42, 50, 66, 0.7)", width: 1 },
        values: (_, ticks) => ticks.map((v) => `${Math.round(v)}s`),
      },
      {
        stroke: "#94a0b8",
        grid: { stroke: "rgba(42, 50, 66, 0.7)", width: 1 },
      },
    ];

    const tpWidth = Math.max(320, this.tempPowerEl.clientWidth || 520);
    const ckWidth = Math.max(320, this.clocksEl.clientWidth || 520);

    this.uTempPower = new window.uPlot(
      {
        width: tpWidth,
        height: 240,
        legend: { show: false },
        cursor: { drag: { x: false, y: false }, sync: { key: "live" } },
        plugins: [makeLiveTooltipPlugin(["°C", "°C", "W", "W"])],
        scales: {
          x: { time: false },
          temp: { auto: false, range: [0, 125] },
          power: {
            auto: true,
            range: (_u, _min, max) => [0, Math.max(25, Math.ceil((max || 0) * 1.15))],
          },
        },
        axes: [
          {
            stroke: "#94a0b8",
            grid: { stroke: "rgba(42, 50, 66, 0.7)", width: 1 },
            values: (_, ticks) => ticks.map((v) => `${Math.round(v)}s`),
          },
          {
            scale: "temp",
            side: 3,
            stroke: "#fca5a5",
            grid: { stroke: "rgba(42, 50, 66, 0.7)", width: 1 },
            values: (_, ticks) => ticks.map((v) => `${Math.round(v)}°`),
          },
          {
            scale: "power",
            side: 1,
            stroke: "#93c5fd",
            grid: { show: false },
            values: (_, ticks) => ticks.map((v) => `${Math.round(v)}W`),
          },
        ],
        series: [
          { label: "Time (s)" },
          { label: "CPU °C", scale: "temp", stroke: "#ef4444", width: 2, points: { show: false } },
          { label: "GPU °C", scale: "temp", stroke: "#f59e0b", width: 2, points: { show: false } },
          { label: "CPU W", scale: "power", stroke: "#3b82f6", width: 2, points: { show: false } },
          { label: "GPU W", scale: "power", stroke: "#22c55e", width: 2, points: { show: false } },
        ],
      },
      [[0], [0], [0], [0], [0]],
      this.tempPowerEl
    );

    this.uClocks = new window.uPlot(
      {
        width: ckWidth,
        height: 240,
        legend: { show: false },
        cursor: { drag: { x: false, y: false }, sync: { key: "live" } },
        plugins: [makeLiveTooltipPlugin(["MHz", "MHz"])],
        scales: {
          x: { time: false },
          y: {
            auto: true,
            range: (_u, _min, max) => [0, Math.max(1000, Math.ceil((max || 0) * 1.1))],
          },
        },
        axes: [
          {
            stroke: "#94a0b8",
            grid: { stroke: "rgba(42, 50, 66, 0.7)", width: 1 },
            values: (_, ticks) => ticks.map((v) => `${Math.round(v)}s`),
          },
          {
            stroke: "#94a0b8",
            grid: { stroke: "rgba(42, 50, 66, 0.7)", width: 1 },
            values: (_, ticks) => ticks.map((v) => `${Math.round(v)}`),
          },
        ],
        series: [
          { label: "Time (s)" },
          { label: "CPU Eff MHz", stroke: "#60a5fa", width: 2, points: { show: false } },
          { label: "GPU MHz", stroke: "#34d399", width: 2, points: { show: false } },
        ],
      },
      [[0], [0], [0]],
      this.clocksEl
    );
  }

  _renderFallbackNotice() {
    const html = `
      <div style="padding:18px;color:#94a0b8;font-size:12px;border:1px dashed #2a3242;border-radius:8px;">
        Không tải được uPlot CDN (đang offline). KPI thời gian thực ở trên vẫn hoạt động bình thường.
        Tải <code>uPlot.iife.min.js</code> vào <code>benchlab/ui/web_ui/js/vendor/</code> cho chế độ offline hoàn toàn.
      </div>`;
    this.tempPowerEl.innerHTML = html;
    this.clocksEl.innerHTML = html;
  }

  pushSample(sample) {
    this.times.push(sample.elapsed_sec);
    this.cpuTemp.push(sample.cpu_temp_c);
    this.gpuTemp.push(sample.gpu_temp_c);
    this.cpuPower.push(sample.cpu_power_w);
    this.gpuPower.push(sample.gpu_power_w);
    this.cpuClock.push(sample.cpu_eff_clock_mhz);
    this.gpuClock.push(sample.gpu_clock_mhz);

    if (this.times.length > this.maxPoints) {
      this.times.shift();
      this.cpuTemp.shift();
      this.gpuTemp.shift();
      this.cpuPower.shift();
      this.gpuPower.shift();
      this.cpuClock.shift();
      this.gpuClock.shift();
    }
    this.redraw();
  }

  loadHistory(samples) {
    this.times = [];
    this.cpuTemp = [];
    this.gpuTemp = [];
    this.cpuPower = [];
    this.gpuPower = [];
    this.cpuClock = [];
    this.gpuClock = [];
    for (const s of samples.slice(-this.maxPoints)) {
      this.times.push(s.elapsed_sec);
      this.cpuTemp.push(s.cpu_temp_c);
      this.gpuTemp.push(s.gpu_temp_c);
      this.cpuPower.push(s.cpu_power_w);
      this.gpuPower.push(s.gpu_power_w);
      this.cpuClock.push(s.cpu_eff_clock_mhz);
      this.gpuClock.push(s.gpu_clock_mhz);
    }
    this.redraw();
  }

  redraw() {
    if (!this.times.length) return;
    if (this.uTempPower) {
      this.uTempPower.setData([
        this.times,
        this.cpuTemp,
        this.gpuTemp,
        this.cpuPower,
        this.gpuPower,
      ]);
    }
    if (this.uClocks) {
      this.uClocks.setData([this.times, this.cpuClock, this.gpuClock]);
    }
  }

  resize() {
    if (this.uTempPower && this.tempPowerEl.clientWidth > 100) {
      this.uTempPower.setSize({ width: this.tempPowerEl.clientWidth, height: 240 });
    }
    if (this.uClocks && this.clocksEl.clientWidth > 100) {
      this.uClocks.setSize({ width: this.clocksEl.clientWidth, height: 240 });
    }
  }
}

window.LiveChartController = LiveChartController;
