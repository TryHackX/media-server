import "./styles/core.css";
import "./styles/app.css";

import { appBase, appUrl } from "./shared/config";
import { requireRoot } from "./shared/dom";
import { t } from "./shared/i18n";
import { pageRise, startTransition } from "./shared/motion";
import { goTo, keptScroll } from "./shared/places";
import { installOfflineShell, serverAnswers } from "./shared/pwa";
import { walkWithArrows } from "./shared/spatial-nav";
import { showToast } from "./shared/toast";
import { showUnreachable } from "./shared/unreachable";

type PageModule = { mount: () => Promise<void> };

const routeModule = async (pathname: string): Promise<PageModule> => {
  const relative = pathname.slice(appBase.length).replace(/^\/+|\/+$/g, "");
  if (relative === "music") return import("./pages/music");
  if (relative === "movies") return import("./pages/movies");
  if (relative === "collections") return import("./pages/collections");
  if (relative === "admin") return import("./pages/admin");
  if (relative === "account" || relative.startsWith("account/")) return import("./pages/account");
  return import("./pages/home");
};

/** How the visitor got to an address: the first of the visit, by a link, or by Back and Forward. */
type Arrival = "first" | "link" | "back";

let revision = 0;
/** A page's own code is being fetched: what happens when it does not come is decided in render(). */
let fetchingPage = 0;

/**
 * The tab was open across a deployment: the chunks it names are gone, and only a full load fetches the HTML that
 * names the new ones. Guarded by a timestamp, so that a broken deployment cannot become a loop of reloads.
 */
const RELOAD_KEY = "media-stale-build-reload";
const RELOAD_QUIET_MS = 15000;

function loadAfresh(target?: URL): boolean {
  // Storage can be switched off altogether (a profile that blocks site data throws on the first touch, reading
  // included). Then the page's own age is the guard: a page a few seconds old was loaded from the very build that
  // is failing, and loading it again would only fetch the same thing.
  let previous = 0;
  let remembered = true;
  try { previous = Number(sessionStorage.getItem(RELOAD_KEY) ?? "0"); } catch { remembered = false; }
  if (Number.isFinite(previous) && Date.now() - previous < RELOAD_QUIET_MS) return false;
  try { sessionStorage.setItem(RELOAD_KEY, String(Date.now())); } catch { remembered = false; }
  if (!remembered && performance.now() < RELOAD_QUIET_MS) return false;
  if (target) window.location.assign(target);
  else window.location.reload();
  return true;
}

const somethingPlays = (): boolean =>
  document.documentElement.classList.contains("is-audio-playing")
  || Array.from(document.querySelectorAll("video")).some((video) => !video.paused);
let newBuildSaid = false;

// Vite raises this for any part of the program that did not come, the visualizers
// and the tag editor included; whoever asked for it says so itself. A new build
// is loaded only when that cuts nobody's music or film short.
window.addEventListener("vite:preloadError", () => {
  if (fetchingPage > 0) return;
  void serverAnswers().then((answers) => {
    if (!answers) return;
    if (!somethingPlays()) loadAfresh();
    else if (!newBuildSaid) {
      newBuildSaid = true;
      showToast(t("Jest nowa wersja strony. Odśwież ją w wolnej chwili."));
    }
  });
});

/** The element a hash names, by id: as a selector `#1990s` or `#a.b` would throw. */
function hashTarget(hash: string): HTMLElement | null {
  if (hash.length < 2) return null;
  let id = hash.slice(1);
  try { id = decodeURIComponent(id); } catch { /* not percent-encoded: the text itself is the id */ }
  return document.getElementById(id);
}

/** How long a page change waits for the new page before showing it as it is. */
const FIRST_PAINT_GRACE_MS = 110;

/** Whether a page is on screen already — the first render of a visit has nothing to give way. */
let pageShown = false;

/** The page on screen is told that it is being left. */
let leave = (): void => undefined;

/**
 * Put the page of `url` on screen. Nobody waits for a page that is not wanted any more: left before its data has
 * come, it is given up where it stands.
 */
async function show(page: PageModule, url: URL, how: Arrival, wanted: () => boolean): Promise<void> {
  const keptAt = how === "link" ? undefined : keptScroll();
  const position = (): void => {
    const anchor = keptAt === undefined ? hashTarget(url.hash) : null;
    if (anchor) anchor.scrollIntoView({ block: "start" });
    else window.scrollTo({ top: keptAt ?? 0, behavior: "auto" });
  };
  let mounted: Promise<void> = Promise.resolve();
  let left: Promise<void> = Promise.resolve();
  const enter = (): void => {
    leave();
    document.dispatchEvent(new CustomEvent("media:route-will-change"));
    left = new Promise((resolve) => { leave = resolve; });
    mounted = page.mount();
    mounted.catch(() => undefined);
  };
  // Scrolled by hand while the rest of the page was coming, it stays where the hand left it.
  const hand = new AbortController();
  let moved = false;
  for (const name of ["wheel", "touchmove", "pointerdown", "keydown"]) {
    window.addEventListener(name, () => { moved = true; }, { signal: hand.signal, capture: true, passive: true });
  }
  try {
    if (!pageShown) {
      pageShown = true;
      enter();
    } else {
      const transition = startTransition("page", async () => {
        enter();
        // The new page as far as it has got: whole, or with its placeholders. A
        // mount that fails must not fail the transition — it is reported below.
        await Promise.race([
          mounted.catch(() => undefined),
          new Promise<void>((resolve) => window.setTimeout(resolve, FIRST_PAINT_GRACE_MS))
        ]);
        position();
      });
      void transition.ready.then((animating) => {
        // Inside the fade the content also rises; without a transition the shell has done both itself.
        const content = document.querySelector<HTMLElement>(".page-content");
        if (animating && content) pageRise(content, false);
      });
      await transition.updated;
    }
    await Promise.race([mounted, left]);
    if (wanted() && !moved) position();
  } finally {
    hand.abort();
  }
}

/** The code of a page did not come: the server has a newer one, or it is out of reach. */
async function withoutCode(url: URL, how: Arrival, wanted: () => boolean, error: unknown): Promise<void> {
  const answers = await serverAnswers();
  if (!wanted()) return;
  if (answers) {
    if (!loadAfresh(how === "link" ? url : undefined)) throw error;
    return;
  }
  if (how === "link") {
    showToast(t("Brak połączenia z serwerem"), "error");
    return;
  }
  // Back leads to an address that is already in the bar: the page there says why it is empty.
  const content = document.querySelector<HTMLElement>(".page-content");
  if (content) {
    leave();
    document.dispatchEvent(new CustomEvent("media:route-will-change"));
  }
  await showUnreachable(content ?? requireRoot(), error, () => {
    if (content) void render(new URL(window.location.href), how);
    else window.location.reload();
  });
}

async function render(url: URL, how: Arrival): Promise<void> {
  const request = ++revision;
  const wanted = (): boolean => request === revision;
  document.documentElement.classList.add("is-soft-navigating");
  try {
    let page: PageModule;
    fetchingPage += 1;
    try {
      page = await routeModule(url.pathname);
    } catch (error) {
      if (wanted()) await withoutCode(url, how, wanted, error);
      return;
    } finally {
      fetchingPage -= 1;
    }
    if (wanted() && how === "link" && url.href !== window.location.href) await goTo(url);
    if (!wanted()) return;
    await show(page, url, how, wanted);
  } catch (error) {
    // Signed out is not a failure of the page: api.ts is already on its way to
    // the sign-in page, and a visit by somebody not signed in is no error to log.
    if (!wanted() || (typeof error === "object" && error !== null && (error as { status?: unknown }).status === 401)) return;
    console.error("Nawigacja nie powiodła się:", error);
  } finally {
    if (wanted()) document.documentElement.classList.remove("is-soft-navigating");
  }
}

document.addEventListener("click", (event) => {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const anchor = (event.target as Element | null)?.closest<HTMLAnchorElement>("a[href]");
  if (!anchor || anchor.target || anchor.hasAttribute("download")) return;
  const url = new URL(anchor.href, window.location.href);
  if (url.origin !== window.location.origin || !url.pathname.startsWith(appBase) || url.pathname === appUrl("login/")) return;
  event.preventDefault();
  void render(url, "link");
});

// Back and forward. A page may keep history entries of its own — the library
// pushes one per folder — and then it is the page that knows how to go back to
// it: it answers `media:popstate` (preventDefault) and the router stays out.
// Unanswered, the address is rendered from scratch, as before.
window.addEventListener("popstate", () => {
  const unanswered = document.dispatchEvent(new CustomEvent("media:popstate", { cancelable: true }));
  if (unanswered) void render(new URL(window.location.href), "back");
});

window.history.scrollRestoration = "manual";
await render(new URL(window.location.href), "first");

// After the first page is on screen, never before it.
installOfflineShell();
walkWithArrows();
