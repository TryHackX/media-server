import { waitText } from "./format";
import { t } from "./i18n";

export class ApiError extends Error {
  /** Whether `message` is the bridge's own sentence about this request, as opposed to the generic text chosen here from the status code. */
  public readonly fromServer: boolean;

  public constructor(
    public readonly status: number,
    message?: string,
    public readonly code = "",
    retryAfter = 0
  ) {
    // The bridge writes its `message` in Polish, so it goes through the same dictionary as everything else: the
    // Polish text is the key, and an English interface gets English for the sentences we have translated.
    super(
      message
        ? [t(message), retryAfter > 0 ? waitText(retryAfter) : ""].filter(Boolean).join(" ")
        : status === 401
          ? t("Sesja wygasła. Zaloguj się ponownie.")
          : status === 429
            ? t("Przekroczono limit pobierania dla Twojego konta. Spróbuj ponownie później.")
            : status === 403
              ? t("Ta operacja jest niedostępna dla Twojego konta.")
              : t("Błąd komunikacji z serwerem")
    );
    this.fromServer = Boolean(message);
  }
}

/** Nobody answered: no network, or the server is down. A TypeError still, as fetch() throws it. */
class NoAnswerError extends TypeError {}

/** fetch(), except that "no answer" is an error of ours: the browser's own is a sentence in its language ("Failed to fetch"). */
export async function reach(url: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (error) {
    throw error instanceof TypeError ? new NoAnswerError(error.message) : error;
  }
}

export function isUnanswered(error: unknown): boolean {
  return error instanceof NoAnswerError;
}

/**
 * What to tell somebody after a request failed: the bridge's own reason when it gave one, otherwise the caller's
 * sentence for "this did not work", and before it that nobody answered, when nobody did.
 */
export function failureText(error: unknown, fallback: string): string {
  if (error instanceof NoAnswerError) return `${t("Brak połączenia z serwerem.")} ${fallback}`;
  return error instanceof ApiError && error.fromServer && error.message ? error.message : fallback;
}

/** A request given up on purpose (AbortController) — never something to report. */
export function isAborted(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
