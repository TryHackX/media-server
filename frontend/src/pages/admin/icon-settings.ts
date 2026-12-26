import { el } from "../../shared/dom";
import { choice, field } from "../../shared/fields";
import { ensureProStylesheet, proIconPack } from "../../shared/icon-pack";
import { DEFAULT_ICON_STYLE, ICON_STYLE_IDS, splitIconStyle } from "../../shared/icon-styles";
import { t } from "../../shared/i18n";
import { icon, type IconName } from "../../shared/icons";
import type { AdminSettings } from "../../shared/types";
import { sectionHeading } from "./parts";

const GUIDE = "https://github.com/TryHackX/media-server/blob/main/docs/FRONTEND.md";
const SAMPLES: IconName[] = ["home", "music", "film", "list", "smart", "search", "play", "shuffle", "download", "user", "settings", "star"];

/** Font Awesome Free or a style of an installed Pro package, with a preview in the chosen style. */
export function iconSettings(settings: AdminSettings): { element: HTMLElement; read(): Pick<AdminSettings, "icon_pack" | "icon_style"> } {
  const pro = proIconPack();
  const offered = new Set(pro?.styles ?? []);
  const pack = choice([
    ["free", t("Font Awesome Free — klasyczny")],
    ["pro", pro ? t("Font Awesome Pro {version}", { version: pro.version }) : t("Font Awesome Pro — niezainstalowany")]
  ], pro && settings.icon_pack === "pro" ? "pro" : "free");
  if (!pro) pack.options[1]!.disabled = true;
  const families: Record<string, string> = { classic: t("Klasyczny"), duotone: "Duotone", sharp: "Sharp", "sharp-duotone": "Sharp Duotone" };
  const weights: Record<string, string> = { solid: "Solid", regular: "Regular", light: "Light", thin: "Thin" };
  const style = el("select", { className: "input" }, ...Object.entries(families).map(([family, name]) => el("optgroup", { attrs: { label: name } },
    ...ICON_STYLE_IDS.filter((id) => splitIconStyle(id)?.family === family).map((id) => el("option", {
      text: `${name} · ${weights[splitIconStyle(id)!.weight]}`, attrs: { value: id, disabled: !offered.has(id) }
    })))));
  style.value = settings.icon_style && offered.has(settings.icon_style) ? settings.icon_style : DEFAULT_ICON_STYLE;
  const preview = el("div", { className: "icon-preview", attrs: { "aria-hidden": "true" } },
    ...SAMPLES.map((name) => icon(name)),
    el("span", { className: "icon-preview__filled is-active" }, icon("heart")));
  const show = (): void => {
    style.disabled = pack.value !== "pro";
    const chosen = pack.value === "pro" ? style.value : "free";
    if (chosen === "free") preview.dataset.iconStyle = chosen;
    else void ensureProStylesheet().then((loaded) => { if (loaded) preview.dataset.iconStyle = chosen; });
  };
  pack.addEventListener("change", show);
  style.addEventListener("change", show);
  show();
  const heading = sectionHeading(t("Wygląd"), t("Ikony"), pro ? t("Styl Pro widzą wszyscy od następnego otwarcia strony. Solid wygląda jak Free.") : "", "h3");
  if (!pro) {
    heading.append(el("p", {}, t("Paczka Pro nie jest zainstalowana.") + " ",
      el("a", { text: t("Jak ją dodać (rozdział „Ikony”)"), attrs: { href: GUIDE, target: "_blank", rel: "noopener noreferrer" } })));
  }
  return {
    element: el("section", { className: "admin-settings__icons" }, heading,
      el("div", { className: "admin-settings__icon-fields" }, field(t("Zestaw ikon"), pack), field(t("Styl"), style)),
      preview),
    read: () => ({ icon_pack: pack.value === "pro" ? "pro" : "free", icon_style: style.value })
  };
}
