type Prefixed = HTMLElement & { webkitRequestFullscreen?: () => void };

/** Whether this browser can show an element of the page full screen: an iPhone cannot, and Safari before 16.4 only under another name. */
export function canFullscreen(element: HTMLElement): boolean {
  return typeof element.requestFullscreen === "function" || typeof (element as Prefixed).webkitRequestFullscreen === "function";
}

/** Rejects when the browser refuses or cannot. */
export async function requestFullscreen(element: HTMLElement): Promise<void> {
  if (typeof element.requestFullscreen === "function") await element.requestFullscreen({ navigationUI: "hide" });
  else if (canFullscreen(element)) (element as Prefixed).webkitRequestFullscreen!();
  else throw new Error("no full screen for elements here");
}

type OrientationLock = ScreenOrientation & { lock?: (orientation: string) => Promise<void>; unlock?: () => void };

/**
 * Full screen for the film with its own controls (compatibility mode). Safari before 16.4 only knows the prefixed
 * call, and an iPhone has no element full screen at all — there the video's own player is the way, without our
 * controls but with the picture.
 */
export function enterFullscreen(stage: HTMLElement, video: HTMLVideoElement): void {
  const player = video as HTMLVideoElement & { webkitEnterFullscreen?: () => void };
  const turn = (): void => {
    if (!window.matchMedia("(pointer: coarse)").matches) return;
    void (screen.orientation as OrientationLock | undefined)?.lock?.("landscape")?.catch(() => undefined);
  };
  requestFullscreen(stage).then(turn, () => player.webkitEnterFullscreen?.());
}

/** Gives the rotation back when the film leaves full screen. */
export function unlockOrientation(): void {
  try {
    (screen.orientation as OrientationLock | undefined)?.unlock?.();
  } catch { /* nie było blokady */ }
}
