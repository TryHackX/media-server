/**
 * An audio element for plain Node, with the order of events the HTML specification gives a media
 * element: `pause` before `ended`, a `load()` that drops the events still queued, an error that
 * stays until the next `load()`. Nothing is heard and no time passes by itself: `playTo()` and
 * `finish()` are the clock.
 */
export class FakeAudio extends EventTarget {
  static HAVE_METADATA = 1;
  /** What an address leads to: `{ duration }`, or `{ error: code }`; with `stands` nothing of it can be heard. */
  static files = new Map();
  /** The kinds of file this browser says it does not know. */
  static foreign = new Set();
  static clock = null;

  #tasks = [];
  #flushing = false;
  #pending = [];
  paused = true;
  ended = false;
  error = null;
  readyState = 0;
  duration = NaN;
  seeking = false;
  playbackRate = 1;
  preload = "auto";
  volume = 1;
  muted = false;
  currentSrc = "";
  address = "";
  loaded = [];
  jumps = [];
  slow = false;
  #time = 0;
  #since = 0;
  #stands = false;

  get currentTime() {
    const runs = FakeAudio.clock !== null && !this.paused && !this.ended && !this.seeking && !this.#stands && this.readyState >= 3;
    return runs ? Math.min(this.duration, this.#time + (FakeAudio.clock() - this.#since) / 1000) : this.#time;
  }
  set currentTime(value) {
    this.#at(value);
    this.ended = false;
    this.jumps.push(value);
    this.seeking = this.slow;
    if (this.slow) this.#queue("seeking");
    else this.#queue("seeking", "timeupdate", "seeked");
  }

  #at(second) {
    this.#time = second;
    this.#since = FakeAudio.clock?.() ?? 0;
  }

  stand() {
    this.#at(this.currentTime);
    this.#stands = true;
  }

  go() {
    this.#at(this.#time);
    this.#stands = false;
  }

  land() {
    this.#at(this.#time);
    this.seeking = false;
    this.#queue("timeupdate", "seeked");
  }

  canPlayType(kind) { return FakeAudio.foreign.has(kind) ? "" : "maybe"; }

  get src() { return this.currentSrc; }
  set src(value) {
    this.address = value;
    this.currentSrc = value.split("?")[0];
  }

  get buffered() { return { length: this.loaded.length, start: (at) => this.loaded[at][0], end: (at) => this.loaded[at][1] }; }

  removeAttribute() { this.src = ""; }

  load() {
    this.#tasks = [];
    this.#settle(new DOMException("The play() request was interrupted by a new load request.", "AbortError"));
    this.paused = true;
    this.ended = false;
    this.error = null;
    this.readyState = 0;
    this.duration = NaN;
    this.#at(0);
    this.loaded = [];
    const file = FakeAudio.files.get(this.currentSrc);
    this.#stands = file?.stands === true;
    if (this.currentSrc === "") return;
    this.#queue("emptied", "loadstart", () => {
      if (!file || file.error) {
        this.#fail(file?.error ?? 4);
        return;
      }
      this.duration = file.duration;
      this.readyState = 4;
      this.#queue("durationchange", "loadedmetadata", "loadeddata", "canplay");
    });
  }

  play() {
    if (this.error?.code === 4) return Promise.reject(new DOMException("no supported source", "NotSupportedError"));
    if (this.blocked) return Promise.reject(new DOMException("play() needs a gesture", "NotAllowedError"));
    if (this.ended) this.#at(0);
    this.ended = false;
    const promise = new Promise((resolve, reject) => this.#pending.push({ resolve, reject }));
    if (this.paused) {
      this.#at(this.#time);
      this.paused = false;
      this.#queue("play", this.readyState >= 3 ? "playing" : "waiting");
    }
    if (this.readyState >= 3) this.#queue(() => this.#settle(null));
    return promise;
  }

  pause() {
    if (this.paused) return;
    this.#at(this.currentTime);
    this.paused = true;
    this.#queue("timeupdate", "pause");
    this.#settle(new DOMException("The play() request was interrupted by a call to pause().", "AbortError"));
  }

  /** Playback reaches this second. */
  playTo(seconds) {
    this.#at(seconds);
    this.#queue("timeupdate");
  }

  /** The track is over. */
  finish() {
    this.#at(this.duration);
    this.ended = true;
    this.paused = true;
    this.#queue("timeupdate", "pause", "ended");
  }

  /** The stream dies while it plays, as Chrome reports it: the error, then a pause nobody asked for. */
  breakOff(code) {
    this.#fail(code);
    if (!this.paused) {
      this.#at(this.currentTime);
      this.paused = true;
      this.#queue("pause");
    }
  }

  #fail(code) {
    this.error = { code };
    this.#settle(new DOMException("failed", "NotSupportedError"));
    this.#queue("error");
  }

  #settle(error) {
    for (const { resolve, reject } of this.#pending.splice(0)) error ? reject(error) : resolve();
  }

  #queue(...steps) {
    this.#tasks.push(...steps);
    if (this.#flushing) return;
    this.#flushing = true;
    setImmediate(() => {
      this.#flushing = false;
      const step = this.#tasks.shift();
      if (step === undefined) return;
      if (typeof step === "function") step();
      else this.dispatchEvent(new Event(step));
      if (this.#tasks.length > 0) this.#queue();
    });
  }
}
