import { createCollection, failureText, getCollections, setCollectionItems, type PickedItems } from "./api";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { icon } from "./icons";
import { t, tn } from "./i18n";
import { showToast } from "./toast";
import type { LibraryKind, MediaItem, UserCollection } from "./types";

export function addToCollection(item: MediaItem): void {
  openCollectionPicker(item.media_kind === "video" ? "movies" : "music", { media_item_ids: [item.id] });
}

/** "Add to a playlist": one of one's own, made by hand (a smart one is computed and takes nothing), or a new one. */
export function openCollectionPicker(kind: LibraryKind, what: PickedItems): void {
  let playlists: UserCollection[] = [];
  const search = el("input", { className: "input", attrs: { type: "search", placeholder: t("Szukaj playlisty…"), "aria-label": t("Szukaj playlisty") } });
  const select = el("select", { className: "input", attrs: { "aria-label": t("Wybierz kolekcję") } });
  const feedback = el("span", { className: "form-status", attrs: { role: "status" } });
  const confirm = el("button", { className: "button button--primary", attrs: { type: "button", disabled: true } }, icon("check"), t("Dodaj"));
  const name = el("input", {
    className: "input", attrs: { type: "text", minlength: "2", maxlength: "191", placeholder: t("Nazwa nowej playlisty"), "aria-label": t("Nazwa nowej playlisty") }
  });
  const create = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("check"), t("Utwórz i dodaj"));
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

  const add = async (id: number, list: string): Promise<void> => {
    const changed = await setCollectionItems(id, what, true);
    dialog.close();
    if (changed.length === 0) {
      showToast(t("Wszystko to jest już na liście „{name}”.", { name: list }));
      return;
    }
    showToast(tn(changed.length, {
      one: "Dodano {count} pozycję do listy „{name}”.", few: "Dodano {count} pozycje do listy „{name}”.", many: "Dodano {count} pozycji do listy „{name}”."
    }, { name: list }), "success", {
      label: t("Cofnij"),
      run: () => void setCollectionItems(id, { media_item_ids: changed }, false)
        .catch((error: unknown) => showToast(failureText(error, t("Nie udało się cofnąć zmiany.")), "error"))
    });
  };
  confirm.addEventListener("click", () => {
    confirm.disabled = true;
    feedback.textContent = t("Dodawanie…");
    add(Number(select.value), select.selectedOptions[0]?.text ?? "").catch((error: unknown) => {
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
      .then((id) => {
        document.dispatchEvent(new CustomEvent("media:collections-changed"));
        return add(id, wanted);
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
