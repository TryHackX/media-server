import { formatServerTime, type TimeDetail } from "./datetime";
import { currentLocale, t, tn } from "./i18n";

/** Number formatting follows the interface language, not the browser. */

/**
 * A time the bridge sent, written for the reader: "11 lis 2026, 20:14" in a
 * Polish interface, "11 Nov 2026, 20:14" in an English one, in the reader's own
 * time zone (datetime.ts says how the two shapes the bridge sends are read).
 */
export function formatDateTime(value: string | null | undefined, detail: TimeDetail = true): string {
  return formatServerTime(value, currentLocale(), detail);
}

/** A whole number grouped the way the interface language writes it: "12 982" or "12,982". */
export function formatCount(value: number): string {
  return value.toLocaleString(currentLocale());
}

/** Stars as they are said: "4,5" or "4.5", always with one place. */
export function formatRating(value: number): string {
  return value.toLocaleString(currentLocale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

export function formatBytes(value: number | null): string {
  if (value === null || value < 0) {
    return t("Rozmiar nieznany");
  }
  const units = ["B", "KB", "MB", "GB", "TB"];
  let amount = value;
  let unit = 0;
  while (amount >= 1024 && unit < units.length - 1) {
    amount /= 1024;
    unit += 1;
  }
  return `${amount.toLocaleString(currentLocale(), { maximumFractionDigits: unit === 0 ? 0 : 1 })} ${units[unit]}`;
}

/** The largest budget the server takes for a guest link; the form offers it as "no limit". */
export const NO_DOWNLOAD_LIMIT = 10_000;

/** What a guest link allows; none at all is a real answer ("listening only"). */
export function downloadsText(used: number, allowed: number): string {
  if (allowed === 0) return t("Bez pobierania");
  return allowed >= NO_DOWNLOAD_LIMIT ? t("Pobierać można bez limitu") : t("Pobrania: {used} z {max}", { used: formatCount(used), max: formatCount(allowed) });
}

/** Rounded up, so that the try works. */
export function waitText(seconds: number): string {
  if (seconds < 60) return t("Spróbuj ponownie za chwilę.");
  const minutes = Math.ceil(seconds / 60);
  if (minutes < 100) return tn(minutes, { one: "Spróbuj ponownie za minutę.", few: "Spróbuj ponownie za {count} minuty.", many: "Spróbuj ponownie za {count} minut." });
  const hours = Math.ceil(minutes / 60);
  if (hours < 20) return tn(hours, { one: "Spróbuj ponownie za godzinę.", few: "Spróbuj ponownie za {count} godziny.", many: "Spróbuj ponownie za {count} godzin." });
  return t("Spróbuj ponownie jutro.");
}

/** A time on a player's bar, in seconds: "3:07", "1:02:45". */
export function formatClock(seconds: number): string {
  return formatDuration(Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) * 1000 : 0);
}

export function formatDuration(value: number | null): string {
  if (value === null || value < 0) {
    return t("Czas nieznany");
  }
  const totalSeconds = Math.round(value / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${minutes}:${String(seconds).padStart(2, "0")}`;
}

