/**
 * Interface language. The Polish text is the key, so a text nobody translated is shown in Polish. Placeholders are
 * named and written in braces: `t("Odtworzono {count}×", { count })`; one without a value stays visible, because a
 * `{count}` on the screen gets reported.
 */

export type Language = "pl" | "en";

export const LANGUAGES: Language[] = ["pl", "en"];

/** Polish stays the default for accounts that never chose. */
export const DEFAULT_LANGUAGE: Language = "pl";

/** For a page with no account to ask: the first language of the browser's that there is, English for everybody else. */
export function visitorLanguage(): Language {
  return navigator.languages.map((language) => language.slice(0, 2).toLowerCase()).find(isLanguage) ?? "en";
}

/** How numbers and dates are written in the reader's language. */
export function currentLocale(): string {
  return active === "en" ? "en-GB" : "pl-PL";
}

export function isLanguage(value: unknown): value is Language {
  return value === "pl" || value === "en";
}

/** The English words, in the parts they are fetched in: what every page has, the administrator's panel, the visualizers. */
const english = {
  pages: () => import("./i18n-en/pages"),
  admin: () => import("./i18n-en/admin"),
  visualizers: () => import("./i18n-en/visualizers")
};
type Part = keyof typeof english;

/** The words of each language by their Polish source text. Until a part has come, English reads as Polish there. */
const dictionaries: Record<Language, Record<string, string>> = { pl: {}, en: {} };
const wanted = new Set<Part>(["pages"]);
const requests = new Map<Part, Promise<void>>();

/** Hand a language more words. The application fetches them (`loadLanguage`, `needWords`); a test imports the file and calls this. */
export function provideDictionary(language: Language, words: Readonly<Record<string, string>>): void {
  Object.assign(dictionaries[language], words);
}

function fetchEnglish(part: Part): Promise<void> {
  let request = requests.get(part);
  if (!request) {
    request = english[part]().then(
      (module) => provideDictionary("en", module.default),
      // Not kept, so the next page asks again; meanwhile the interface is Polish rather than broken.
      () => { requests.delete(part); }
    );
    requests.set(part, request);
  }
  return request;
}

/** For a part of the interface fetched by itself: its words come before the first thing it draws, and after a change of language too. */
export async function needWords(...parts: Part[]): Promise<void> {
  for (const part of parts) wanted.add(part);
  if (active === "en") await Promise.all(parts.map(fetchEnglish));
}

/**
 * Start fetching a language's words without waiting for them — for a caller
 * that expects the language (the one this browser used last) before it knows.
 */
export function preloadLanguage(value: unknown): void {
  if (value === "en") void fetchEnglish("pages");
}

/**
 * Switch to a language and wait until its words are here. Everything is
 * translated as it is drawn, so this comes before the first thing drawn.
 * Never fails: words that could not be fetched leave the Polish in place.
 */
export async function loadLanguage(value: unknown): Promise<Language> {
  const language = setLanguage(value);
  if (language === "en") await Promise.all([...wanted].map(fetchEnglish));
  return language;
}

let active: Language = DEFAULT_LANGUAGE;

/**
 * Anything unrecognised falls back to the default rather than blanking the interface.
 * Only switches: the application calls `loadLanguage`, which also has the words fetched.
 */
export function setLanguage(value: unknown): Language {
  active = isLanguage(value) ? value : DEFAULT_LANGUAGE;
  return active;
}

export function currentLanguage(): Language {
  return active;
}

/**
 * Translate, then fill named placeholders.
 *
 * @param text Polish source text, which doubles as the dictionary key
 * @param values values for `{name}` placeholders, if the text has any
 */
export function t(text: string, values?: Record<string, string | number>): string {
  const translated = dictionaries[active][text] ?? text;
  if (!values) return translated;
  return translated.replace(/\{([a-z_][a-z0-9_]*)\}/gi, (placeholder, name: string) => {
    const value = values[name];
    return value === undefined ? placeholder : String(value);
  });
}

/**
 * The three Polish forms a noun takes after a number, each one a source text.
 *
 * `one` is for exactly 1 ("1 plik"), `few` for 2–4, 22–24 and so on ("2 pliki"),
 * `many` for everything else, 12–14 included ("5 plików", "12 plików").
 */
interface PluralForms {
  one: string;
  few: string;
  many: string;
}

const pluralRules = new Map<Language, Intl.PluralRules>();

function pluralCategory(count: number): Intl.LDMLPluralRule {
  let rules = pluralRules.get(active);
  if (!rules) {
    rules = new Intl.PluralRules(currentLocale());
    pluralRules.set(active, rules);
  }
  return rules.select(count);
}

/**
 * Text that depends on a number — `tn(3, { one: "{count} plik", few: "{count} pliki", many: "{count} plików" })`.
 * The forms are Polish source text like every other key; English needs two of them, so it reads the translation of
 * `one` for exactly one and of `many` for everything else, and the `few` form never has to be translated at all.
 */
export function tn(count: number, forms: PluralForms, values?: Record<string, string | number>): string {
  const category = pluralCategory(count);
  const source = category === "one" ? forms.one : active === "pl" && category === "few" ? forms.few : forms.many;
  return t(source, { count: count.toLocaleString(currentLocale()), ...values });
}
