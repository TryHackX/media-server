/** What the keyboard, headphones and a lock screen can ask of a film, whichever player shows it. */
export interface FilmControls {
  toggle(): void;
  seekBy(seconds: number): void;
  seekTo(seconds: number): void;
  setVolume(level: number): void;
  toggleMute(): void;
  toggleFullscreen(): void;
}

export type FilmAction = "toggle" | "back" | "forward" | "louder" | "quieter" | "fullscreen" | "mute" | "next";

const KEYS: Record<string, FilmAction> = {
  " ": "toggle", k: "toggle", arrowleft: "back", arrowright: "forward", arrowup: "louder", arrowdown: "quieter",
  f: "fullscreen", m: "mute", n: "next"
};

/**
 * The keys that are answered by what they were pressed on. The browser's own
 * player plays, pauses and changes the volume by itself, whatever is done with
 * the event, so a second answer would undo the first.
 */
const KEPT = {
  film: [],
  button: [" "],
  slider: ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"],
  "native player": [" ", "ArrowUp", "ArrowDown"]
} satisfies Record<string, string[]>;

/** What a key means to the film, given what it was pressed on; a field keeps every key. */
export function filmAction(key: string, on: keyof typeof KEPT | "field"): FilmAction | null {
  if (on === "field" || (KEPT[on] as string[]).includes(key)) return null;
  return KEYS[key.toLowerCase()] ?? null;
}

function pressedOn(target: Element): Parameters<typeof filmAction>[1] {
  if (target.closest("video[controls]")) return "native player";
  if (target.closest("input[type='range'], [role='slider']")) return "slider";
  if (target.closest("input, textarea, select")) return "field";
  return target.closest("button, a[href], summary") ? "button" : "film";
}

/** The film's shortcuts, for as long as the window it plays in is the one on top. */
export function listenForFilmKeys(root: HTMLElement, act: (action: FilmAction) => void, signal: AbortSignal): void {
  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || root.getAttribute("aria-hidden") !== "false") return;
    const target = event.target instanceof Element ? event.target : document.body;
    if (target !== document.body && !root.contains(target)) return;
    const action = filmAction(event.key, pressedOn(target));
    if (action === null) return;
    event.preventDefault();
    if (!event.repeat || ["back", "forward", "louder", "quieter"].includes(action)) act(action);
  }, { signal });
}
