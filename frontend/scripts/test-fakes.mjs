/**
 * A page for `npm test`: as much of a browser as the visualizers use. Its clock moves only when the
 * test moves it, so no test depends on how fast the computer is. Import it before the code under test.
 */
import { setMaxListeners } from "node:events";

import { FakeTab } from "./test-history.mjs";

const turn = setImmediate;

/** Lets everything already promised happen; `turns` for what is still being imported. */
export async function settled(turns = 3) {
  for (let index = 0; index < turns; index += 1) await new Promise((resolve) => turn(resolve));
}

// ---- the clock

class Clock {
  now = 1000;
  #timers = new Map();
  #frames = new Map();
  #next = 1;

  later(run, ms = 0, every = 0) {
    this.#timers.set(this.#next, { at: this.now + Math.max(0, Number(ms) || 0), run, every });
    return this.#next++;
  }

  cancel(id) {
    this.#timers.delete(id);
  }

  onFrame(run) {
    this.#frames.set(this.#next, run);
    return this.#next++;
  }

  cancelFrame(id) {
    this.#frames.delete(id);
  }

  /** Moves the clock by `ms`: the timers due go off in order, then the frame is drawn. */
  async step(ms) {
    const until = this.now + ms;
    for (;;) {
      const due = [...this.#timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      const [id, timer] = due;
      this.now = Math.max(this.now, timer.at);
      if (timer.every) timer.at += timer.every;
      else this.#timers.delete(id);
      timer.run();
      await settled(1);
    }
    this.now = until;
    const frames = [...this.#frames.values()];
    this.#frames.clear();
    for (const run of frames) run(this.now);
    await settled(1);
  }

  /** `ms` of the page's life, a frame every `frame` ms. */
  async pass(ms, frame = 1000 / 60) {
    for (let left = ms; left > 0.001; left -= frame) await this.step(Math.min(frame, left));
  }
}

export const clock = new Clock();

// ---- the document

class ClassList {
  #element;
  constructor(element) { this.#element = element; }
  get #names() { return this.#element.className.split(/\s+/).filter(Boolean); }
  contains(name) { return this.#names.includes(name); }
  add(...names) { this.#element.className = [...new Set([...this.#names, ...names])].join(" "); }
  remove(...names) { this.#element.className = this.#names.filter((name) => !names.includes(name)).join(" "); }
  toggle(name, on = !this.contains(name)) {
    if (on) this.add(name);
    else this.remove(name);
    return on;
  }
}

export class FakeNode extends EventTarget {
  children = [];
  parentElement = null;
  className = "";
  classList = new ClassList(this);
  dataset = {};
  hidden = false;
  clientWidth = 0;
  clientHeight = 0;
  style = { setProperty(name, value) { this[name] = value; }, removeProperty(name) { delete this[name]; } };
  #attributes = new Map();
  #text = "";
  #value;

  constructor(tag = "div") {
    super();
    this.tagName = tag.toUpperCase();
  }

  get textContent() { return this.children.length ? this.children.map((child) => child.textContent).join("") : this.#text; }
  set textContent(text) {
    this.replaceChildren();
    this.#text = String(text ?? "");
  }

  /** What a field holds: put in later, or given with it; for a list, its chosen option. */
  get value() {
    const chosen = this.tagName === "SELECT" ? this.children.find((option) => option.hasAttribute("selected")) ?? this.children[0] : null;
    return this.#value ?? chosen?.value ?? this.getAttribute("value") ?? "";
  }
  set value(value) { this.#value = value; }

  append(...nodes) {
    for (const node of nodes) {
      const child = node instanceof FakeNode ? node : Object.assign(new FakeNode("#text"), { textContent: String(node) });
      child.remove();
      child.parentElement = this;
      this.children.push(child);
    }
  }

  appendChild(node) {
    this.append(node);
    return node;
  }

  after(...nodes) {
    const siblings = this.parentElement?.children;
    for (const node of nodes) {
      node.remove();
      node.parentElement = this.parentElement;
      siblings?.splice(siblings.indexOf(this) + 1, 0, node);
    }
  }

  remove() {
    const siblings = this.parentElement?.children;
    if (siblings) siblings.splice(siblings.indexOf(this), 1);
    this.parentElement = null;
  }

  replaceChildren(...nodes) {
    for (const child of [...this.children]) child.remove();
    this.append(...nodes);
  }

  get isConnected() { return Boolean(this.parentElement); }
  get firstElementChild() { return this.children[0] ?? null; }
  contains(node) { return node === this || this.children.some((child) => child.contains(node)); }
  matches(selector) {
    return selector.split(",").some((each) => {
      const [, tag, names] = /^((?:[a-z][a-z\d]*)?)((?:\.[\w-]+)*)$/i.exec(each.trim()) ?? [];
      return names !== undefined && (!tag || tag.toUpperCase() === this.tagName) && names.split(".").filter(Boolean).every((name) => this.classList.contains(name));
    });
  }
  closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) ?? null; }
  querySelectorAll(selector) { return this.children.flatMap((child) => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
  setAttribute(name, value) { this.#attributes.set(name, String(value)); }
  getAttribute(name) { return this.#attributes.get(name) ?? null; }
  hasAttribute(name) { return this.#attributes.has(name); }
  removeAttribute(name) { this.#attributes.delete(name); }
  getBoundingClientRect() { return { left: 0, top: 0, width: this.clientWidth, height: this.clientHeight }; }
  focus() {}
  blur() {}
  click() { this.dispatchEvent(new Event("click")); }
}

// ---- the graphics card

/** What the graphics card does, for every context of the page: `refuse(source)` a shader, `slow(source)` its compiling; `contexts` says which there are, `missing` which extensions there are not, and with `uniforms` a program lists those its text declares and uses. */
export const card = { refuse: () => false, slow: () => false, contexts: ["2d", "webgl", "webgl2"], brightness: 200, missing: [], uniforms: false };

const KNOWN = {
  NO_ERROR: 0, ZERO: 0, ONE: 1, FALSE: 0, TRUE: 1, NONE: 0, POINTS: 0, LINES: 1, LINE_LOOP: 2, LINE_STRIP: 3, TRIANGLES: 4,
  TRIANGLE_STRIP: 5, TRIANGLE_FAN: 6, FRAMEBUFFER_COMPLETE: 0x8cd5, TEXTURE0: 0x84c0, COMPLETION_STATUS_KHR: 0x91b1
};
const activeUniforms = (program) => (!card.uniforms ? [] : program.uniforms ??= Array.from((program.source ?? "").matchAll(/^\s*uniform\s+(?:(?:low|medium|high)p\s+)?(\w+)\s+(\w+)\s*(\[[^\]]*\])?\s*;/gm))
  .filter(([, , name], at, all) => all.findIndex((other) => other[2] === name) === at && program.source.match(new RegExp(`\\b${name}\\b`, "g")).length > 1)
  .map(([, type, name, array]) => ({
    name: array ? `${name}[0]` : name, size: array ? Number.parseInt(array.slice(1), 10) || 1 : 1,
    type: constant(type.replace(/^i?sampler/, "SAMPLER_").replace(/^vec/, "FLOAT_VEC").replace(/^ivec/, "INT_VEC").replace(/^mat/, "FLOAT_MAT").toUpperCase())
  })));

let nextConstant = 0x10000;
const constant = (name) => (KNOWN[name] ??= /^TEXTURE\d+$/.test(name) ? KNOWN.TEXTURE0 + Number(name.slice(7)) : nextConstant++);
const isConstant = (name) => typeof name === "string" && /^[A-Z][A-Z0-9_]*$/.test(name);

/** A WebGL context that draws nothing: it counts what is alive (`live`) and drawn (`draws`), keeps the numbers shaders were given last (`numbers`), and can be taken away (`lose`). */
export function fakeGl(canvas) {
  const live = new Map();
  const state = { live, draws: 0, uploads: 0, lost: false, bound: new Map(), numbers: new Map() };
  const make = (kind) => () => {
    if (state.lost) return null;
    const object = kind === "Texture" ? Object.assign(new WebGLTexture(), { kind }) : { kind };
    live.set(object, kind);
    return object;
  };
  const known = {
    canvas,
    state,
    isContextLost: () => state.lost,
    getExtension: (name) => (state.lost || card.missing.includes(name) ? null : name === "WEBGL_lose_context" ? { loseContext: () => loseCard(canvas), restoreContext() {} } : extension(state)),
    createShader: (type) => (state.lost ? null : { kind: "Shader", type, source: "" }),
    shaderSource: (shader, source) => { if (shader) shader.source = source; },
    attachShader: (program, shader) => { if (program && shader) program.source = `${program.source ?? ""}\n${shader.source}`; },
    getShaderParameter: (shader) => (state.lost ? null : !card.refuse(shader.source)),
    getProgramParameter: (program, what) => (state.lost ? null
      : what === constant("COMPLETION_STATUS_KHR") ? !card.slow(program.source ?? "")
        : what === constant("LINK_STATUS") ? !card.refuse(program.source ?? "")
          : what === constant("ACTIVE_UNIFORMS") ? activeUniforms(program).length : 0),
    getShaderInfoLog: () => (state.lost ? null : "refused"),
    getProgramInfoLog: () => (state.lost ? null : "refused"),
    getUniformLocation: (program, name) => (state.lost ? null : { name }),
    uniform1f: (location, value) => { if (location) state.numbers.set(location.name, value); },
    getAttribLocation: () => (state.lost ? -1 : 0),
    getActiveUniform: (program, index) => activeUniforms(program)[index] ?? null,
    getActiveAttrib: () => null,
    getSupportedExtensions: () => [],
    getContextAttributes: () => ({ alpha: false }),
    getError: () => 0,
    getShaderPrecisionFormat: () => (state.lost ? null : { precision: 23, rangeMin: 127, rangeMax: 127 }),
    checkFramebufferStatus: () => constant("FRAMEBUFFER_COMPLETE"),
    getParameter: (what) => (state.lost ? null : what === constant("ALIASED_POINT_SIZE_RANGE") ? new Float32Array([1, 256])
      : what === constant("VIEWPORT") ? [0, 0, canvas.width, canvas.height] : what === constant("VERSION") ? "WebGL 2.0" : 16),
    readPixels: (x, y, width, height, format, type, out) => { out?.fill?.(card.brightness); },
    bindTexture: (target, texture) => { state.bound.set(target, texture); },
    texImage2D: () => { state.uploads += 1; },
    drawArrays: () => { state.draws += 1; },
    drawElements: () => { state.draws += 1; },
    drawArraysInstanced: () => { state.draws += 1; },
    drawElementsInstanced: () => { state.draws += 1; }
  };
  return new Proxy(known, {
    get(target, name) {
      if (name in target) return target[name];
      if (name === "drawingBufferWidth") return canvas.width;
      if (name === "drawingBufferHeight") return canvas.height;
      if (isConstant(name)) return constant(name);
      if (typeof name !== "string" || name === "then") return undefined;
      if (name.startsWith("create")) return make(name.slice(6));
      if (name.startsWith("delete")) return (object) => { live.delete(object); };
      return () => undefined;
    }
  });
}

const extension = (state) => new Proxy({}, {
  get: (_, name) => (isConstant(name) ? constant(name) : typeof name !== "string" || name === "then" ? undefined : () => {
    if (name.startsWith("draw")) state.draws += 1;
    return name.startsWith("create") ? {} : undefined;
  })
});

/** The driver starts again: the canvas's context is gone, and its page is told. */
export function loseCard(canvas) {
  if (!canvas.gl || canvas.gl.state.lost) return;
  canvas.gl.state.lost = true;
  canvas.dispatchEvent(new Event("webglcontextlost", { cancelable: true }));
}

const pixels = (width, height) => ({ width, height, data: new Uint8ClampedArray(width * height * 4).fill(card.brightness) });
const fake2d = (canvas) => new Proxy({
  canvas,
  getImageData: (x, y, width, height) => pixels(width, height),
  createImageData: (width, height) => pixels(typeof width === "number" ? width : width.width, height ?? width.height),
  measureText: (text) => ({ width: String(text).length * 8, actualBoundingBoxAscent: 10, actualBoundingBoxDescent: 3, fontBoundingBoxAscent: 12, fontBoundingBoxDescent: 4 }),
  createLinearGradient: () => ({ addColorStop() {} }),
  createRadialGradient: () => ({ addColorStop() {} }),
  createConicGradient: () => ({ addColorStop() {} })
}, { get: (target, name) => (name in target || typeof name !== "string" ? target[name] : () => undefined) });

export class FakeCanvas extends FakeNode {
  width = 300;
  height = 150;
  gl = null;
  #flat = null;

  constructor() {
    super("canvas");
    canvases.push(this);
  }

  getContext(kind) {
    if (!card.contexts.includes(kind)) return null;
    if (kind === "2d") return (this.#flat ??= fake2d(this));
    return (this.gl ??= fakeGl(this));
  }
}

/** Every canvas the page has made. */
export const canvases = [];

// ---- the network

/** What the page asks for: `files` by address (anything JSON, or an Error); without a connection, or an address nobody has, the request fails. */
export const network = {
  files: new Map(),
  asked: [],
  online: true,
  /** Milliseconds an answer takes; Infinity never comes. */
  delay: () => 0
};

async function fakeFetch(address, { signal } = {}) {
  const url = String(address);
  network.asked.push(url);
  const wait = network.delay(url);
  if (wait) {
    await new Promise((resolve, reject) => {
      if (Number.isFinite(wait)) clock.later(resolve, wait);
      signal?.addEventListener("abort", () => reject(signal.reason));
    });
  }
  if (!network.online) throw new TypeError("Failed to fetch");
  const body = network.files.get(url);
  if (body instanceof Error) throw body;
  const ok = body !== undefined;
  return { ok, status: ok ? 200 : 404, json: async () => structuredClone(body), blob: async () => ({ size: 1 }), text: async () => String(body) };
}

/** The network goes away, or comes back and says so. */
export function setOnline(on) {
  network.online = on;
  if (on) window.dispatchEvent(new Event("online"));
}

// ---- the sound

/** An analyser that hears a steady tone; `connected` counts what still listens to it. */
export function fakeAnalyser(sampleRate = 48_000) {
  const node = () => ({
    context, fftSize: 2048, smoothingTimeConstant: 0.8, minDecibels: -100, maxDecibels: -30, connected: 0,
    channelCount: 2, gain: { value: 1 },
    get frequencyBinCount() { return this.fftSize / 2; },
    connect(target) { this.connected += 1; return target; },
    disconnect() { this.connected = Math.max(0, this.connected - 1); },
    getByteTimeDomainData: (out) => { for (let index = 0; index < out.length; index += 1) out[index] = 128 + 90 * Math.sin((clock.now + index) / 9); },
    getByteFrequencyData: (out) => { for (let index = 0; index < out.length; index += 1) out[index] = Math.max(0, 220 - index); },
    getFloatTimeDomainData: (out) => { for (let index = 0; index < out.length; index += 1) out[index] = 0.7 * Math.sin((clock.now + index) / 9); },
    getFloatFrequencyData: (out) => { for (let index = 0; index < out.length; index += 1) out[index] = -20 - index / 10; }
  });
  const context = {
    sampleRate,
    get currentTime() { return clock.now / 1000; },
    createAnalyser: node, createGain: node, createChannelSplitter: node, createChannelMerger: node, createScriptProcessor: node
  };
  return node();
}

/** The notes `music` plays: a bass note an eighth, a melody note a beat, a chord eight beats. */
export const TUNE = { bass: [55, 55, 110, 55, 65.4, 65.4, 130.8, 49], lead: [440, 523.25, 659.25, 587.33], chord: [[220, 261.63, 329.63], [174.61, 220, 261.63]] };

const noteAt = (notes, step) => notes[Math.floor(step) % notes.length];
const hiss = (index) => {
  const mixed = Math.imul(index ^ 0x9e3779b9, 0x85ebca6b);
  return (Math.imul(mixed ^ (mixed >>> 13), 0xc2b2ae35) >>> 0) / 2 ** 31 - 1;
};
const sine = (frequency, time) => Math.sin(2 * Math.PI * frequency * time);
/** Each instrument at sample `index`, `time` seconds into the music, the beat `beat` seconds long. */
const PLAYERS = {
  kick: (index, time, beat) => sine(1, 45 * (time % beat) + 4 * (1 - Math.exp(-(time % beat) * 18))) * Math.exp(-(time % beat) * 14) * 0.8,
  snare: (index, time, beat) => (Math.floor(time / beat) % 2 ? (hiss(index) + sine(190, time % beat)) * 0.4 * Math.exp(-(time % beat) * 22) : 0),
  hats: (index, time, beat) => (Math.floor((time / beat) * 2) % 2 ? Math.sin(time * 129_600) * Math.sin(time * 62_880) * Math.exp(-(time % (beat / 2)) * 60) * 0.25 : 0),
  bass: (index, time, beat) => sine(noteAt(TUNE.bass, (time / beat) * 2), time) * 0.3 * (0.6 + 0.4 * Math.exp(-(time % (beat / 2)) * 6)),
  lead: (index, time, beat) => {
    const [note, since] = [noteAt(TUNE.lead, time / beat), time % beat];
    return (sine(note, since) + 0.4 * sine(note * 2, since)) * Math.exp(-since * 4) * Math.min(1, since * 300) * 0.35;
  },
  chord: (index, time, beat) => noteAt(TUNE.chord, time / beat / 8).reduce((sum, note) => sum + sine(note, time) + 0.3 * sine(note * 2, time), 0) * 0.1
};

/** `seconds` of a band at `bpm`, the same in every run: kicks on the beats, a snare on every other, hats between; silence from `until` on. */
export function music(seconds, bpm, { parts = ["kick", "hats", "bass"], until = Infinity, rate = 48_000 } = {}) {
  const left = new Float32Array(Math.round(seconds * rate));
  const right = new Float32Array(left.length);
  for (let index = 0; index < Math.min(left.length, until * rate); index += 1) {
    for (const part of parts) {
      const value = PLAYERS[part](index, index / rate, 60 / bpm);
      left[index] += value;
      right[index] += part === "hats" ? value * 0.6 : value;
    }
  }
  return { left, right };
}

/** What VoltViz's audio engine gives a visualization for a frame (voltviz/audio/types.ts): the same tone, a beat every half a second. */
export function voltvizFrame(more = {}) {
  const hear = (method) => (options) => {
    const node = Object.assign(fakeAnalyser(), { fftSize: options?.fftSize ?? 2048 });
    const out = method === "getByteFrequencyData" ? new Uint8Array(node.frequencyBinCount)
      : method === "getByteTimeDomainData" ? new Uint8Array(node.fftSize) : new Float32Array(node.fftSize);
    node[method](out);
    return out;
  };
  const channel = hear("getFloatTimeDomainData");
  const phase = (clock.now % 500) / 500;
  const onset = { hit: phase < 1 / 30, since: phase / 2, envelope: 1 - phase, strength: 1 };
  return {
    time: clock.now / 1000, dt: 1 / 60, sampleRate: 48_000,
    spectrum: hear("getByteFrequencyData"), waveform: hear("getByteTimeDomainData"), waveformFloat: channel,
    stereo: () => ({ left: channel(), right: channel() }),
    bands: { sub: 0.6, bass: 0.7, lowMid: 0.5, mid: 0.4, highMid: 0.3, treble: 0.2 },
    level: { rms: 0.3, peak: 0.7 },
    beat: {
      isBeat: phase < 1 / 30, count: Math.floor(clock.now / 500), barBeat: Math.floor(clock.now / 500) % 4, barKnown: false, downbeat: false,
      bpm: 120, tempo: 120, divisor: 1, confidence: 0.9, strength: 1, accent: 0, phase, sinceBeat: phase / 2, period: 0.5
    },
    onsets: { kick: onset, snare: onset, hat: onset },
    silent: false, style: "auto", gain: 1, autoGain: false,
    analysis: {},
    engine: { host: "worklet", neural: "off", neuralMs: 0, latency: 0, history: { phase: new Float32Array(256), kick: new Float32Array(256), threshold: new Float32Array(256), beats: new Uint8Array(256) } },
    ...more
  };
}

// ---- the system

const reducedMotion = Object.assign(new EventTarget(), { matches: false });

/** The system asks for less motion, or no longer does, and the page is told. */
export function askForCalm(on) {
  reducedMotion.matches = on;
  reducedMotion.dispatchEvent(new Event("change"));
}

// ---- the window

/** What the browser remembers. */
export const storage = new Map();

const page = new EventTarget();
setMaxListeners(0, page, reducedMotion);
Object.assign(globalThis, {
  window: globalThis,
  addEventListener: page.addEventListener.bind(page),
  removeEventListener: page.removeEventListener.bind(page),
  dispatchEvent: page.dispatchEvent.bind(page),
  Node: FakeNode,
  Element: FakeNode,
  HTMLElement: FakeNode,
  HTMLCanvasElement: FakeCanvas,
  HTMLSelectElement: class extends FakeNode {},
  HTMLInputElement: class extends FakeNode {},
  HTMLMediaElement: class extends FakeNode { static HAVE_CURRENT_DATA = 2; },
  WebGLTexture: class {},
  WebGL2RenderingContext: new Proxy({}, { get: (_, name) => (isConstant(name) ? constant(name) : undefined) }),
  ImageData: class {
    constructor(width, height) { Object.assign(this, { width, height, data: new Uint8ClampedArray(width * height * 4) }); }
  },
  Image: class extends FakeNode {
    width = 32; height = 32; naturalWidth = 32; naturalHeight = 32;
    async decode() {}
    set src(url) {
      this.address = url;
      queueMicrotask(() => (network.online ? this.onload?.(new Event("load")) : this.onerror?.(new Event("error"))));
    }
    get src() { return this.address; }
  },
  createImageBitmap: async () => ({ width: 8, height: 8, close() {} }),
  Path2D: class { addPath() {} arc() {} bezierCurveTo() {} closePath() {} lineTo() {} moveTo() {} quadraticCurveTo() {} rect() {} },
  localStorage: {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => { storage.set(key, String(value)); },
    removeItem: (key) => { storage.delete(key); },
    key: (index) => [...storage.keys()][index] ?? null,
    get length() { return storage.size; }
  },
  document: Object.assign(new EventTarget(), {
    hidden: false,
    documentElement: Object.assign(new FakeNode("html"), { lang: "pl" }),
    body: new FakeNode("body"),
    fullscreenElement: null,
    activeElement: null,
    fonts: { ready: Promise.resolve(), load: async () => [] },
    createElement: (tag) => (tag === "canvas" ? new FakeCanvas() : new FakeNode(tag)),
    createElementNS: (_, tag) => document.createElement(tag),
    createTextNode: (text) => Object.assign(Object.defineProperty(new FakeNode("#text"), "data", {
      get() { return this.textContent; }, set(next) { this.textContent = next; }
    }), { textContent: text }),
    querySelector: () => null
  }),
  location: new URL("http://media.test/"),
  /** No stylesheet, so nothing takes any time. */
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  history: new FakeTab().history,
  devicePixelRatio: 1,
  isSecureContext: true,
  matchMedia: (query) => (query.includes("reduced-motion") ? reducedMotion : Object.assign(new EventTarget(), { matches: false, media: query })),
  fetch: fakeFetch,
  setTimeout: (run, ms) => clock.later(run, ms),
  clearTimeout: (id) => clock.cancel(id),
  setInterval: (run, ms) => clock.later(run, ms, Math.max(1, ms)),
  clearInterval: (id) => clock.cancel(id),
  requestAnimationFrame: (run) => clock.onFrame(run),
  cancelAnimationFrame: (id) => clock.cancelFrame(id)
});
Object.defineProperty(globalThis, "navigator", { value: { onLine: true, language: "pl" }, configurable: true });
performance.now = () => clock.now;
Date.now = () => 1_800_000_000_000 + clock.now;
AbortSignal.timeout = (ms) => {
  const late = new AbortController();
  clock.later(() => late.abort(new DOMException("The operation timed out.", "TimeoutError")), ms);
  return late.signal;
};

/** The same "random" numbers in every run. */
let dice = 1;
Math.random = () => {
  dice = (Math.imul(dice, 1664525) + 1013904223) >>> 0;
  return dice / 2 ** 32;
};

/** What the code warned about; a test may look, and the output stays readable. */
export const warnings = [];
console.warn = (...parts) => { warnings.push(parts.map(String).join(" ")); };

/** The browser as on a first visit. */
export function forget() {
  dice = 1;
  storage.clear();
  warnings.length = 0;
  canvases.length = 0;
  network.asked.length = 0;
  network.online = true;
  network.delay = () => 0;
  if (reducedMotion.matches) askForCalm(false);
  Object.assign(card, { refuse: () => false, slow: () => false, contexts: ["2d", "webgl", "webgl2"], brightness: 200, missing: [], uniforms: false });
}

/** Draws `renderer` for `ms` of the page's life, a frame every `frame` ms; the presets it named on the way, in order. */
export async function play(renderer, ms, frame = 1000 / 60) {
  const seen = [];
  for (let left = ms; left > 0.001; left -= frame) {
    await clock.step(Math.min(frame, left));
    renderer.render(clock.now);
    await settled(1);
    const now = renderer.current();
    if (now && now !== seen.at(-1)) seen.push(now);
  }
  return seen;
}
