import { failureText, getAdmin, getIndexingStatus } from "../../shared/api";
import { closeOrAsk } from "../../shared/confirm";
import { arrive, el } from "../../shared/dom";
import { applyIconPack } from "../../shared/icon-pack";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { sectionTabs, type SectionTab } from "../../shared/section-tabs";
import type { ShellResult } from "../../shared/shell";
import { showToast } from "../../shared/toast";
import type { AdminData } from "../../shared/types";
import { accountsSection } from "./accounts";
import { activitySection } from "./activity";
import { genresSection } from "./genres";
import { groupsSection } from "./groups";
import { indexingSection } from "./indexing";
import { librarySettingsSection } from "./library-settings";
import { overviewSection } from "./overview";
import type { Panel, Section } from "./parts";
import { securitySection } from "./security";
import { statsSection } from "./stats";
import "../../styles/admin-panel.css";

/** How long one reading of the panel's data serves the tabs opened after it. */
const FRESH_MS = 30_000;
/** How often the indexing tab, while open, reads the few counters that move. */
const LIVE_MS = 4000;

export async function mountPanel(shell: ShellResult): Promise<void> {
  let data: AdminData | null = null;
  let readAt = 0;
  let active = "";
  const built = new Map<string, Section>();
  const stage = el("div", { className: "admin-stage" });

  const read = async (): Promise<AdminData> => {
    const fresh = await getAdmin();
    readAt = Date.now();
    data = fresh;
    return fresh;
  };
  const redraw = (): void => { if (data) built.get(active)?.update?.(data); };
  const panel: Panel = {
    session: shell.session,
    player: shell.player,
    refresh: () => read().then(redraw, () => showToast(t("Zapisano, ale nie udało się odświeżyć listy. Naciśnij „Odśwież”."), "error")),
    groupsSaved(groups) {
      if (data) data = { ...data, groups };
      redraw();
    },
    settingsSaved(settings) {
      if (data) data = { ...data, settings };
      // This page takes them at once; everybody else with their next one.
      Object.assign(shell.session.settings, settings);
      applyIconPack(settings);
      shell.player.settingsChanged();
    }
  };

  const tabs: Array<SectionTab & { build: (() => Section) | ((data: AdminData) => Section); own?: true }> = [
    { id: "overview", label: t("Przegląd"), glyph: "server", build: overviewSection },
    { id: "accounts", label: t("Konta"), glyph: "user", build: (now: AdminData) => accountsSection(panel, now) },
    { id: "security", label: t("Bezpieczeństwo"), glyph: "lock", build: (now: AdminData) => securitySection(panel, now) },
    { id: "groups", label: t("Grupy"), glyph: "users", build: (now: AdminData) => groupsSection(panel, now) },
    { id: "library", label: t("Biblioteka"), glyph: "settings", build: (now: AdminData) => librarySettingsSection(panel, now) },
    { id: "scans", label: t("Indeksowanie"), glyph: "database", build: indexingSection },
    // These two fetch what they show by themselves.
    { id: "genres", label: t("Gatunki"), glyph: "tags", build: genresSection, own: true },
    { id: "stats", label: t("Statystyki"), glyph: "chart", build: statsSection, own: true },
    { id: "activity", label: t("Aktywność"), glyph: "history", build: activitySection }
  ];

  const show = async (id: string): Promise<void> => {
    const tab = tabs.find((entry) => entry.id === id) ?? tabs[0]!;
    active = tab.id;
    const known = built.get(tab.id);
    if (known) {
      stage.replaceChildren(known.element);
      stage.removeAttribute("aria-busy");
      if (data) known.update?.(data);
      known.opened?.();
      return;
    }
    stage.setAttribute("aria-busy", "true");
    try {
      const now = tab.own ? null : data !== null && Date.now() - readAt < FRESH_MS ? data : await read();
      const section = built.get(tab.id) ?? (tab.build as (data: AdminData | null) => Section)(now);
      built.set(tab.id, section);
      // Another tab may have been opened while this one was waiting.
      if (active !== tab.id) return;
      stage.replaceChildren(section.element);
      for (const list of Array.from(stage.querySelectorAll<HTMLElement>(".admin-metrics, .admin-catalog"))) arrive(list);
      section.opened?.();
    } catch (error) {
      if (active === tab.id) stage.replaceChildren(el("div", { className: "notice notice--error", text: failureText(error, t("Nie udało się pobrać danych sekcji.")) }));
    } finally {
      if (active === tab.id) stage.removeAttribute("aria-busy");
    }
  };

  let reading = false;
  const live = window.setInterval(() => {
    if (document.hidden || active !== "scans" || reading || !built.has("scans")) return;
    reading = true;
    getIndexingStatus().then((status) => {
      if (data) data = { ...data, ...status };
      if (active === "scans") redraw();
    }, () => undefined).finally(() => { reading = false; });
  }, LIVE_MS);
  document.addEventListener("media:route-will-change", () => window.clearInterval(live), { once: true });

  const reload = el("button", { className: "button button--secondary admin-subnav-bar__reload", attrs: { type: "button" }, dataset: { tooltip: t("Odśwież") } },
    icon("refresh"), el("span", { className: "admin-subnav__label", text: t("Odśwież") }));
  reload.addEventListener("click", closeOrAsk(() => built.get(active)?.unsaved?.() === true, () => {
    built.delete(active);
    // What is being filled in on the other tabs waits there for its own saving.
    for (const [id, section] of built) if (section.unsaved?.() !== true) built.delete(id);
    data = null;
    void show(active);
  }));

  let opening: Promise<void> = Promise.resolve();
  const row = sectionTabs({
    label: t("Sekcje administracji"),
    tabs,
    onOpen: (id) => { opening = show(id); },
    trailing: reload,
    stage
  });
  shell.content.append(el("div", { className: "admin-page" }, row.bar, stage));
  const requested = window.location.hash.slice(1);
  row.open(tabs.some((tab) => tab.id === requested) ? requested : tabs[0]!.id);
  await opening;
}
