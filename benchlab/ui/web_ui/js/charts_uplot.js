/**
 * BenchLab Pro Live Telemetry Charts powered by uPlot (with offline Canvas fallback).
 */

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
        cursor: { drag: { x: false, y: false } },
        scales: { x: { time: false }, y: { auto: true, range: [0, 125] } },
        axes: commonAxes,
        series: [
          { label: "Time (s)" },
          { label: "CPU °C", stroke: "#ef4444", width: 2, points: { show: false } },
          { label: "GPU °C", stroke: "#f59e0b", width: 2, points: { show: false } },
          { label: "CPU W", stroke: "#3b82f6", width: 2, points: { show: false } },
          { label: "GPU W", stroke: "#22c55e", width: 2, points: { show: false } },
        ],
      },
      [[0], [0], [0], [0], [0]],
      this.tempPowerEl
    );

    this.uClocks = new window.uPlot(
      {
        width: ckWidth,
        height: 240,
        cursor: { drag: { x: false, y: false } },
        scales: { x: { time: false }, y: { auto: true, range: [0, 5500] } },
        axes: commonAxes,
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
