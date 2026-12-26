import { el } from "./dom";
import { ApiError, reach } from "./failure";
import { t } from "./i18n";

/** Why a file will not be saved, by the status the service answers with: a question about a file has no text in its answer. */
function refusal(status: number): string {
  if (status === 403) return t("Ten adres pobierania już wygasł. Naciśnij „Pobierz” jeszcze raz.");
  if (status === 404) return t("Tego pliku nie ma już na dysku serwera.");
  if (status === 429) return t("Masz już tyle pobrań naraz, na ile pozwala Twoja grupa. Spróbuj, gdy któreś się skończy.");
  return status === 503 ? t("Serwer jest teraz zajęty. Spróbuj ponownie za chwilę.") : "";
}

/** Hands a prepared file to the browser. It is asked about first: a refusal sent to the browser itself would take the place of the page, and of the music on it. */
export async function saveFile(url: string): Promise<void> {
  const answer = await reach(url, { method: "HEAD", cache: "no-store" });
  if (!answer.ok) throw new ApiError(answer.status, refusal(answer.status));
  const link = el("a", { attrs: { href: url, download: "" } });
  document.body.append(link);
  link.click();
  link.remove();
}
