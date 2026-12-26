import { saveAdminSettings } from "../../shared/api";
import { el } from "../../shared/dom";
import { checkbox, toggle } from "../../shared/fields";
import { formatBytes, formatDateTime } from "../../shared/format";
import { t } from "../../shared/i18n";
import type { AdminData } from "../../shared/types";
import { outcomeLine, savedAtOnce, sectionHeading } from "./parts";

function lastTime(last: AdminData["cache_cleaning"]): string[] {
  if (!last) return [t("Jeszcze nie było sprzątania. Pierwsze tylko policzy, ile jest do usunięcia.")];
  const values = { when: formatDateTime(last.at), size: formatBytes(last.bytes) };
  return [
    last.bytes === 0 ? t("{when}: nie było czego usuwać.", values)
      : last.removed ? t("{when}: usunięto {size}.", values)
        : t("{when}: do usunięcia jest {size}. Zniknie przy następnym sprzątaniu, tydzień później.", values),
    ...(last.refused ? [t("Części nie ruszono, bo zbędna wydawała się ponad połowa plików. Pokaże ją polecenie media-server cache-prune.")] : [])
  ];
}

/** The weekly cleaning of the caches: a switch, and what the last one did. */
export function cleaningPanel({ settings, cache_cleaning: last }: AdminData): HTMLElement {
  const outcome = outcomeLine();
  const weekly = checkbox(settings.cache_cleaning !== false);
  savedAtOnce(weekly, outcome, async (on) => {
    await saveAdminSettings({ cache_cleaning: on });
    return on ? t("Zapisano. Sprzątanie ruszy w nocy.") : t("Zapisano. Nic nie będzie usuwane.");
  });
  return el("article", { className: "panel admin-card" },
    sectionHeading(t("Pamięć podręczna"), t("Sprzątanie po usuniętych plikach"), t("Raz w tygodniu, w nocy, serwer usuwa miniatury, napisy i zamienione utwory plików, których już nie ma. Umie je zrobić od nowa."), "h3"),
    toggle(weekly, t("Sprzątaj raz w tygodniu")),
    ...lastTime(last).map((text) => el("p", { className: "muted", text })),
    outcome.element);
}
