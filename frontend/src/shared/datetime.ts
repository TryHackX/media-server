/**
 * Times the bridge sends, read and written out for a person. An ISO 8601 one names an instant; one as the database
 * prints it (`2026-11-11 20:14:03`) is the server's wall clock, with no zone on it.
 */

const STAMP = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?)?\s*(Z|[+-]\d{2}(?::?\d{2})?)?$/i;

/** Milliseconds since the epoch, or NaN when the value is not a time. */
export function parseServerTime(value: string | null | undefined): number {
  if (typeof value !== "string") return Number.NaN;
  const match = STAMP.exec(value.trim());
  if (!match) return Number.NaN;
  const [, year, month, day, hour = "0", minute = "0", second = "0", fraction = "", zone] = match;
  const parts = [Number(year), Number(month) - 1, Number(day), Number(hour), Number(minute), Number(second)] as const;
  if (parts[1] < 0 || parts[1] > 11 || parts[2] < 1 || parts[2] > 31 || parts[3] > 23 || parts[4] > 59 || parts[5] > 60) return Number.NaN;
  const millis = fraction ? Math.round(Number(`0.${fraction}`) * 1000) : 0;
  if (zone === undefined) return new Date(...parts, millis).getTime();
  const utc = Date.UTC(...parts, millis);
  if (zone.toUpperCase() === "Z") return utc;
  const sign = zone.startsWith("-") ? -1 : 1;
  const digits = zone.slice(1).replace(":", "");
  const offsetMinutes = Number(digits.slice(0, 2)) * 60 + Number(digits.slice(2, 4) || "0");
  return utc - sign * offsetMinutes * 60_000;
}

const formatters = new Map<string, Intl.DateTimeFormat>();

/** How much of the time to write: the day alone, to the minute, or to the second (an audit trail). */
export type TimeDetail = boolean | "seconds";

function formatter(locale: string, detail: TimeDetail): Intl.DateTimeFormat {
  const key = `${locale}|${detail}`;
  let found = formatters.get(key);
  if (!found) {
    found = new Intl.DateTimeFormat(locale, detail === false
      ? { dateStyle: "medium" }
      : { dateStyle: "medium", timeStyle: detail === "seconds" ? "medium" : "short" });
    formatters.set(key, found);
  }
  return found;
}

/**
 * "11 lis 2026, 20:14" / "11 Nov 2026, 20:14", in the reader's own time zone. A value that is not a time comes
 * back as it was rather than as "Invalid Date".
 */
export function formatServerTime(value: string | null | undefined, locale: string, detail: TimeDetail = true): string {
  const stamp = parseServerTime(value);
  if (Number.isNaN(stamp)) return typeof value === "string" ? value.slice(0, detail === "seconds" ? 19 : 16).replace("T", " ") : "";
  return formatter(locale, detail).format(new Date(stamp));
}

/** Whole minutes from the value until `now` (negative: the value is in the future); NaN when it is not a time. */
export function minutesSince(value: string | null | undefined, now: number = Date.now()): number {
  const stamp = parseServerTime(value);
  return Number.isNaN(stamp) ? Number.NaN : Math.floor((now - stamp) / 60_000);
}

/** Whether the value names a moment that has passed. A value that is not a time has not passed. */
export function isPast(value: string | null | undefined, now: number = Date.now()): boolean {
  const stamp = parseServerTime(value);
  return !Number.isNaN(stamp) && stamp < now;
}

/**
 * Writes every `..._iso` twin of an answer over the field it belongs to, so that the pages go on reading
 * `created_at` and get a value nobody can misread.
 */
export function adoptIsoTimes<T>(answer: T): T {
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) {
      for (const item of node) walk(item);
      return;
    }
    if (node === null || typeof node !== "object") return;
    const record = node as Record<string, unknown>;
    for (const key of Object.keys(record)) {
      const value = record[key];
      if (key.endsWith("_iso")) {
        const plain = key.slice(0, -4);
        if (typeof value === "string" && plain !== "" && plain in record) record[plain] = value;
      } else if (value !== null && typeof value === "object") {
        walk(value);
      }
    }
  };
  walk(answer);
  return answer;
}
