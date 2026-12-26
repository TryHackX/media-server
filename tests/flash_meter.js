/**
 * The page's clock and sound in the hands of a test, and a meter of how the visualizers flash
 * (tests/test_browser_flashes.py puts it into the page before anything else).
 *
 * From `hold` on, time passes only in `run`: every frame is a sixtieth of a second long however
 * slowly it is drawn, and every AnalyserNode hears a signal computed here. So a slow machine
 * measures what a fast one does.
 *
 * What counts is WCAG 2.3.1's flash: a pair of opposing changes of relative luminance by 0.1 or
 * more, the darker one below 0.8, counted in each of 144 fields of the picture on its own. The mean
 * of the whole picture hides most of them.
 */
(() => {
  const RATE = 48_000;
  const ACROSS = 16;
  const DOWN = 9;
  const WIDTH = 160;
  const HEIGHT = 90;
  const real = { ask: window.requestAnimationFrame.bind(window), cancel: window.cancelAnimationFrame.bind(window), now: performance.now.bind(performance) };
  const waiting = new Map();
  let asked = 1e9;
  /** The held clock (ms); null while the page has its own. */
  let clock = null;
  let heldAt = 0;
  let signal = new Float32Array(1);

  window.requestAnimationFrame = (callback) => {
    if (clock === null) return real.ask(callback);
    asked += 1;
    waiting.set(asked, callback);
    return asked;
  };
  window.cancelAnimationFrame = (id) => {
    if (!waiting.delete(id)) real.cancel(id);
  };
  performance.now = () => clock ?? real.now();

  // --- The sound ------------------------------------------------------------------------------

  function makeSignal(kind, seconds) {
    const out = new Float32Array(Math.ceil(seconds * RATE));
    let seed = 7;
    const random = () => {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    const add = (from, length, gain, sample) => {
      const start = Math.floor(from * RATE);
      for (let i = 0; i < length * RATE && start + i < out.length; i += 1) out[start + i] += gain * sample(i / RATE);
    };
    const tone = (hz) => (t) => Math.sin(t * hz * Math.PI * 2);
    if (kind === "house") {
      const beat = 60 / 128;
      for (let k = 0; k * beat < seconds; k += 1) {
        add(k * beat, 0.28, 0.75, (t) => Math.sin(2 * Math.PI * (48 * t + 110 / 28 * (1 - Math.exp(-28 * t)))) * Math.exp(-9 * t));
        add((k + 0.5) * beat, 0.06, 0.16, (t) => (random() * 2 - 1) * Math.exp(-50 * t));
        if (k % 2) add(k * beat, 0.16, 0.22, (t) => (random() * 2 - 1) * Math.exp(-19 * t));
        add((k + 0.3) * beat, 0.65 * beat, 0.22, tone(55));
      }
      for (const hz of [220, 277, 330, 440, 660, 880, 1320, 2640]) add(0, seconds, 0.035, tone(hz));
    } else if (kind === "gate") {
      for (let k = 0; k / 8 < seconds; k += 1) {
        add(k / 8, 1 / 16, 0.5, tone(60));
        add(k / 8, 1 / 16, 0.25, tone(120));
        add(k / 8, 1 / 16, 0.3, () => random() * 2 - 1);
      }
    } else {
      const notes = [262, 330, 392, 523, 440, 349, 294, 330];
      for (let k = 0; k * 0.4 < seconds; k += 1) {
        const hz = notes[k % notes.length];
        add(k * 0.4, 1.2, 0.22, (t) => Math.exp(-3 * t) * (Math.sin(t * hz * Math.PI * 2) + 0.4 * Math.sin(t * hz * 4 * Math.PI)));
      }
    }
    return out.map((value) => Math.max(-1, Math.min(1, value)));
  }

  const heard = (back) => signal[Math.floor((clock - heldAt) / 1000 * RATE) - back] ?? 0;

  function fft(re, im) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i += 1) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) [re[i], re[j]] = [re[j], re[i]];
    }
    for (let size = 2; size <= n; size <<= 1) {
      const half = size / 2;
      for (let k = 0; k < half; k += 1) {
        const wr = Math.cos(-2 * Math.PI * k / size);
        const wi = Math.sin(-2 * Math.PI * k / size);
        for (let i = k; i < n; i += size) {
          const xr = re[i + half] * wr - im[i + half] * wi;
          const xi = re[i + half] * wi + im[i + half] * wr;
          re[i + half] = re[i] - xr;
          im[i + half] = im[i] - xi;
          re[i] += xr;
          im[i] += xi;
        }
      }
    }
  }

  const spectra = new WeakMap();
  /** A node's spectrum as the Web Audio specification has it: a Blackman window, smoothed over time. */
  function spectrum(node) {
    const size = node.fftSize;
    let state = spectra.get(node);
    if (!state || state.values.length !== size / 2) spectra.set(node, state = { values: new Float64Array(size / 2), at: -1 });
    if (state.at === clock) return state.values;
    state.at = clock;
    const re = new Float64Array(size);
    const im = new Float64Array(size);
    for (let i = 0; i < size; i += 1) {
      const turn = 2 * Math.PI * i / size;
      re[i] = heard(size - i) * (0.42 - 0.5 * Math.cos(turn) + 0.08 * Math.cos(2 * turn));
    }
    fft(re, im);
    const kept = node.smoothingTimeConstant;
    for (let k = 0; k < size / 2; k += 1) state.values[k] = kept * state.values[k] + (1 - kept) * Math.hypot(re[k], im[k]) / size;
    return state.values;
  }

  const decibels = (value) => 20 * Math.log10(value || 1e-12);
  const readings = {
    getFloatTimeDomainData: (node, out) => out.forEach((_, i) => { out[i] = heard(out.length - i); }),
    getByteTimeDomainData: (node, out) => out.forEach((_, i) => { out[i] = Math.max(0, Math.min(255, Math.floor(128 * (1 + heard(out.length - i))))); }),
    getFloatFrequencyData: (node, out) => { const values = spectrum(node); out.forEach((_, k) => { out[k] = decibels(values[k]); }); },
    getByteFrequencyData: (node, out) => {
      const values = spectrum(node);
      const range = node.maxDecibels - node.minDecibels;
      out.forEach((_, k) => { out[k] = Math.max(0, Math.min(255, Math.floor(255 * (decibels(values[k]) - node.minDecibels) / range))); });
    }
  };
  for (const [name, read] of Object.entries(readings)) {
    const own = AnalyserNode.prototype[name];
    AnalyserNode.prototype[name] = function (out) {
      if (clock === null) own.call(this, out);
      else read(this, out);
    };
  }

  // --- The picture ----------------------------------------------------------------------------

  const small = document.createElement("canvas");
  small.width = WIDTH;
  small.height = HEIGHT;
  const context = small.getContext("2d", { willReadFrequently: true });
  const linear = Float32Array.from({ length: 256 }, (_, i) => (i <= 10 ? i / 255 / 12.92 : ((i / 255 + 0.055) / 1.055) ** 2.4));

  /** The luminance of every field of the panel's picture, as it is composed right now. */
  function fields(panel) {
    const box = panel.getBoundingClientRect();
    context.globalAlpha = 1;
    context.fillStyle = "#000";
    context.fillRect(0, 0, WIDTH, HEIGHT);
    for (const canvas of panel.querySelectorAll("canvas")) {
      const style = getComputedStyle(canvas);
      if (!canvas.width || style.display === "none" || style.visibility === "hidden" || canvas.closest("[hidden]")) continue;
      let alpha = 1;
      for (let at = canvas; at && at !== panel; at = at.parentElement) alpha *= Number(getComputedStyle(at).opacity);
      const rect = canvas.getBoundingClientRect();
      context.globalAlpha = alpha;
      context.drawImage(canvas, (rect.left - box.left) / box.width * WIDTH, (rect.top - box.top) / box.height * HEIGHT, rect.width / box.width * WIDTH, rect.height / box.height * HEIGHT);
    }
    const { data } = context.getImageData(0, 0, WIDTH, HEIGHT);
    const found = new Float32Array(ACROSS * DOWN);
    for (let y = 0; y < HEIGHT; y += 1) {
      for (let x = 0; x < WIDTH; x += 1) {
        const at = (y * WIDTH + x) * 4;
        found[Math.floor(y / 10) * ACROSS + Math.floor(x / 10)] += (0.2126 * linear[data[at]] + 0.7152 * linear[data[at + 1]] + 0.0722 * linear[data[at + 2]]) / 100;
      }
    }
    return found;
  }

  /** The changes of one field that make half a flash each. */
  class Field {
    low = Infinity;
    high = -Infinity;
    direction = 0;
    changes = [];

    see(value, time) {
      this.low = Math.min(this.low, value);
      this.high = Math.max(this.high, value);
      const up = this.direction <= 0 && value - this.low >= 0.1 && this.low < 0.8;
      if (!up && !(this.direction >= 0 && this.high - value >= 0.1 && value < 0.8)) return;
      this.changes.push(time);
      this.direction = up ? 1 : -1;
      this.low = this.high = value;
    }

    flashesFrom(time) {
      return this.changes.filter((at) => at >= time && at < time + 1).length / 2;
    }
  }

  const pause = () => new Promise((resolve) => setTimeout(resolve));

  window.flashMeter = {
    /** The playing track's cover: a bright picture with dark letters. */
    cover() {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 600;
      const paint = canvas.getContext("2d");
      const colours = paint.createLinearGradient(0, 0, 600, 600);
      for (const [at, colour] of [[0, "#fff"], [0.5, "#fd4"], [1, "#e35"]]) colours.addColorStop(at, colour);
      paint.fillStyle = colours;
      paint.fillRect(0, 0, 600, 600);
      paint.fillStyle = "#111";
      paint.font = "bold 160px sans-serif";
      paint.fillText("ABBA", 60, 330);
      // Where the visualizers look for it (visualizations/track.ts).
      document.querySelector(".audio-dock__artwork-image").src = canvas.toDataURL("image/png");
    },
    /** Takes over the clock and the sound: `kind` is house (128 beats a minute), gate (a bass cut eight times a second) or piano. */
    hold(kind, seconds) {
      signal = makeSignal(kind, seconds + 1);
      heldAt = clock = real.now();
    },
    /** `seconds` of the held clock, a frame every `step`; what the panel showed in them, unless `quiet`. */
    async run(seconds, quiet = false, step = 1 / 60) {
      const panel = document.querySelector(".visualizer-panel");
      const each = Array.from({ length: ACROSS * DOWN }, () => new Field());
      const whole = new Field();
      let light = 0;
      const frames = Math.round(seconds / step);
      for (let frame = 0; frame < frames; frame += 1) {
        clock += step * 1000;
        const due = [...waiting.values()];
        waiting.clear();
        for (const callback of due) callback(clock);
        if (!quiet) {
          const found = fields(panel);
          const mean = found.reduce((sum, value) => sum + value, 0) / found.length;
          found.forEach((value, index) => each[index].see(value, frame * step));
          whole.see(mean, frame * step);
          light += mean / frames;
        }
        if (frame % 6 === 0) await pause();
      }
      let share = 0;
      let worst = 0;
      let all = 0;
      for (let from = 0; from <= Math.max(0, seconds - 1); from += 0.1) {
        const counts = each.map((field) => field.flashesFrom(from));
        share = Math.max(share, counts.filter((count) => count > 3).length / counts.length);
        worst = Math.max(worst, ...counts);
        all = Math.max(all, whole.flashesFrom(from));
      }
      return { share, worst, whole: all, light };
    }
  };
})();
