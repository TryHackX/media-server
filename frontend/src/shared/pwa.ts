import { appUrl } from "./config";

/**
 * Install the offline shell (public/sw.js), which gives the icon on a phone's home screen a window of its own.
 * Late, so that it does not compete with the first screen for the network; silent, because a browser that refuses
 * loses nothing else.
 */
export function installOfflineShell(): void {
  if (!("serviceWorker" in navigator)) return;
  // A worker needs a secure context. Localhost counts as one, which is why this
  // works today; over the network it will wait for the HTTPS of M7.
  if (!window.isSecureContext) return;
  const register = (): void => {
    void navigator.serviceWorker
      // `updateViaCache: "none"` is the reason this works behind a server that
      // serves every .js as immutable for a year: the browser is told to fetch
      // the worker itself past the HTTP cache, so a new shell is picked up on
      // the next visit rather than next year.
      .register(appUrl("sw.js"), { scope: appUrl(), updateViaCache: "none" })
      .catch(() => undefined);
  };
  if (document.readyState === "complete") window.setTimeout(register, 1200);
  else window.addEventListener("load", () => window.setTimeout(register, 1200), { once: true });
}

/** Whether the server can be reached right now, asked past every cache and for no longer than three seconds. */
export async function serverAnswers(): Promise<boolean> {
  const patience = new AbortController();
  const timer = window.setTimeout(() => patience.abort(), 3000);
  try {
    return (await fetch(appUrl("manifest.json"), { cache: "no-store", signal: patience.signal })).ok;
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}
