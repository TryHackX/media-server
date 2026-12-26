import { el } from "../dom";
import type { FilmControls } from "../film-keys";
import { formatClock } from "../format";
import { enterFullscreen, unlockOrientation } from "../fullscreen";
import { t } from "../i18n";
import { icon } from "../icons";
import { fineScrubLabel, fineScrubSpeed } from "../seek-gesture";
import { seekByKey } from "../seek-keys";
import type { MediaItem } from "../types";
import { compatibleInfoUrl } from "./addresses";
import { compatibleTrackLabel, subtitleNote, type CompatibleInfo } from "./tracks";

/** Where a remote control gets back to from the rest of the bar: with this button the arrows wind the film. */
export const FILM_BUTTON = ".viewer-controls .player-control--primary";
/** Dispatched on the video element when the stream for a new second did not come. */
export const SEEK_FAILED_EVENT = "media:compatible-seek-failed";

/** A film in compatibility mode, as its controls see it: every jump is a new stream, made by the viewer. */
export interface SteeredFilm {
  /** The second on screen, and the one a stream on its way is to start from (null when none is). */
  position(): number;
  goal(): number | null;
  /** Whether the viewer wants it to play; the element may still be silent while a stream is on its way. */
  wanted(): boolean;
  want(playing: boolean): void;
  /** A new stream is waiting to be asked for; a new stream is on its way. */
  expecting(): boolean;
  changing(): boolean;
  /** It stands still for good, with a word why. */
  stopped(): boolean;
  goTo(seconds: number, how: { delay?: number; fresh?: boolean }): void;
  /** From the beginning, and counted as another play. */
  beginAgain(): void;
  sound(): number;
  chooseSound(track: number): void;
  /** The subtitles' track; none below zero. */
  subtitles(): number;
  chooseSubtitles(track: number): void;
  /** By how many seconds the subtitles are moved: later above zero. */
  shift(): number;
  shiftSubtitles(seconds: number): void;
  setVolume(level: number): void;
  info(): CompatibleInfo | null;
  learn(info: CompatibleInfo): void;
  ask(address: (source: string) => string): Promise<Response>;
  ready(): void;
  /** What the keys and the system's own buttons do from now on. */
  steer(controls: Pick<FilmControls, "toggle" | "seekBy" | "seekTo">): void;
}

export function filmControls(film: SteeredFilm, item: MediaItem, video: HTMLVideoElement, stage: HTMLElement, signal: AbortSignal): HTMLElement {
  let duration = Math.max(0, (item.duration_ms ?? 0) / 1000);
  const play = el("button", { className: "player-control player-control--primary", attrs: { type: "button", "aria-label": t("Odtwórz") }, dataset: { navDown: ".viewer-controls__tracks-toggle" } }, icon("play"));
  const progress = el("input", {
    className: "viewer-controls__progress",
    attrs: { type: "range", min: "0", max: String(duration || 1), step: "0.01", value: String(film.position()), "aria-label": t("Pozycja filmu") }
  });
  const progressPreview = el("output", { className: "viewer-controls__seek-preview", text: formatClock(film.position()) });
  const progressWrap = el("div", { className: "viewer-controls__progress-wrap" }, progress, progressPreview);
  // ±10 s: a phone has no keyboard, and its bar is a film on a few hundred pixels.
  const back = el("button", {
    className: "player-control viewer-controls__skip viewer-controls__skip--back",
    attrs: { type: "button", "aria-label": t("10 s do tyłu"), title: t("10 s do tyłu") }
  }, icon("seek-back"));
  const forward = el("button", {
    className: "player-control viewer-controls__skip viewer-controls__skip--forward",
    attrs: { type: "button", "aria-label": t("10 s do przodu"), title: t("10 s do przodu") }
  }, icon("seek-forward"));
  // What a double tap on a side of the picture added up to ("+30 s").
  const skipFlash = el("div", { className: "viewer__skip-flash", attrs: { "aria-hidden": "true" } });
  stage.querySelector(".viewer__video-frame")?.append(skipFlash);
  const time = el("span", { className: "viewer-controls__time", text: `${formatClock(film.position())} / ${formatClock(duration)}` });
  let scrubbing = false;
  let requestedPosition: number | null = null;
  const volume = el("input", {
    className: "viewer-controls__volume",
    attrs: { type: "range", min: "0", max: "1", step: "0.01", value: String(video.volume), "aria-label": t("Głośność") }
  });
  const mute = el("button", { className: "player-control viewer-controls__mute", attrs: { type: "button", "aria-label": t("Wycisz film"), "aria-pressed": "false" } }, icon("volume"));
  const fullscreen = el("button", { className: "player-control viewer-controls__fullscreen", attrs: { type: "button", "aria-label": t("Pełny ekran"), title: t("Pełny ekran") } }, icon("fullscreen"));
  const tracks = el("div", { className: "viewer-controls__tracks" });
  // In full screen the two lists stand over the bar, behind a button of their own (styles/viewer.css).
  const tracksToggle = el("button", {
    className: "player-control viewer-controls__tracks-toggle",
    attrs: { type: "button", "aria-label": t("Napisy i dźwięk"), title: t("Napisy i dźwięk"), "aria-expanded": "false" },
    dataset: { navLeft: FILM_BUTTON }
  }, icon("filter"));
  const showTracks = (open: boolean): void => {
    stage.classList.toggle("is-tracks-open", open);
    tracksToggle.setAttribute("aria-expanded", String(open));
    revealControls();
  };
  tracksToggle.addEventListener("click", () => showTracks(!stage.classList.contains("is-tracks-open")));
  /** What the play button last showed. `timeupdate` runs this four times a second; the icon changes twice a film. */
  let painted: "play" | "pause" | "again" | null = null;
  const paint = (): void => {
    const actualPosition = Math.min(duration || Number.MAX_SAFE_INTEGER, film.goal() ?? film.position());
    const position = scrubbing || requestedPosition !== null ? Number(progress.value) : actualPosition;
    if (!scrubbing && requestedPosition === null) progress.value = String(actualPosition);
    time.textContent = `${formatClock(position)} / ${formatClock(duration)}`;
    progress.setAttribute("aria-valuetext", t("{position} z {duration}", { position: formatClock(position), duration: formatClock(duration) }));
    // Intent, not `video.paused`: the element still reports "paused" while the
    // promise from play() is in flight, and the play/pause listeners in
    // mountVideo write real state back into desiredVideoPlaying anyway.
    const action = film.wanted() ? "pause" : video.ended ? "again" : "play";
    if (action === painted) return;
    painted = action;
    const label = { play: t("Odtwórz"), pause: t("Pauza"), again: t("Obejrzyj jeszcze raz") }[action];
    play.replaceChildren(icon(action === "again" ? "refresh" : action));
    play.setAttribute("aria-label", label);
    play.title = action === "again" ? label : "";
  };
  const applyInfo = (info: CompatibleInfo): void => {
    if (typeof info.duration_seconds === "number" && info.duration_seconds > 0) {
      duration = info.duration_seconds;
      item.duration_ms = Math.round(duration * 1000);
      progress.max = String(duration);
    }
    tracks.replaceChildren(...trackSelectors(film, info));
    film.ready();
    paint();
  };
  const known = film.info();
  if (known) applyInfo(known);
  else {
    tracks.replaceChildren(el("span", { className: "viewer-controls__track-status", text: t("Wykrywanie ścieżek…") }));
    void film.ask(compatibleInfoUrl)
      .then(async (response) => {
        if (!response.ok) throw new Error("media info failed");
        return response.json() as Promise<CompatibleInfo>;
      })
      .then((info) => {
        if (signal.aborted) return;
        film.learn(info);
        applyInfo(info);
      })
      .catch(() => {
        if (!signal.aborted) tracks.replaceChildren(el("span", { className: "viewer-controls__track-status", text: t("Ścieżka domyślna") }));
      });
  }
  /**
   * Toggle against what the viewer asked for, not against `video.paused`. Right after a film starts, play() has
   * been called but the element still reports `paused === true` until the first frame is decoded.
   */
  const togglePlayback = (): void => {
    const shouldPlay = !film.wanted();
    film.want(shouldPlay);
    paint();
    if (!shouldPlay) {
      // Pause reaches the element even mid-restart: the one making the sound is this one.
      video.pause();
      return;
    }
    if (video.ended) {
      // The beginning is long gone from what the browser keeps, and play() would wait for it for ever.
      film.beginAgain();
      commitSeek(0, 0);
      return;
    }
    if (video.error !== null || film.stopped()) {
      film.goTo(film.position(), { fresh: true, delay: 0 });
      return;
    }
    // Playing again is left to the restart when one is under way: the element
    // is being reloaded, and play() on a source mid-`load()` only aborts. The
    // restart reads the same intent when its stream is ready.
    if (!film.changing()) void video.play().catch(() => undefined);
  };
  play.addEventListener("click", togglePlayback);
  for (const name of ["play", "pause", "ended", "timeupdate"]) video.addEventListener(name, paint);
  const clampTime = (seconds: number): number => Math.max(0, duration > 0 ? Math.min(duration - 0.25, seconds) : seconds);
  /** A position on the bar while it is being chosen (finger, mouse or keys), not yet asked for. */
  const showScrub = (target: number, hint = ""): void => {
    scrubbing = true;
    progress.value = String(target);
    progressPreview.textContent = hint ? `${formatClock(target)} · ${hint}` : formatClock(target);
    progressPreview.style.setProperty("--seek-progress", String(duration > 0 ? target / duration : 0));
    progressWrap.classList.add("is-scrubbing");
    time.textContent = `${formatClock(target)} / ${formatClock(duration)}`;
  };
  /** Goes there: the stream restarts from that second — after `delay`, so taps and keys add up. */
  const commitSeek = (target: number, delay?: number): void => {
    scrubbing = false;
    requestedPosition = clampTime(target);
    progress.value = String(requestedPosition);
    progressWrap.classList.remove("is-scrubbing", "is-hovering");
    progressWrap.classList.add("is-seeking");
    film.goTo(requestedPosition, { delay });
  };
  /** ± seconds from where playback is headed: a seek already asked for counts, so presses add up. */
  const seekBy = (seconds: number): void => {
    if (!(duration > 0)) return;
    const from = requestedPosition ?? Math.min(duration, film.position());
    const target = clampTime(from + seconds);
    showScrub(target);
    commitSeek(target, 650);
  };
  back.addEventListener("click", () => seekBy(-10));
  forward.addEventListener("click", () => seekBy(10));
  // Keyboard and screen readers still use the range itself; its own step (0.01 s,
  // for exact positions) would make an arrow key move nowhere, so keys go by 10 s,
  // pages by a minute.
  progress.addEventListener("input", () => showScrub(Number(progress.value)));
  progress.addEventListener("change", () => commitSeek(Number(progress.value)));
  progress.addEventListener("keydown", (event) => {
    const target = seekByKey(event.key, requestedPosition ?? film.position(), duration, 10, 60);
    if (target === null || duration <= 0) return;
    event.preventDefault();
    showScrub(clampTime(target));
    commitSeek(target, 650);
  });
  /**
   * The bar under a pointer (the range itself takes no pointer, styles/viewer.css). A finger lands the same way
   * and then moves the position from there — slower the higher it is lifted above the bar (fineScrubSpeed), as a
   * phone's own player does: the whole film is the width of the screen.
   */
  const at = (clientX: number): number => {
    const box = progress.getBoundingClientRect();
    return clampTime(((clientX - box.left) / Math.max(1, box.width)) * duration);
  };
  let drag: { id: number; touch: boolean; lastX: number; value: number } | null = null;
  progressWrap.addEventListener("pointerdown", (event) => {
    if (!(duration > 0) || (event.pointerType === "mouse" && event.button !== 0)) return;
    event.preventDefault();
    try {
      progressWrap.setPointerCapture(event.pointerId);
    } catch { /* a pointer the browser no longer tracks: the drag still follows the bar */ }
    if (event.pointerType === "mouse") progress.focus({ preventScroll: true });
    drag = { id: event.pointerId, touch: event.pointerType !== "mouse", lastX: event.clientX, value: at(event.clientX) };
    showScrub(drag.value, drag.touch ? t("↑ dokładniej") : "");
    revealControls();
  });
  progressWrap.addEventListener("pointermove", (event) => {
    if (!drag) {
      if (event.pointerType === "mouse" && duration > 0) {
        const target = at(event.clientX);
        if (!scrubbing && requestedPosition === null) {
          progressPreview.textContent = formatClock(target);
          progressPreview.style.setProperty("--seek-progress", String(target / duration));
        }
        progressWrap.classList.add("is-hovering");
      }
      return;
    }
    if (event.pointerId !== drag.id) return;
    if (!drag.touch) {
      drag.value = at(event.clientX);
      showScrub(drag.value);
      return;
    }
    const box = progress.getBoundingClientRect();
    const speed = fineScrubSpeed(box.top - event.clientY);
    drag.value = clampTime(drag.value + (event.clientX - drag.lastX) * (duration / Math.max(1, box.width)) * speed);
    drag.lastX = event.clientX;
    showScrub(drag.value, speed < 1 ? `${t("dokładnie")} ${fineScrubLabel(speed)}` : t("↑ dokładniej"));
    revealControls();
  });
  const release = (event: PointerEvent, seek: boolean): void => {
    if (!drag || event.pointerId !== drag.id) return;
    const value = drag.value;
    drag = null;
    if (seek) {
      commitSeek(value);
      return;
    }
    scrubbing = false;
    progressWrap.classList.remove("is-scrubbing");
    paint();
  };
  progressWrap.addEventListener("pointerup", (event) => release(event, true));
  progressWrap.addEventListener("pointercancel", (event) => release(event, false));
  progressWrap.addEventListener("pointerleave", () => {
    if (!drag) progressWrap.classList.remove("is-hovering");
  });
  video.addEventListener("canplay", () => {
    if (film.expecting()) return;
    requestedPosition = null;
    progressWrap.classList.remove("is-seeking");
    paint();
  });
  // A seek inside what Media Source has loaded (restartCompatible) keeps the
  // stream: the element seeks, and may stay ready the whole time, so `canplay`
  // need not come — `seeked` does.
  video.addEventListener("seeked", () => {
    if (film.expecting() || film.changing()) return;
    requestedPosition = null;
    progressWrap.classList.remove("is-seeking");
    paint();
  });
  // A seek whose stream never came lets go of the second that was asked for, or the timeline would stay frozen
  // on it. One queued behind it keeps its own.
  video.addEventListener(SEEK_FAILED_EVENT, () => {
    if (film.expecting()) return;
    requestedPosition = null;
    scrubbing = false;
    progressWrap.classList.remove("is-seeking", "is-scrubbing");
    paint();
  });
  volume.addEventListener("input", () => film.setVolume(Number(volume.value)));
  const paintMute = (): void => {
    const muted = video.muted || video.volume === 0;
    volume.value = String(video.volume);
    mute.setAttribute("aria-pressed", String(muted));
    mute.setAttribute("aria-label", muted ? t("Włącz dźwięk filmu") : t("Wycisz film"));
    mute.replaceChildren(icon(muted ? "volume-muted" : "volume"));
  };
  mute.addEventListener("click", () => { video.muted = !video.muted; });
  video.addEventListener("volumechange", paintMute);
  fullscreen.addEventListener("click", () => enterFullscreen(stage, video));
  stage.addEventListener("fullscreenchange", () => {
    const full = document.fullscreenElement === stage;
    if (!full) {
      unlockOrientation();
      showTracks(false);
    }
    // The button that was pressed is not offered on this side of the change, and the focus went with it.
    if ([fullscreen, tracksToggle, document.body].includes(document.activeElement as HTMLElement)) (full ? play : fullscreen).focus({ preventScroll: true });
  }, { signal });
  // A mouse click plays or pauses. A finger: in full screen with the controls
  // hidden, the first tap only brings them back; otherwise a tap plays or pauses —
  // except that a second tap on a side within a moment skips 10 s there (and every
  // further tap 10 s more), so a tap on a side waits that moment before pausing.
  let pointerKind = "mouse";
  let lastTap = { at: 0, side: 0 };
  let tapTimer = 0;
  let skipTotal = 0;
  let skipTimer = 0;
  const tapAction = (): void => {
    if (document.fullscreenElement === stage && !stage.classList.contains("is-controls-visible")) {
      revealControls();
      return;
    }
    togglePlayback();
    revealControls();
  };
  video.addEventListener("pointerdown", (event) => {
    pointerKind = event.pointerType;
  });
  video.addEventListener("click", (event) => {
    if (pointerKind === "mouse") {
      togglePlayback();
      return;
    }
    const box = video.getBoundingClientRect();
    const x = (event.clientX - box.left) / Math.max(1, box.width);
    const side = x < 1 / 3 ? -1 : x > 2 / 3 ? 1 : 0;
    const now = performance.now();
    const again = side !== 0 && side === lastTap.side && now - lastTap.at < 320;
    lastTap = { at: now, side };
    window.clearTimeout(tapTimer);
    if (!again) {
      if (side === 0) tapAction();
      else tapTimer = window.setTimeout(tapAction, 320);
      return;
    }
    skipTotal = Math.sign(skipTotal) === side ? skipTotal + side * 10 : side * 10;
    seekBy(side * 10);
    skipFlash.textContent = `${skipTotal > 0 ? "+" : "−"}${Math.abs(skipTotal)} s`;
    skipFlash.classList.toggle("is-back", side < 0);
    skipFlash.classList.toggle("is-forward", side > 0);
    skipFlash.classList.add("is-shown");
    window.clearTimeout(skipTimer);
    skipTimer = window.setTimeout(() => {
      skipFlash.classList.remove("is-shown");
      skipTotal = 0;
    }, 900);
  });
  let hideTimer = 0;
  signal.addEventListener("abort", () => window.clearTimeout(hideTimer));
  const revealControls = (): void => {
    stage.classList.add("is-controls-visible");
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(() => {
      if (!stage.classList.contains("is-seeking") && !stage.classList.contains("is-tracks-open")) stage.classList.remove("is-controls-visible");
    }, 2800);
  };
  stage.addEventListener("pointermove", revealControls, { signal });
  stage.addEventListener("focusin", revealControls, { signal });
  stage.addEventListener("fullscreenchange", revealControls, { signal });
  paint();
  paintMute();
  film.steer({ toggle: togglePlayback, seekBy, seekTo: (seconds) => commitSeek(seconds, 0) });
  const primary = el("div", { className: "viewer-controls__primary" }, play, back, forward, progressWrap, time, mute, volume, tracksToggle, fullscreen);
  return el("div", { className: "viewer-controls" }, primary, tracks);
}

const MOST_SHIFT = 600;

/** "Earlier" and "later" for subtitles made for another release of the film; the number between them puts them back. */
function subtitleMover(film: SteeredFilm): { element: HTMLElement; sync(): void } {
  const step = (seconds: number, label: string, text: string): HTMLElement => {
    const button = el("button", { className: "player-control viewer-tracks__step", attrs: { type: "button", "aria-label": label, title: label }, text });
    button.addEventListener("click", () => set(film.shift() + seconds));
    return button;
  };
  const back = el("button", { className: "viewer-tracks__shift", attrs: { type: "button", title: t("Przywróć czas z pliku") } });
  back.addEventListener("click", () => set(0));
  const element = el("div", { className: "viewer-tracks__mover", attrs: { role: "group", "aria-label": t("Przesunięcie napisów") } },
    step(-0.5, t("Napisy wcześniej o pół sekundy"), "−"), back, step(0.5, t("Napisy później o pół sekundy"), "+"));
  const sync = (): void => {
    const shift = film.shift();
    element.classList.toggle("hidden", film.subtitles() < 0);
    back.textContent = t("{seconds} s", { seconds: `${shift > 0 ? "+" : shift < 0 ? "−" : ""}${Math.abs(shift).toLocaleString(document.documentElement.lang || "pl", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}` });
  };
  const set = (shift: number): void => {
    film.shiftSubtitles(Math.max(-MOST_SHIFT, Math.min(MOST_SHIFT, Math.round(shift * 2) / 2)));
    sync();
  };
  sync();
  return { element, sync };
}

/** The two lists under the bar: the sound and the subtitles. */
function trackSelectors(film: SteeredFilm, info: CompatibleInfo): HTMLElement[] {
  const audio = el("select", { className: "input input--compact", attrs: { "aria-label": t("Ścieżka dźwiękowa") } });
  for (const track of info.audio_tracks) {
    const option = el("option", { attrs: { value: String(track.index) }, text: compatibleTrackLabel(track, t("Ścieżka {number}", { number: track.index + 1 })) });
    option.selected = track.index === film.sound();
    audio.append(option);
  }
  audio.disabled = info.audio_tracks.length <= 1;
  audio.addEventListener("change", () => {
    film.chooseSound(Number(audio.value));
  });

  const subtitles = el("select", { className: "input input--compact", attrs: { "aria-label": t("Napisy") } });
  const off = el("option", { attrs: { value: "-1" }, text: t("Napisy: wyłączone") });
  off.selected = film.subtitles() < 0;
  subtitles.append(off);
  for (const track of info.subtitle_tracks) {
    // Every track is offered now: a picture subtitle is shown as the picture
    // it is, which needs nothing installed and cannot mis-read a letter.
    const base = compatibleTrackLabel(track, t("Napisy {number}", { number: track.index + 1 }));
    // A sidecar says so: two tracks in the same language are otherwise the same
    // line twice, and which one is the file matters when one of them is wrong.
    const named = track.source === "external" ? t("{label} — z pliku obok filmu", { label: base }) : base;
    const label = track.image ? t("{label} — napisy obrazkowe", { label: named }) : named;
    const option = el("option", { attrs: { value: String(track.index) }, text: label });
    option.selected = track.index === film.subtitles();
    subtitles.append(option);
  }
  subtitles.disabled = subtitles.options.length <= 1;
  const moved = subtitleMover(film);
  subtitles.addEventListener("change", () => {
    film.chooseSubtitles(Number(subtitles.value));
    moved.sync();
  });
  return [
    el("label", {}, icon("volume"), audio),
    el("label", {}, icon("file"), subtitles),
    moved.element,
    el("p", { className: "viewer-tracks__note", text: subtitleNote(info.subtitle_tracks) })
  ];
}
