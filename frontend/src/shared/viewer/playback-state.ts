import { el } from "../dom";
import { t } from "../i18n";

type State = "play" | "pause" | "loading";

/**
 * Markup for the centre playback overlay. These are module-level literals with no interpolation of user or media
 * data, and ``el()`` cannot build SVG nodes, so assigning them as HTML is safe here. The flash keyframes run for
 * 700 ms against the 720 ms timer in ``show``; change one and the other has to follow.
 */
const PLAYBACK_STATE_MARKUP: Record<State, string> = {
  play:
    '<span class="viewer__playback-state-halo" aria-hidden="true"></span>' +
    '<span class="viewer__playback-state-badge">' +
      '<span class="viewer__playback-state-sheen" aria-hidden="true"></span>' +
      '<svg class="viewer__playback-state-glyph viewer__playback-state-glyph--play" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
        '<path class="viewer__playback-state-tri" d="M9 6.1 L19.1 12 L9 17.9 Z"></path>' +
      "</svg>" +
    "</span>",
  pause:
    '<span class="viewer__playback-state-halo" aria-hidden="true"></span>' +
    '<span class="viewer__playback-state-badge">' +
      '<span class="viewer__playback-state-sheen" aria-hidden="true"></span>' +
      '<svg class="viewer__playback-state-glyph viewer__playback-state-glyph--pause" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
        '<rect class="viewer__playback-state-bar viewer__playback-state-bar--a" x="7.9" y="4.8" width="3.3" height="14.4" rx="1.65"></rect>' +
        '<rect class="viewer__playback-state-bar viewer__playback-state-bar--b" x="12.8" y="4.8" width="3.3" height="14.4" rx="1.65"></rect>' +
      "</svg>" +
    "</span>",
  loading:
    '<span class="viewer__playback-state-halo" aria-hidden="true"></span>' +
    '<span class="viewer__playback-state-badge">' +
      '<span class="viewer__playback-state-sheen" aria-hidden="true"></span>' +
      '<svg class="viewer__playback-state-ring" viewBox="0 0 48 48" aria-hidden="true" focusable="false">' +
        '<circle class="viewer__playback-state-track" cx="24" cy="24" r="18" pathLength="100"></circle>' +
        '<circle class="viewer__playback-state-rail" cx="24" cy="24" r="18" pathLength="100"></circle>' +
        '<g class="viewer__playback-state-orbit">' +
          '<circle class="viewer__playback-state-bloom" cx="24" cy="24" r="18" pathLength="100" stroke-dasharray="3 97"></circle>' +
          '<circle class="viewer__playback-state-arc" cx="24" cy="24" r="18" pathLength="100" stroke-dasharray="3 97"></circle>' +
        "</g>" +
      "</svg>" +
    "</span>"
};

/** The sign over the middle of the picture: a flash for play and pause, a ring while the film waits. */
export class PlaybackState {
  public readonly element = el("div", { className: "viewer__playback-state", attrs: { "aria-hidden": "true", "aria-live": "polite" } });
  private shown: State | null = null;
  private timer = 0;

  public show(state: State, persistent = false): void {
    window.clearTimeout(this.timer);
    this.shown = state;
    this.element.className = `viewer__playback-state is-${state} is-visible`;
    this.element.setAttribute("aria-hidden", "false");
    this.element.setAttribute("aria-label", { play: t("Odtwarzanie"), pause: t("Pauza"), loading: t("Buforowanie") }[state]);
    // Fresh nodes on every call, so a repeated state restarts its keyframes.
    const stack = el("div", { className: "viewer__playback-state-stack" });
    stack.innerHTML = PLAYBACK_STATE_MARKUP[state];
    this.element.replaceChildren(stack);
    if (!persistent) this.timer = window.setTimeout(() => this.hide(), 720);
  }

  /** Clear a spinner once real frames arrive, without cutting a play/pause flash short. */
  public arrived(): void {
    if (this.shown === "loading") this.hide();
  }

  public hide(): void {
    window.clearTimeout(this.timer);
    this.shown = null;
    this.element.classList.remove("is-visible");
    this.element.setAttribute("aria-hidden", "true");
  }
}
