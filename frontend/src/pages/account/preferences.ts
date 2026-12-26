import { failureText, saveUserPreferences } from "../../shared/api";
import { deviceName, ownDeviceLabel, setDeviceLabel } from "../../shared/device-label";
import { el } from "../../shared/dom";
import { checkbox, choice, field, toggle } from "../../shared/fields";
import { LANGUAGES, t, tn, type Language } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { viewTransition } from "../../shared/motion";
import { MOST_RESERVE_MB, RESERVE_MINUTES, chosenReserve, reserveMegabytes, type ReserveMinutes } from "../../shared/music-reserve";
import { defaultDeviceLabel } from "../../shared/queue-sync";
import { THEMES, applyTheme, currentTheme, rememberTheme, type Theme } from "../../shared/theme";
import { defaultUserPreferences, type SessionResponse, type UserPreferences } from "../../shared/types";
import { languageName } from "../../shared/viewer/tracks";

/** A panel with a few fields and one button that saves them; `save` answers with what to say. */
function settingsPanel(title: string, copy: string, fields: HTMLElement[], save: () => string | Promise<string>): HTMLElement {
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz"));
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const form = el("form", { className: "account-preferences" },
    el("div", { className: "account-preferences__options" }, ...fields),
    el("div", { className: "account-panel__actions" }, submit, status));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = t("Zapisywanie…");
    Promise.resolve().then(save)
      .then((said) => { status.textContent = said; }, (error: unknown) => { status.textContent = failureText(error, t("Nie udało się zapisać ustawień.")); })
      .finally(() => { submit.disabled = false; });
  });
  return el("article", { className: "panel account-panel" },
    el("div", { className: "account-panel__heading" }, el("h2", { text: title })),
    el("p", { className: "muted", text: copy }),
    form);
}

/**
 * The colour theme: a sample of each, drawn in its own colours. Pressing one
 * changes the page at once and saves it with the account; it is kept in this
 * browser too, for the first frame of the next visit (public/theme-boot.js).
 */
export function themePanel(session: SessionResponse): HTMLElement {
  const described: Record<Theme, { name: string; hint: string }> = {
    emerald: { name: t("Szmaragd"), hint: t("Grafit i zielony akcent — motyw, od którego wszystko się zaczęło.") },
    blue: { name: t("Estoril Blue"), hint: t("Głęboki granat, błękitny akcent i światło ambient.") }
  };
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const options = new Map<Theme, HTMLButtonElement>();
  const mark = (active: Theme): void => {
    for (const [theme, button] of options) {
      button.setAttribute("aria-checked", String(theme === active));
      // One stop for Tab; the arrows move inside the group, as in any set of radio buttons.
      button.tabIndex = theme === active ? 0 : -1;
    }
  };
  let request = 0;
  const choose = (theme: Theme): void => {
    if (theme === currentTheme() && session.preferences?.theme === theme) return;
    const current = ++request;
    void viewTransition(() => {
      applyTheme(theme);
      mark(theme);
    }, "theme");
    rememberTheme(theme, true);
    status.textContent = t("Zapisywanie…");
    void saveUserPreferences({ theme })
      .then((saved) => {
        session.preferences = saved;
        if (current !== request) return;
        const kept = saved.theme === theme;
        rememberTheme(theme, !kept);
        status.textContent = kept
          ? t("Zapisano — motyw należy do konta i obowiązuje na każdym urządzeniu.")
          : t("Zapisano na tym urządzeniu.");
      })
      .catch((error: unknown) => {
        if (current === request) status.textContent = failureText(error, t("Nie udało się zapisać motywu na koncie — zostaje na tym urządzeniu."));
      });
  };
  const group = el("div", { className: "theme-picker", attrs: { role: "radiogroup", "aria-label": t("Motyw interfejsu") } });
  for (const theme of THEMES) {
    const copy = described[theme];
    const button = el(
      "button",
      { className: "theme-option", attrs: { type: "button", role: "radio" }, dataset: { themeOption: theme } },
      // A miniature of the interface, in this theme's own tokens whatever the page is in.
      el(
        "span",
        { className: "theme-option__preview", attrs: { "aria-hidden": "true" }, dataset: { theme } },
        el("span", { className: "theme-option__line" }),
        el("span", { className: "theme-option__side" }, el("span", {}), el("span", {}), el("span", {})),
        el(
          "span",
          { className: "theme-option__main" },
          el("span", { className: "theme-option__card" }),
          el("span", { className: "theme-option__card" }),
          el("span", { className: "theme-option__card" }),
          el("span", { className: "theme-option__dock" }, el("span", { className: "theme-option__play" }), el("span", { className: "theme-option__progress" }))
        )
      ),
      el(
        "span",
        { className: "theme-option__copy" },
        el("strong", { text: copy.name }),
        el("small", { text: copy.hint })
      ),
      el("span", { className: "theme-option__check", attrs: { "aria-hidden": "true" } }, icon("check"))
    ) as HTMLButtonElement;
    button.addEventListener("click", () => choose(theme));
    options.set(theme, button);
    group.append(button);
  }
  group.addEventListener("keydown", (event) => {
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (step === 0) return;
    event.preventDefault();
    const order = [...THEMES];
    const from = order.indexOf(currentTheme());
    const next = order[(from + step + order.length) % order.length] ?? order[0]!;
    choose(next);
    options.get(next)?.focus();
  });
  mark(currentTheme());
  return el("article", { className: "panel account-panel account-panel--theme" },
    el("div", { className: "account-panel__heading" }, el("h2", { text: t("Motyw") })),
    el("p", { className: "muted", text: t("Kolory interfejsu. Zmiana działa od razu i jest zapisywana na koncie.") }),
    group,
    status
  );
}

/** Kept with the account. The page is loaded again: every word is put in place when its part is built. */
export function languagePanel(session: SessionResponse): HTMLElement {
  const names: Record<Language, string> = { pl: t("Polski"), en: t("Angielski") };
  const language = choice(LANGUAGES.map((code) => [code, names[code]] as const), session.preferences?.language ?? defaultUserPreferences.language);
  return settingsPanel(
    t("Język interfejsu"),
    t("Wybierz język menu i komunikatów. Ustawienie należy do konta, więc obowiązuje na każdym urządzeniu."),
    [field(t("Język"), language)],
    async () => {
      await saveUserPreferences({ language: language.value as Language });
      window.location.reload();
      return t("Zapisano — interfejs używa nowego języka.");
    });
}

/** What the lists of languages offer, the ones a household meets most often first. */
const FILM_LANGUAGES = ["pol", "eng", "ger", "fre", "spa", "ita", "cze", "slo", "ukr", "rus", "hun", "dut", "swe", "nor", "dan", "fin", "por", "tur", "jpn", "kor", "chi", "ara", "hin", "heb"];

/** The languages a film starts in. */
export function filmsPanel(session: SessionResponse): HTMLElement {
  const current = session.preferences?.tracks ?? { audio: "", subtitles: "" };
  const languages = (none: string): [string, string][] => [["", none], ...FILM_LANGUAGES.map((code): [string, string] => [code, languageName(code)])];
  const audio = choice(languages(t("Pierwszy w pliku")), current.audio);
  const subtitles = choice(languages(t("Wyłączone")), current.subtitles);
  const asks = checkbox(session.preferences?.still_watching !== false);
  return settingsPanel(
    t("Filmy"),
    t("Język, od którego zaczyna się każdy film, jeśli go ma. Napisy włączają się same, gdy dźwięk jest w innym języku. To, co wybierzesz w odcinku serialu, obowiązuje w następnych."),
    [field(t("Dźwięk"), audio), field(t("Napisy"), subtitles), toggle(asks, t("Po trzech odcinkach bez naciśnięcia zapytaj, czy nadal oglądam"))],
    async () => {
      session.preferences = await saveUserPreferences({ tracks: { audio: audio.value, subtitles: subtitles.value }, still_watching: asks.checked });
      return t("Zapisano. Obowiązuje od następnego filmu.");
    });
}

/** What this browser is called on the account's other devices. The name belongs to the device, so it stays in this browser. */
export function devicePanel(): HTMLElement {
  const recognised = deviceName(defaultDeviceLabel());
  const name = el("input", { className: "input", attrs: { type: "text", maxlength: 64, autocomplete: "off", spellcheck: "false", placeholder: recognised, value: ownDeviceLabel() } });
  return settingsPanel(
    t("To urządzenie"),
    t("Pod tą nazwą widzą je Twoje pozostałe urządzenia w kolejce, na liście „Na innych urządzeniach”. Nazwa zostaje w tej przeglądarce; puste pole przywraca nazwę rozpoznaną z przeglądarki: {name}.", { name: recognised }),
    [field(t("Nazwa tego urządzenia"), name)],
    () => {
      // Shown back as stored: one line, at most what the server keeps.
      name.value = setDeviceLabel(name.value);
      return name.value
        ? t("Zapisano. Inne urządzenia widzą teraz „{name}”.", { name: name.value })
        : t("Przywrócono nazwę rozpoznaną z przeglądarki: {name}.", { name: recognised });
    });
}

/** What the others of the house are shown. */
export function privacyPanel(session: SessionResponse): HTMLElement {
  const uncounted = checkbox(session.preferences?.uncounted === true);
  return settingsPanel(
    t("Prywatność"),
    t("Półka „Popularne w domu” i listy według odtworzeń innych pokazują, co ostatnio grało w domu, bez podawania, kto. Możesz się z nich wypisać. Wspólny licznik odtworzeń przy tytule dalej je liczy."),
    [toggle(uncounted, t("Nie uwzględniaj mnie w popularnych i statystykach innych"))],
    async () => {
      session.preferences = await saveUserPreferences({ uncounted: uncounted.checked });
      return uncounted.checked ? t("Zapisano. Inni nie zobaczą już Twoich odtworzeń.") : t("Zapisano. Twoje odtworzenia znów się liczą.");
    });
}

/** Other people's presets come under names of their own. A guest has no such choice: the panel never shows them. */
export function visualizerPanel(session: SessionResponse): HTMLElement {
  const hidden = checkbox(session.preferences?.hide_rude_presets === true);
  return settingsPanel(
    t("Wizualizacje"),
    t("Kilkaset presetów z obcych paczek ma wulgarne nazwy. Gościom nie pokazujemy ich nigdy, a Ty możesz je ukryć także u siebie."),
    [toggle(hidden, t("Ukryj presety o wulgarnych nazwach"))],
    async () => {
      session.preferences = await saveUserPreferences({ hide_rude_presets: hidden.checked });
      return hidden.checked ? t("Zapisano. Nie będzie ich na liście, w wyszukiwarce ani w Auto.") : t("Zapisano. Znów są na liście.");
    });
}

/** How music is played, and what the queue shows beside a track. Kept with the account, so the phone and the computer agree. */
export function queuePanel(session: SessionResponse, onSaved: () => void): HTMLElement {
  const current = { ...defaultUserPreferences.queue, ...session.preferences?.queue };
  const level = checkbox(session.preferences?.level_loudness !== false);
  const reserve = choice(RESERVE_MINUTES.map((minutes) => [
    String(minutes),
    minutes === 0 ? t("Bez limitu") : tn(minutes, { one: "{count} minuta", few: "{count} minuty", many: "{count} minut" })
  ] as const), String(chosenReserve(session.preferences)));
  const size = el("span", { className: "field__hint", attrs: { role: "status" } });
  const showSize = (): void => {
    const minutes = Number(reserve.value) as ReserveMinutes;
    const { mp3, flac } = reserveMegabytes(minutes);
    size.textContent = `${minutes === 0
      ? t("Przeglądarka może od razu pobrać cały utwór, a trzygodzinny mix w MP3 to ponad 400 MB.")
      : t("Tyle muzyki przeglądarka może mieć pobrane naprzód: około {mp3} MB przy MP3 i {flac} MB przy FLAC, nigdy więcej niż {most} MB.", { mp3, flac, most: MOST_RESERVE_MB })
    } ${t("W sieci komórkowej i przy oszczędzaniu danych to zawsze minuta, jeśli przeglądarka je rozpozna.")}`;
  };
  reserve.addEventListener("change", showSize);
  showSize();
  const index = checkbox(current.index);
  const favorite = checkbox(current.favorite);
  const rating = choice([["own", t("Moja ocena")], ["average", t("Średnia ocena")], ["none", t("Bez oceny")]], current.rating);
  return settingsPanel(
    t("Muzyka i kolejka"),
    t("Głośniejsze nagrania grają ciszej, żeby nie sięgać po głośność przy każdym utworze. Na iPhonie głośnością rządzi system. Poniżej wybierz, co lista kolejki pokazuje obok tytułu."),
    [toggle(level, t("Wyrównuj głośność utworów")), el("div", { className: "account-preferences__wide" }, field(t("Zapas muzyki"), reserve), size), toggle(index, t("Numer pozycji")), toggle(favorite, t("Znacznik ulubionych")), field(t("Ocena"), rating)],
    async () => {
      session.preferences = await saveUserPreferences({
        level_loudness: level.checked,
        music_reserve: Number(reserve.value),
        queue: { index: index.checked, favorite: favorite.checked, rating: rating.value as UserPreferences["queue"]["rating"] }
      });
      onSaved();
      return t("Zapisano. Obowiązuje od razu, a zapas od następnego utworu.");
    });
}
