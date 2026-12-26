import { el } from "../shared/dom";
import { needWords, t } from "../shared/i18n";
import { isAdministrator } from "../shared/permissions";
import { mountShell } from "../shared/shell";

/** The panel itself is fetched only by who may see it. */
export async function mount(): Promise<void> {
  const shell = await mountShell("admin", "Administracja", "Użytkownicy, katalog i diagnostyka");
  if (!isAdministrator(shell.session)) {
    shell.content.append(el("div", { className: "notice notice--error", text: t("Brak uprawnień administratora.") }));
    return;
  }
  const [{ mountPanel }] = await Promise.all([import("./admin/panel"), needWords("admin", "visualizers")]);
  await mountPanel(shell);
}
