import { formatBytes } from "../../shared/format";
import { t } from "../../shared/i18n";
import type { ActivityEntry, AdminUser, PermissionGroup } from "../../shared/types";

/** Names for what the trail records; an unknown event is shown as its key. Functions, so the names follow the account's language. */
export function eventNames(): Record<string, string> {
  return {
    "media.rating": t("Ocena lub ulubione"),
    "media.favorites": t("Ulubione dla wielu plików"),
    "media.genre": t("Gatunek dla wielu plików"),
    "media.corrections": t("Poprawki opisów wielu plików"),
    "media.metadata_override": t("Edycja tagów"),
    "media.metadata_restore": t("Przywrócenie tagów z pliku"),
    "media.artwork_override": t("Zmiana okładki utworu"),
    "media.artwork_remove": t("Usunięcie okładki utworu"),
    "collection.create": t("Utworzenie playlisty"),
    "collection.update": t("Zmiana playlisty"),
    "collection.delete": t("Usunięcie playlisty"),
    "backup.start": t("Kopia bazy i kluczy"),
    "collection.item": t("Zmiana zawartości playlisty"),
    "collection.share": t("Udostępnienie playlisty"),
    "collection.rating": t("Ocena playlisty"),
    "collection.export": t("Pobranie playlisty jako pliku"),
    "collection.artwork": t("Okładka playlisty"),
    "collection.artwork_remove": t("Usunięcie okładki playlisty"),
    "ratings.export": t("Pobranie ocen jako pliku"),
    "catalog.title_lookup": t("Decyzja o gatunku filmu"),
    "catalog.title_lookup_folder": t("Gatunek dla całego folderu"),
    "catalog.metadata_retry": t("Ponowny odczyt plików"),
    "user.register": t("Rejestracja"),
    "user.create": t("Utworzenie konta"),
    "user.update": t("Zmiana konta"),
    "user.delete": t("Usunięcie konta"),
    "user.activate": t("Aktywacja konta"),
    "user.activate_link": t("Aktywacja konta linkiem"),
    "user.password_change": t("Zmiana hasła"),
    "user.email_request": t("Prośba o zmianę adresu e-mail"),
    "user.email_change": t("Zmiana adresu e-mail"),
    "user.twofa_enable": t("Włączenie weryfikacji dwuetapowej"),
    "user.device_login": t("Logowanie kodem z telefonu"),
    "user.twofa_disable": t("Wyłączenie weryfikacji dwuetapowej"),
    "user.twofa_recovery": t("Nowe kody odzyskiwania"),
    "user.twofa_recovery_used": t("Logowanie kodem odzyskiwania"),
    "user.twofa_reset": t("Reset weryfikacji dwuetapowej przez administratora"),
    "profile.visibility": t("Widoczność profilu"),
    "session.revoke": t("Wylogowanie urządzenia"),
    "group.create": t("Utworzenie grupy"),
    "group.update": t("Zmiana grupy"),
    "group.delete": t("Usunięcie grupy"),
    "user.password_link": t("Link do nowego hasła"),
    "user.password_by_link": t("Nowe hasło z linku"),
    "guest_link.create": t("Nowy link dla gościa"),
    "guest_link.revoke": t("Wycofanie linku dla gościa"),
    "settings.update": t("Zmiana ustawień"),
    "stepup.pause": t("Pauza za zbyt wiele żądań"),
    "stepup.block": t("Blokada za zbyt wiele żądań"),
    "stepup.release": t("Zdjęcie pauzy lub blokady")
  };
}

function detailNames(): Record<string, string> {
  return {
    username: t("nazwa"), name: t("nazwa"), description: t("opis"), role: t("rola"), permission_group_id: t("grupa"), is_active: t("aktywne"),
    disabled: t("zablokowane"), password_changed: t("nowe hasło"), was_pending: t("czekało na aktywację"), was_disabled: t("było zablokowane"),
    rating: t("ocena"), favorite: t("ulubione"), public: t("publiczny"), shared: t("udostępniona"), smart: t("inteligentna"), rules: t("reguły"), items: t("pozycje"),
    entries: t("pozycje"), format: t("format"), included: t("dodano"), title: t("tytuł"), artist: t("wykonawca"), album: t("album"), genre: t("gatunek"),
    year: t("rok"), folder: t("folder"), works: t("tytuły"), files: t("pliki"), jobs: t("pliki"), bytes: t("rozmiar"), days: t("dni"),
    media_item_id: t("plik"), media_kind: t("rodzaj"), status: t("stan"), context: t("co"), count: t("ile razy"), max_downloads: t("limit pobrań"), members_moved: t("przeniesione konta"), closed: t("zamknięte sesje"), minutes: t("minuty"), left: t("zostało kodów")
  };
}

function targetNames(): Record<string, string> {
  return {
    media_item: t("plik"), collection: t("playlista"), user_collection: t("playlista"), directory: t("folder"), user: t("konto"), group: t("grupa"),
    application: t("ustawienia"), guest_link: t("link dla gościa"), media_title_lookup: t("tytuł")
  };
}

/** What the numbers in the trail stand for, as far as it is still known. */
export interface Known {
  users: ReadonlyArray<Pick<AdminUser, "id" | "username">>;
  groups: ReadonlyArray<Pick<PermissionGroup, "id" | "name">>;
}

export function describeTarget(entry: ActivityEntry, known: Known): string {
  const id = entry.target_id;
  const name = entry.target_type === "user" ? known.users.find((user) => String(user.id) === id)?.username
    : entry.target_type === "group" ? known.groups.find((group) => String(group.id) === id)?.name : undefined;
  if (name !== undefined) return name;
  const kind = targetNames()[entry.target_type] ?? entry.target_type;
  return id && entry.target_type !== "application" ? `${kind} #${id}` : kind;
}

export function describeDetails(entry: ActivityEntry, known: Known): string {
  const names = detailNames();
  const say = (key: string, value: unknown): string => {
    if (typeof value === "object" && value !== null && "from" in value && "to" in value) return `${say(key, value.from)} → ${say(key, value.to)}`;
    if (typeof value === "boolean") return value ? t("tak") : t("nie");
    if (value === null || value === "") return "—";
    if (key === "permission_group_id" || key === "moved_to") return known.groups.find((group) => group.id === value)?.name ?? `#${String(value)}`;
    if (key === "bytes" && typeof value === "number") return formatBytes(value);
    if (key === "media_item_id") return `#${String(value)}`;
    if (key === "media_kind") return value === "movies" ? t("filmy") : t("muzyka");
    return typeof value === "object" ? JSON.stringify(value) : String(value);
  };
  return Object.entries(entry.details ?? {}).map(([key, value]) => `${names[key] ?? key}: ${say(key, value)}`).join(" · ");
}
