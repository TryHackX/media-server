import { createCollection, failureText, getCollections, setCollectionItem } from "./api";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { icon } from "./icons";
import { t } from "./i18n";
import type { MediaItem, UserCollection } from "./types";

/** "Add to a playlist": one of one's own, made by hand (a smart one is computed and takes nothing), or a new one. */
export function openCollectionPicker(item: MediaItem): void {
  const kind = item.media_kind === "video" ? "movies" : "music";
  let playlists: UserCollection[] = [];
  const search = el("input", { className: "input", attrs: { type: "search", placeholder: t("Szukaj playlisty…"), "aria-label": t("Szukaj playlisty") } });
  const select = el("select", { className: "input", attrs: { "aria-label": t("Wybierz kolekcję") } });
  const feedback = el("span", { className: "form-status", attrs: { role: "status" } });
  const confirm = el("button", { className: "button button--primary", attrs: { type: "button", disabled: true } }, icon("check"), t("Dodaj"));
  const name = el("input", {
    className: "input", attrs: { type: "text", minlength: "2", maxlength: "191", placeholder: t("Nazwa nowej playlisty"), "aria-label": t("Nazwa nowej playlisty") }
  });
  const create = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("check"), t("Utwórz"));
  const dialog = createDialog({ title: t("Dodaj do kolekcji"), panelClass: "dialog__panel--compact" },
    el("div", { className: "collection-picker" },
      el("p", { text: t("Wybierz ręczną listę. Inteligentne listy są wyliczane automatycznie.") }),
      search,
      select,
      el("div", { className: "collection-picker__divider" }, el("span", { text: t("lub utwórz nową") })),
      el("div", { className: "collection-picker__create" }, name, create),
      feedback,
      el("div", { className: "collection-picker__actions" }, confirm)));

  const paint = (): void => {
    const needle = search.value.trim().toLocaleLowerCase("pl");
    const matching = playlists.filter((playlist) => playlist.name.toLocaleLowerCase("pl").includes(needle));
    select.replaceChildren(...matching.map((playlist) => el("option", { text: playlist.name, attrs: { value: playlist.id } })));
    confirm.disabled = matching.length === 0;
    feedback.textContent = matching.length > 0 ? "" : playlists.length > 0 ? t("Nie znaleziono ręcznej playlisty.") : t("Utwórz pierwszą playlistę poniżej.");
  };
  const load = async (): Promise<void> => {
    playlists = (await getCollections(kind, { namesOnly: true })).filter((playlist) => playlist.is_owned && !playlist.is_smart);
    paint();
  };

  confirm.addEventListener("click", () => {
    confirm.disabled = true;
    feedback.textContent = t("Dodawanie…");
    void setCollectionItem(Number(select.value), item.id, true)
      .then(() => {
        feedback.textContent = t("Dodano do kolekcji.");
        window.setTimeout(dialog.close, 650);
      })
      .catch((error: unknown) => {
        feedback.textContent = failureText(error, t("Nie udało się dodać do kolekcji."));
        confirm.disabled = false;
      });
  });
  create.addEventListener("click", () => {
    const wanted = name.value.trim();
    if (wanted.length < 2) {
      feedback.textContent = t("Nazwa playlisty musi mieć co najmniej 2 znaki.");
      name.focus();
      return;
    }
    create.disabled = true;
    feedback.textContent = t("Tworzenie playlisty…");
    void createCollection({ name: wanted, media_kind: kind, rules: null })
      .then(async (id) => {
        search.value = name.value = "";
        await load();
        select.value = String(id);
        feedback.textContent = t("Playlista utworzona. Naciśnij „Dodaj”, żeby od razu na nią trafiło.");
        document.dispatchEvent(new CustomEvent("media:collections-changed"));
      })
      .catch((error: unknown) => { feedback.textContent = failureText(error, t("Nie udało się utworzyć playlisty.")); })
      .finally(() => { create.disabled = false; });
  });
  name.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    create.click();
  });
  search.addEventListener("input", paint);
  dialog.open(search);
  feedback.textContent = t("Pobieranie…");
  void load().catch((error: unknown) => { feedback.textContent = failureText(error, t("Nie udało się pobrać playlist.")); });
}
