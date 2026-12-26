import { ApiError, failureText, getAccount, getCollections } from "../shared/api";
import { collectionCard, type CollectionCard } from "../shared/collection-card";
import { appUrl } from "../shared/config";
import { arrive, el } from "../shared/dom";
import { formatCount } from "../shared/format";
import { icon } from "../shared/icons";
import { sectionTabs, type SectionTab } from "../shared/section-tabs";
import { t, tn } from "../shared/i18n";
import { can } from "../shared/permissions";
import { renamePlace } from "../shared/places";
import { mountShell } from "../shared/shell";
import { showToast } from "../shared/toast";
import { type AccountData, type LibraryKind, type UserCollection } from "../shared/types";
import { devicePanel, filmsPanel, languagePanel, privacyPanel, queuePanel, themePanel, visualizerPanel } from "./account/preferences";
import { newListForm } from "./account/smart-list-form";
import { accountEntriesPanel } from "./account/entries";
import { profileToolbar } from "./account/profile-toolbar";
import { importPanel, ratingsExportPanel, type ImportApplied } from "./account/import";
import { securityPanel, twoFactorPanel } from "./account/security";
import { guestLinksPanel } from "./account/sharing";
import { digestPanel } from "./account/digest";
import { sessionsPanel } from "./account/sessions";
import { askAboutDevice, deviceSignInPanel } from "./account/device-sign-in";

export async function mount(): Promise<void> {
  const shell = await mountShell("account", "Moje konto", "Profil, ulubione i kolekcje");
  const host = el("div", { className: "account-page" });
  shell.content.append(host);
  const prefix = new URL(appUrl("account/"), window.location.origin).pathname;
  let requestedUsername: string | undefined;
  if (window.location.pathname.startsWith(prefix)) {
    const encoded = window.location.pathname.slice(prefix.length).replace(/\/$/, "");
    if (encoded && !encoded.includes("/")) {
      try { requestedUsername = decodeURIComponent(encoded); } catch { requestedUsername = undefined; }
    }
  }

  // The open section comes from the hash on arrival. The old anchor of the list
  // builder still works: it names a place inside a section.
  const arrivedAt = window.location.hash.slice(1);
  const accountTab = arrivedAt === "collection-builder" ? "collections" : arrivedAt || "overview";
  const openBuilder = arrivedAt === "collection-builder";
  // From the QR code on a television's screen. The address loses it below, so a reload does not ask again.
  const device = new URLSearchParams(window.location.search).get("device");

  let account: AccountData;
  try {
    account = await getAccount(requestedUsername);
  } catch (error) {
    if (!host.isConnected) return;
    const refused = error instanceof ApiError && error.fromServer && error.status < 500;
    if (requestedUsername !== undefined) shell.setTitle(requestedUsername, t("Profil użytkownika"));
    const way = refused
      ? el("a", { className: "button button--secondary", attrs: { href: appUrl("account/") } }, icon("user"), t("Własny profil"))
      : el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("refresh"), t("Spróbuj ponownie"));
    if (!refused) way.addEventListener("click", () => window.location.reload());
    host.replaceChildren(el("div", { className: "notice notice--error notice--action", attrs: { role: "alert" } },
      el("span", { text: failureText(error, t("Nie udało się pobrać danych konta.")) }), way));
    return;
  }
  // Left while the account was on its way: the title and the address are another page's now.
  if (!host.isConnected) return;
  const username = account.profile.username;
  // Somebody else's profile is not "my account": the header says whose it is.
  if (!account.profile.is_own) shell.setTitle(t("Profil: {name}", { name: username }), t("Profil użytkownika"));
  const canonicalUrl = new URL(appUrl(`account/${encodeURIComponent(username)}/`), window.location.origin);
  if (window.location.pathname !== canonicalUrl.pathname) {
    renamePlace(canonicalUrl.pathname + window.location.hash);
  }

  // The page is built once. A change repaints the panel it touched and nothing else.
  const stats = arrive(el("section", { className: "account-stats", attrs: { "aria-label": t("Statystyki konta") } }));
  const paintStats = (): void => {
    stats.replaceChildren(
      ...[
        ["play", account.summary.plays, tn(account.summary.plays, { one: "odtworzenie", few: "odtworzenia", many: "odtworzeń" })],
        ["star", account.summary.ratings, tn(account.summary.ratings, { one: "ocena", few: "oceny", many: "ocen" })],
        ["heart", account.summary.favorites, tn(account.summary.favorites, { one: "ulubiony", few: "ulubione", many: "ulubionych" })],
        ["list", account.summary.collections, tn(account.summary.collections, { one: "kolekcja", few: "kolekcje", many: "kolekcji" })]
      ].map(([name, value, label]) =>
        el(
          "article",
          { className: "account-stat" },
          icon(name as "play" | "star" | "heart" | "list"),
          el("strong", { text: formatCount(Number(value)) }),
          el("span", { text: String(label) })
        )
      )
    );
  };
  paintStats();

  const canManageCollections = account.profile.is_own && can(shell.session, "can_create_collections");
  const canShareCollections = can(shell.session, "can_share");
  const collectionsHost = el("div", { className: "collection-grid" });
  const noCollections = el("div", { className: "empty-state empty-state--compact" },
    el("p", { text: account.profile.is_own ? t("Nie masz jeszcze własnych playlist.") : t("Nie ma tu udostępnionych playlist.") }));
  const syncNoCollections = (): void => {
    if (account.collections.length > 0) noCollections.remove();
    else if (!noCollections.isConnected) collectionsHost.append(noCollections);
  };
  const collectionRemoved = (removed: UserCollection): void => {
    account.collections = account.collections.filter((collection) => collection.id !== removed.id);
    account.summary.collections = Math.max(0, account.summary.collections - 1);
    paintStats();
    syncNoCollections();
  };
  const collectionCards = new Map<number, CollectionCard>();
  const cardFor = (collection: UserCollection): HTMLElement => {
    const card = collectionCard(collection, {
      manage: canManageCollections,
      share: canShareCollections,
      guestLinks: canShareCollections && shell.session.settings.guest_links_enabled === true,
      onDeleted: () => collectionRemoved(collection)
    });
    collectionCards.set(collection.id, card);
    return card.element;
  };
  /** One's own lists come by name with the account; counting them waits until somebody looks. */
  const countCollections = (): void => {
    void getCollections().then((counted) => {
      for (const collection of counted) collectionCards.get(collection.id)?.counted(collection);
    }).catch(() => undefined);
  };
  collectionsHost.append(...account.collections.map(cardFor));
  syncNoCollections();

  /**
   * One request after something was added — a list from the form or from an import, ratings from a file — and two
   * repaints: the numbers, and the new card at the head of the grid.
   */
  const reloadSummary = async (createdId?: number): Promise<void> => {
    const fresh = await getAccount(username);
    account.summary = fresh.summary;
    paintStats();
    const created = createdId === undefined ? undefined : fresh.collections.find((collection) => collection.id === createdId);
    if (!created || account.collections.some((collection) => collection.id === created.id)) return;
    account.collections = [created, ...account.collections];
    collectionsHost.prepend(cardFor(created));
    syncNoCollections();
    countCollections();
  };

  const form = newListForm(shell.session, reloadSummary);

  const toolbar = profileToolbar(account, shell.session.user.username, can(shell.session, "can_browse_profiles"), !shell.session.user.is_guest);
  const collectionsSection = (): HTMLElement =>
    el(
      "section",
      { className: "panel account-panel account-panel--collections" },
      el("div", { className: "section-heading" },
        el("div", {}, el("span", { className: "eyebrow", text: account.profile.is_own ? t("Twoja biblioteka") : t("Publiczna biblioteka") }), el("h2", { text: t("Playlisty i kolekcje") })),
        el("p", { text: t("Listy ręczne lub automatycznie wyliczane z ocen, ulubionych i odtworzeń.") })
      ),
      collectionsHost,
      canManageCollections ? el("details", { className: "collection-builder", attrs: { id: "collection-builder" } }, el("summary", { text: t("Utwórz nową listę") }), form) : null
    );
  // The lists that an import of ratings changes are read again after one; the
  // rest of the overview has nothing new to show.
  const entryPanels: Array<{ section: "recent" | "favorites" | "rated"; kind: LibraryKind; reload: () => Promise<void> }> = [];
  const entries = (title: string, section: "recent" | "favorites" | "rated", kind: LibraryKind, emptyText: string): HTMLElement => {
    const built = accountEntriesPanel({ title, section, kind, empty: emptyText, usualSize: shell.session.settings.account_page_size, username, own: account.profile.is_own });
    entryPanels.push({ section, kind, reload: built.reload });
    return built.panel;
  };
  const activitySection = (): HTMLElement =>
    el(
      "section",
      { className: "account-activity" },
      el("div", { className: "section-heading" }, el("div", {}, el("span", { className: "eyebrow", text: t("Muzyka") }), el("h2", { text: t("Aktywność muzyczna") }))),
      el("div", { className: "account-columns" },
        entries(t("Ostatnio odtwarzane"), "recent", "music", t("Brak historii muzyki.")),
        entries(t("Ulubione"), "favorites", "music", t("Brak ulubionych utworów.")),
        entries(t("Ostatnio ocenione"), "rated", "music", t("Brak ocenionych utworów."))
      ),
      el("div", { className: "section-heading" }, el("div", {}, el("span", { className: "eyebrow", text: t("Filmy") }), el("h2", { text: t("Aktywność filmowa") }))),
      el("div", { className: "account-columns" },
        entries(t("Ostatnio odtwarzane"), "recent", "movies", t("Brak historii filmów.")),
        entries(t("Ulubione"), "favorites", "movies", t("Brak ulubionych filmów.")),
        entries(t("Ostatnio ocenione"), "rated", "movies", t("Brak ocenionych filmów."))
      )
    );
  /** A playlist import adds one card; a ratings import changes the numbers and two lists of its library. */
  const importApplied = async (applied: ImportApplied): Promise<void> => {
    await reloadSummary(applied.collectionId);
    if (applied.collectionId !== undefined) return;
    await Promise.all(entryPanels
      .filter((panel) => panel.kind === applied.mediaKind && panel.section !== "recent")
      .map((panel) => panel.reload()));
  };
  if (!account.profile.is_own) {
    host.replaceChildren(toolbar, stats, ...(can(shell.session, "can_browse_collections") ? [collectionsSection()] : []), activitySection());
    return;
  }
  const panels: Record<string, () => HTMLElement[]> = {
    overview: () => [stats, activitySection()],
    collections: () => {
      countCollections();
      return [collectionsSection()];
    },
    settings: () => [el("div", { className: "account-grid account-grid--settings" },
      themePanel(shell.session),
      languagePanel(shell.session),
      devicePanel(),
      filmsPanel(shell.session),
      queuePanel(shell.session, () => shell.player.preferencesChanged()),
      ...(shell.session.user.is_guest ? [] : [visualizerPanel(shell.session), privacyPanel(shell.session)]),
      digestPanel()
    )],
    data: () => [el("div", { className: "account-grid" }, ratingsExportPanel(), importPanel(shell.session, importApplied))],
    ...(shell.session.user.is_guest ? {} : {
      security: () => [el("div", { className: "account-grid" }, securityPanel(shell.session), twoFactorPanel(), deviceSignInPanel(shell.session), sessionsPanel(shell.session))]
    }),
    ...(shell.session.settings.guest_links_enabled === true ? { sharing: () => [guestLinksPanel()] } : {})
  };
  const tabs: SectionTab[] = [
    { id: "overview", label: t("Przegląd"), glyph: "user" },
    { id: "collections", label: t("Kolekcje"), glyph: "list" },
    { id: "settings", label: t("Ustawienia"), glyph: "settings" },
    { id: "data", label: t("Oceny i import"), glyph: "upload" },
    ...(panels.security ? [{ id: "security", label: t("Bezpieczeństwo"), glyph: "lock" as const }] : []),
    ...(panels.sharing ? [{ id: "sharing", label: t("Linki dla gości"), glyph: "link" as const }] : [])
  ];
  const stage = el("div", { className: "admin-stage" });
  const built = new Map<string, HTMLElement[]>();
  const sections = sectionTabs({
    label: t("Sekcje konta"),
    tabs,
    stage,
    onOpen: (id) => {
      let content = built.get(id);
      if (!content) {
        content = (panels[id] ?? panels.overview!)();
        built.set(id, content);
      }
      stage.replaceChildren(...content);
    }
  });
  host.replaceChildren(toolbar, sections.bar, stage);
  sections.open(panels[accountTab] ? accountTab : "overview");
  if (device) askAboutDevice(device, shell.session).catch((error: unknown) => showToast(failureText(error, t("Nie udało się sprawdzić kodu.")), "error"));
  if (openBuilder) {
    const builder = document.getElementById("collection-builder");
    if (builder instanceof HTMLDetailsElement) {
      builder.open = true;
      builder.scrollIntoView({ block: "start" });
    }
  }
}
