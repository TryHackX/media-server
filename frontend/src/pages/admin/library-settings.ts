import { failureText, saveAdminSettings } from "../../shared/api";
import { el } from "../../shared/dom";
import { checkbox, choice, field, fieldChanges, numberInput, numberValue, toggle } from "../../shared/fields";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData, CompatibilityAudioProfile, CompatibilityVideoProfile, LibrarySort } from "../../shared/types";
import { iconSettings } from "./icon-settings";
import { outcomeLine, sectionHeading, sectionPanel, type Panel, type Section } from "./parts";
import { visualizerOrder } from "./visualizer-order";

/** A list whose chosen entry is explained under it. */
function explained<T extends string>(label: string, chosen: T, options: ReadonlyArray<readonly [T, string, string]>): { element: HTMLElement; read(): T } {
  const select = choice(options.map(([value, text]) => [value, text] as const), chosen);
  const note = el("p", { className: "admin-settings__note" });
  const explain = (): void => { note.textContent = options.find(([value]) => value === select.value)?.[2] ?? ""; };
  select.addEventListener("change", explain);
  explain();
  return { element: el("div", { className: "admin-settings__explained" }, field(label, select), note), read: () => select.value as T };
}

export function librarySettingsSection(panel: Panel, { settings }: AdminData): Section {
  const sorts: Array<[LibrarySort, string]> = [
    ["path_asc", t("Po kolei, jak w folderze")],
    ["title_asc", t("Nazwa A–Z")],
    ["title_desc", t("Nazwa Z–A")],
    ["plays_desc", t("Najwięcej odtworzeń")],
    ["rating_desc", t("Najwyższa średnia ocena")],
    ["rating_count_desc", t("Najwięcej ocen")],
    ["size_desc", t("Największy rozmiar")],
    ["duration_desc", t("Najdłuższe")],
    ["duration_asc", t("Najkrótsze")],
    ["random", t("Losowo (foldery)")]
  ];
  const musicSort = choice(sorts, settings.music_sort);
  const moviesSort = choice(sorts, settings.movies_sort);
  const pageSize = numberInput(settings.account_page_size, 10, 100, 5);
  const threshold = numberInput(settings.playback_threshold_percent, 1, 100);
  const buffer = numberInput(settings.video_buffer_seconds ?? 60, 0, 600, 10);
  const audioRoom = numberInput(settings.audio_cache_gb ?? 10, 0, 1000);
  const dockFolds = checkbox(settings.dock_collapse_desktop === true);
  const sound = explained<CompatibilityAudioProfile>(t("Dźwięk filmów w trybie zgodnym"), settings.compatibility_audio_profile, [
    ["stereo_low", t("Stereo AAC 128 kb/s — mniejszy transfer"), t("Najmniej danych, niższa jakość.")],
    ["stereo_standard", t("Stereo AAC 192 kb/s — najlepsza zgodność"), t("Gra wszędzie. Dobry wybór, jeśli nie wiesz, co wybrać.")],
    ["stereo_high", t("Stereo AAC 320 kb/s — wyższa jakość"), t("Więcej danych, lepsza jakość.")],
    ["surround_aac", t("Wielokanałowy AAC do 512 kb/s — eksperymentalny"), t("Zostawia kanały z pliku, na przykład 5.1. Niektóre przeglądarki i telewizory tego nie zagrają.")]
  ]);
  const picture = explained<CompatibilityVideoProfile>(t("Obraz filmów w trybie zgodnym"), settings.compatibility_video_profile, [
    ["native_copy", t("Taki jak w pliku"), t("Obraz idzie bez zmian (HEVC, H.264, AV1, VP9), serwer przerabia tylko dźwięk. Prawie nie obciąża komputera.")],
    ["h264_fallback", t("Zawsze H.264"), t("Serwer przerabia obraz na H.264. Obciąża komputer, ale zadziała tam, gdzie przeglądarka nie zna obrazu z pliku.")]
  ]);
  const icons = iconSettings(settings);
  const order = visualizerOrder(settings, (id) => void panel.player.previewVisualizer(id));

  const outcome = outcomeLine();
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz ustawienia"));
  const form = el("form", { className: "admin-settings" },
    el("div", { className: "admin-settings__grid" },
      field(t("Domyślne sortowanie muzyki"), musicSort),
      field(t("Domyślne sortowanie filmów"), moviesSort),
      field(t("Pozycji na stronę konta"), pageSize),
      field(t("Próg zaliczenia odtworzenia (%)"), threshold)),
    el("div", { className: "admin-settings__grid admin-settings__grid--wide" },
      sound.element,
      picture.element,
      el("div", { className: "admin-settings__explained" },
        field(t("Zapas filmu w trybie zgodnym (s)"), buffer),
        el("p", { className: "admin-settings__note", text: t("Ile sekund filmu pobierać z wyprzedzeniem, żeby krótkie zwolnienie sieci nie zatrzymało obrazu. 0 wyłącza zapas. Telefon z małą pamięcią może wziąć mniej.") })),
      el("div", { className: "admin-settings__explained" },
        field(t("Miejsce na utwory zamienione dla przeglądarek (GB)"), audioRoom),
        el("p", { className: "admin-settings__note", text: t("Utworów WMA, AIFF, WavPack, APE i ALAC większość przeglądarek nie zna. Serwer zamienia je przy pierwszym odtworzeniu i trzyma gotowe, około 2 MB na minutę. Najdawniej słuchane ustępują nowym. 0 wyłącza zamianę. Pobieranie zawsze daje oryginał.") })),
      el("div", { className: "admin-settings__explained" },
        toggle(dockFolds, t("Pozwól zwijać odtwarzacz także na komputerze")),
        el("p", { className: "admin-settings__note", text: t("Na telefonie odtwarzacz zawsze można zwinąć do jednej linii.") }))),
    icons.element,
    el("section", { className: "admin-settings__visualizers" },
      sectionHeading(t("Odtwarzacz"), t("Kolejność wizualizacji"), t("Ułóż listę, włącz wybrane efekty i uruchom podgląd bez opuszczania panelu."), "h3"),
      order.element),
    el("div", { className: "admin-settings__actions" }, submit, outcome.element));
  const changes = fieldChanges(form);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    outcome.say(t("Zapisywanie…"));
    // Only what stands on this tab: the security tab is saved by its own form.
    void saveAdminSettings({
      music_sort: musicSort.value as LibrarySort,
      movies_sort: moviesSort.value as LibrarySort,
      account_page_size: numberValue(pageSize, 20),
      playback_threshold_percent: numberValue(threshold, 15),
      video_buffer_seconds: Math.round(numberValue(buffer, 60)),
      audio_cache_gb: Math.round(numberValue(audioRoom, 10)),
      dock_collapse_desktop: dockFolds.checked,
      compatibility_audio_profile: sound.read(),
      compatibility_video_profile: picture.read(),
      ...icons.read(),
      ...order.read()
    }).then((saved) => {
      changes.keep();
      panel.settingsSaved(saved);
      outcome.say(t("Ustawienia zapisane."), "success");
    }).catch((error: unknown) => outcome.say(failureText(error, t("Nie udało się zapisać ustawień.")), "error"))
      .finally(() => { submit.disabled = false; });
  });

  return {
    element: sectionPanel(
      sectionHeading(t("Konfiguracja"), t("Ustawienia biblioteki i odtwarzacza"), t("Obowiązują wszystkich. Co komu wolno, ustawia się w sekcji Grupy.")),
      form),
    unsaved: () => changes.changed()
  };
}
