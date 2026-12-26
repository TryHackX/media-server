import { ApiError, failureText, getSession, logout, saveUserPreferences } from "./api";
import { applyIconPack, primeIconPack } from "./icon-pack";
import { restoreQueueWindows } from "./queue-loaders";
import { AudioPlayer } from "./audio-player";
import { appUrl } from "./config";
import { el, requireRoot } from "./dom";
import { icon, type IconName } from "./icons";
import { loadLanguage, preloadLanguage, t } from "./i18n";
import { addToCollection } from "./collection-picker";
import { editMetadata } from "./metadata-editor";
import { pageRise } from "./motion";
import { can, canAccessLibrary, canEditMetadata, isAdministrator } from "./permissions";
import { openLayer } from "./places";
import { installSheetGestures } from "./sheet-gestures";
import { applyTheme, hasUnsavedTheme, primeTheme, rememberTheme, resolveTheme, storedTheme } from "./theme";
import { defaultUserPreferences, type MediaItem, type SessionResponse, type UserRole } from "./types";
import { showToast } from "./toast";
import { installFloatingTooltips } from "./tooltips";
import { hintedLanguage, rememberLanguage, showUnreachable } from "./unreachable";
import { trackKeyboard } from "./viewport";

// The icon style this browser used last, before the session answers (shared/icon-pack.ts).
primeIconPack();
// And its theme — normally already on the page (public/theme-boot.js ran before the first paint).
primeTheme();

type ActivePage = "home" | "music" | "movies" | "collections" | "account" | "admin";

export interface ShellResult {
  content: HTMLElement;
  actions: HTMLElement;
  session: SessionResponse;
  player: AudioPlayer;
  /** Rename the page after it has mounted — for a title only the page's own data can supply (somebody else's profile). */
  setTitle(title: string, eyebrow?: string): void;
}

interface PersistentShell {
  result: ShellResult;
  shell: HTMLElement;
  nav: HTMLElement;
  title: HTMLElement;
  eyebrow: HTMLElement;
  active: ActivePage;
  setMenu(open: boolean, restoreFocus?: boolean): void;
}

let persistentShell: PersistentShell | null = null;
/** The first shell of the visit, while the session it is drawn from is on its way. */
let building: Promise<PersistentShell> | null = null;
let mounts = 0;
let sessionPromise: Promise<SessionResponse> | null = null;

/** Open the shared tag/artwork editor (one dialog per document, any page). */
export function openMetadataEditor(item: MediaItem, onClosed?: () => void): void {
  // Edited tags and artwork must show up wherever the title is visible: the player (dock and open queue) is told, and the page.
  editMetadata(item, (saved) => {
    persistentShell?.result.player.applyItemUpdate(saved);
    document.dispatchEvent(new CustomEvent("media:item-edited", { detail: saved }));
  }, onClosed);
}

const roleLabels: Record<UserRole, string> = {
  user: "Użytkownik",
  admin: "Administrator",
  super_admin: "Super administrator"
};

/** Adopt the account's language before anything is drawn. */
async function adoptLanguage(session: SessionResponse): Promise<void> {
  // The document's own `lang` is set here rather than inside the translator, so
  // that module stays free of the DOM and can be unit-tested on its own.
  const language = await loadLanguage(session.preferences?.language);
  document.documentElement.lang = language;
  rememberLanguage(language);
}

/**
 * Adopt the account's colour theme (shared/theme.ts decides which wins). A choice made while the bridge could not
 * store themes is handed to the account the first time it can.
 */
function adoptTheme(session: SessionResponse): void {
  const decision = resolveTheme({ account: session.preferences?.theme, stored: storedTheme(), unsaved: hasUnsavedTheme() });
  applyTheme(decision.theme);
  if (!decision.pushToAccount) {
    // Kept as "not on the account" only while the account has nowhere to keep it.
    rememberTheme(decision.theme, session.preferences?.theme === undefined && hasUnsavedTheme());
    return;
  }
  void saveUserPreferences({ ...defaultUserPreferences, ...session.preferences, theme: decision.theme })
    .then((saved) => {
      session.preferences = saved;
      rememberTheme(decision.theme, saved.theme !== decision.theme);
    })
    .catch(() => undefined);
}

function navLink(label: string, path: string, iconName: IconName, active: boolean): HTMLAnchorElement {
  return el(
    "a",
    {
      className: "nav-link",
      attrs: {
        href: appUrl(path),
        ...(active ? { "aria-current": "page" } : {})
      }
    },
    icon(iconName),
    label
  );
}

/**
 * Read the session, and say what is wrong when it cannot be read. A 401 has already sent the browser to sign in
 * with its way back (`request()`); a 403 only the sign-in page can explain; and without an answer the page says so
 * in place and tries again.
 */
async function requireSession(): Promise<SessionResponse> {
  try {
    return await getSession();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) throw error;
    if (error instanceof ApiError && error.status === 403) {
      window.location.assign(appUrl("login/"));
      throw error;
    }
    await showUnreachable(requireRoot(), error, () => window.location.reload());
    throw error;
  }
}

function updateActiveNavigation(nav: HTMLElement, active: ActivePage): void {
  for (const link of nav.querySelectorAll<HTMLAnchorElement>(".nav-link")) {
    const target = new URL(link.href, window.location.origin).pathname;
    const expected = active === "home" ? appUrl() : appUrl(`${active}/`);
    if (target === expected || (active === "account" && target === appUrl("account/"))) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

/** The tab's title, kept in step with the page. */
function setDocumentTitle(active: ActivePage, title: string): void {
  document.title = active === "home" ? "TryHackX Media" : `${t(title)} · TryHackX Media`;
}

/** Bring the new page in rather than snapping it into place. */
function animatePageIn(content: HTMLElement): void {
  // Inside a page transition the router does this itself, once the old page has begun to fade (router.ts).
  if (document.documentElement.dataset.vt === "page") return;
  pageRise(content, true);
}

/** Thrown to a page that was left before there was a shell to draw it in; nobody has to hear of it. */
class PageLeft extends Error {}

/** The shell of the application with an empty page in it, for the page asked for last. */
export async function mountShell(active: ActivePage, title: string, eyebrow: string): Promise<ShellResult> {
  const mount = ++mounts;
  if (persistentShell?.shell.isConnected) return changePage(persistentShell, active, title, eyebrow);
  const own = building === null;
  building ??= buildShell(active, title, eyebrow).finally(() => { building = null; });
  const shell = await building;
  if (mount !== mounts) throw new PageLeft();
  return own ? shell.result : changePage(shell, active, title, eyebrow);
}

function changePage(shell: PersistentShell, active: ActivePage, title: string, eyebrow: string): ShellResult {
  const { content, actions, player } = shell.result;
  shell.active = active;
  shell.title.textContent = t(title);
  shell.eyebrow.textContent = t(eyebrow);
  setDocumentTitle(active, title);
  updateActiveNavigation(shell.nav, active);
  shell.setMenu(false, false);
  actions.replaceChildren();
  content.replaceChildren();
  animatePageIn(content);
  // The heading takes the focus: a screen reader reads it out, and Tab goes on from the top of the new page.
  shell.title.focus({ preventScroll: true });
  restoreQueueWindows(player);
  return shell.result;
}

async function buildShell(active: ActivePage, title: string, eyebrow: string): Promise<PersistentShell> {
  // Cache only a successful session. A transient failure (e.g. 500 from the bridge)
  // must not be memoised, or every later mount would rethrow the stale rejection.
  preloadLanguage(hintedLanguage());
  sessionPromise ??= requireSession().catch((error: unknown) => {
    sessionPromise = null;
    throw error;
  });
  const session = await sessionPromise;
  await adoptLanguage(session);
  adoptTheme(session);
  applyIconPack(session.settings);
  const player = new AudioPlayer(session);
  player.setEditHandler(canEditMetadata(session) ? (item) => openMetadataEditor(item) : null);
  player.setCollectionHandler(addToCollection);
  await player.ready();
  installFloatingTooltips();
  // A phone: sheets that can be pulled down, and a page that knows when a keyboard is over it.
  installSheetGestures();
  trackKeyboard();
  const root = requireRoot();
  const shell = el("div", { className: "app-shell", dataset: { sidebarOpen: "false" } });
  const sidebar = el("aside", { className: "sidebar", attrs: { id: "app-sidebar", "aria-label": t("Nawigacja główna") } });
  const brand = el(
    "a",
    { className: "brand", attrs: { href: appUrl() } },
    el("span", { className: "brand__mark" }, icon("server")),
    el(
      "span",
      { className: "brand__copy" },
      el("span", { text: "TryHackX Media" }),
      el("small", { text: t("Serwer domowy") })
    )
  );
  const user = session.user;
  // Libraries the group cannot access are simply absent from the navigation; the
  // bridge refuses their data anyway, so a bookmarked page shows an empty state.
  const nav = el("nav", { className: "nav-list" }, navLink(t("Start"), "", "home", active === "home"));
  if (canAccessLibrary(session, "music")) nav.append(navLink(t("Muzyka"), "music/", "music", active === "music"));
  if (canAccessLibrary(session, "movies")) nav.append(navLink(t("Filmy"), "movies/", "film", active === "movies"));
  if (can(session, "can_browse_collections")) {
    nav.append(navLink(t("Kolekcje"), "collections/", "list", active === "collections"));
  }
  nav.append(navLink(t("Moje konto"), "account/", "user", active === "account"));
  if (isAdministrator(session)) {
    nav.append(navLink(t("Administracja"), "admin/", "admin", active === "admin"));
  }
  const userChip = el(
    "div",
    { className: "user-chip" },
    el("span", { className: "user-chip__avatar", text: user.username.slice(0, 1).toUpperCase() }),
    el(
      "span",
      { className: "user-chip__copy" },
      el("span", { className: "user-chip__name", text: user.username }),
      el("span", {
        className: "user-chip__role",
        text: user.is_guest ? t("Konto gościa") : t(roleLabels[user.role])
      })
    )
  );
  const logoutButton = el(
    "button",
    { className: "button button--quiet", attrs: { type: "button" } },
    t("Wyloguj")
  );
  logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    try {
      await logout();
      window.location.replace(appUrl("login/?logged_out=1"));
    } catch (error) {
      logoutButton.disabled = false;
      showToast(failureText(error, t("Nie udało się wylogować. Spróbuj ponownie.")), "error");
    }
  });
  const footer = el(
    "div",
    { className: "sidebar__footer" },
    userChip,
    logoutButton
  );
  sidebar.append(brand, nav, footer);

  const main = el("div", { className: "app-main" });
  const menuButton = el(
    "button",
    {
      className: "icon-button mobile-menu-button",
      attrs: { type: "button", "aria-label": t("Otwórz menu"), "aria-expanded": "false", "aria-controls": "app-sidebar" }
    },
    icon("menu")
  );
  const actions = el("div", { className: "topbar__actions" });
  const eyebrowElement = el("div", { className: "topbar__eyebrow", text: t(eyebrow) });
  // Focusable from script only: a soft navigation lands the focus here (see above).
  const titleElement = el("h1", { text: t(title), attrs: { tabindex: "-1" } });
  const topbar = el(
    "header",
    { className: "topbar" },
    menuButton,
    el(
      "div",
      { className: "topbar__copy" },
      eyebrowElement,
      titleElement
    ),
    actions
  );
  const content = el("main", { className: "page-content", attrs: { id: "main-content", tabindex: "-1" } });
  main.append(topbar, content);
  // How tall the header is depends on the width and the language; what stays under it while the page is scrolled has to know.
  new ResizeObserver(() => document.documentElement.style.setProperty("--topbar-height", `${topbar.offsetHeight}px`)).observe(topbar);
  const backdrop = el("button", {
    className: "sidebar-backdrop",
    attrs: { type: "button", "aria-label": t("Zamknij menu"), tabindex: "-1" }
  });
  // First thing Tab reaches: past the navigation and the header, into the page.
  // A button rather than a link to #main-content, which the router would take
  // for a navigation and mount the page again.
  const skip = el("button", { className: "skip-link", attrs: { type: "button" } }, t("Przejdź do treści"));
  skip.addEventListener("click", () => content.focus());
  shell.append(skip, sidebar, main, backdrop);
  root.replaceChildren(shell);
  setDocumentTitle(active, title);
  animatePageIn(content);

  /**
   * The navigation as a drawer (below 64rem, the width shell.css slides it off the screen at) and as a column
   * (above). A closed drawer is `inert`; an open one takes the focus and makes the page behind it inert.
   */
  const drawer = window.matchMedia("(max-width: 64rem)");
  const menuOpen = (): boolean => shell.dataset.sidebarOpen === "true";
  const syncDrawer = (): void => {
    const open = menuOpen();
    sidebar.inert = drawer.matches && !open;
    main.inert = drawer.matches && open;
    menuButton.setAttribute("aria-label", open ? t("Zamknij menu") : t("Otwórz menu"));
  };
  let leaveLayer: (() => void) | null = null;
  const setMenu = (open: boolean, restoreFocus = true): void => {
    const wasOpen = menuOpen();
    const focusInside = sidebar.contains(document.activeElement);
    shell.dataset.sidebarOpen = String(open);
    menuButton.setAttribute("aria-expanded", String(open));
    document.documentElement.classList.toggle("has-open-sidebar", open);
    syncDrawer();
    if (open && drawer.matches) leaveLayer ??= openLayer(() => setMenu(false));
    else {
      leaveLayer?.();
      leaveLayer = null;
    }
    if (!drawer.matches || open === wasOpen) return;
    if (open) {
      (nav.querySelector<HTMLElement>('.nav-link[aria-current="page"]') ?? nav.querySelector<HTMLElement>(".nav-link"))
        ?.focus({ preventScroll: true });
    } else if (restoreFocus && (focusInside || document.activeElement === document.body)) {
      menuButton.focus({ preventScroll: true });
    }
  };
  menuButton.addEventListener("click", () => setMenu(!menuOpen()));
  backdrop.addEventListener("click", () => setMenu(false));
  // A link in the drawer leads to another page: that page takes the focus.
  nav.addEventListener("click", () => setMenu(false, false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menuOpen()) setMenu(false);
  });
  drawer.addEventListener("change", syncDrawer);
  syncDrawer();
  const setTitle = (text: string, eyebrowText?: string): void => {
    titleElement.textContent = text;
    if (eyebrowText !== undefined) eyebrowElement.textContent = eyebrowText;
    document.title = persistentShell?.active === "home" ? "TryHackX Media" : `${text} · TryHackX Media`;
  };
  persistentShell = { result: { content, actions, session, player, setTitle }, shell, nav, title: titleElement,
    eyebrow: eyebrowElement, active, setMenu };

  // The loaders of a queue restored from storage were functions and did not survive there, so they are given back.
  restoreQueueWindows(player);

  return persistentShell;
}

