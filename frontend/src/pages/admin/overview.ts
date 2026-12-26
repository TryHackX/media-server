import { el } from "../../shared/dom";
import { formatDateTime, formatCount } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon, type IconName } from "../../shared/icons";
import type { AdminData } from "../../shared/types";
import { isPending } from "./accounts";
import { healthPanel } from "./health";
import { metric, sectionHeading, sectionPanel, type Section } from "./parts";

type CatalogRow = AdminData["catalog"][number];

/** The scanner names a source after its kind, in English; that is said in the interface's language, and a name somebody gave is kept. */
export function sourceName(row: Pick<CatalogRow, "display_name" | "media_kind">): string {
  const given = row.display_name.trim();
  if (given !== "" && !["music", "movies", "mixed", "muzyka", "filmy"].includes(given.toLowerCase())) return given;
  return row.media_kind === "music" ? t("Muzyka") : row.media_kind === "movies" ? t("Filmy") : t("Muzyka i filmy");
}

/** One source: where it is, how much is in it. */
export function sourceFacts(row: CatalogRow): HTMLElement {
  const name: IconName = row.media_kind === "music" ? "music" : row.media_kind === "movies" ? "film" : "server";
  const kinds: Array<[IconName, string, number]> = [
    ["music", t("Audio"), row.audio], ["film", t("Wideo"), row.video], ["image", t("Obrazy"), row.images], ["file", t("Inne"), row.auxiliary]
  ];
  return el("div", { className: "admin-catalog__facts" },
    el("header", { className: "admin-catalog__header" },
      el("span", { className: "admin-catalog__icon" }, icon(name)),
      // The short name stays in sight: the command line and the logs call the source by it.
      el("div", {}, el("span", { className: "eyebrow", text: t("Źródło „{slug}”", { slug: row.slug }) }), el("h3", { text: sourceName(row) }))
    ),
    row.filesystem_path
      ? el("p", { className: "admin-catalog__path", attrs: { title: row.filesystem_path } }, icon("folder"), el("span", { text: row.filesystem_path }))
      : null,
    el("strong", { text: formatCount(Number(row.items)) }),
    el("p", { text: tn(Number(row.items), { one: "pozycja w katalogu", few: "pozycje w katalogu", many: "pozycji w katalogu" }) }),
    el("div", { className: "admin-catalog__details" },
      ...kinds.map(([glyph, label, count]) => el("span", {}, icon(glyph), `${label} `, formatCount(Number(count)))))
  );
}

function schemaNotice(schema: AdminData["schema"]): HTMLElement | null {
  if (!schema || schema.program === null || schema.program === schema.database) return null;
  const versions = { database: String(schema.database), program: String(schema.program) };
  return el("div", {
    className: "notice notice--error",
    text: schema.database < schema.program
      ? t("Baza danych ma wersję {database}, a program potrzebuje wersji {program}. Uruchom instalator i wybierz aktualizację.", versions)
      : t("Baza danych ma wersję {database}, a program zna tylko wersje do {program}. Wgraj nowszą wersję programu.", versions)
  });
}

export function overviewSection(data: AdminData): Section {
  const element = el("div", { className: "stack" });
  const health = healthPanel(data);
  const update = ({ users, catalog, schema, notices = [] }: AdminData): void => {
    const active = users.filter((user) => Boolean(Number(user.is_active))).length;
    const pending = users.filter(isPending).length;
    const admins = users.filter((user) => user.role !== "user").length;
    const items = catalog.reduce((sum, row) => sum + Number(row.items), 0);
    const outdated = schemaNotice(schema);
    element.replaceChildren(
      ...(outdated ? [outdated] : []),
      ...notices.map(({ text, detail, at }) => el("div", { className: "notice notice--error", text: `${t(text)}${at ? ` (${formatDateTime(at)})` : ""}: ${detail}` })),
      el("section", { className: "admin-metrics admin-metrics--quad" },
        metric("user", users.length, tn(users.length, { one: "konto", few: "konta", many: "kont" })),
        metric("check", active, tn(active, { one: "aktywne", few: "aktywne", many: "aktywnych" })),
        metric("history", pending, tn(pending, { one: "oczekujące", few: "oczekujące", many: "oczekujących" })),
        metric("admin", admins, tn(admins, { one: "administrator", few: "administratorzy", many: "administratorów" }))),
      health,
      sectionPanel(
        sectionHeading(t("Biblioteka"), t("Stan katalogu"), tn(items, {
          one: "{count} pozycja po ostatnim zakończonym skanie.",
          few: "{count} pozycje po ostatnim zakończonym skanie.",
          many: "{count} pozycji po ostatnim zakończonym skanie."
        })),
        el("div", { className: "admin-catalog" },
          ...catalog.map((row) => el("article", { className: "admin-catalog__card" }, sourceFacts(row)))))
    );
  };
  update(data);
  return { element, update };
}
