import { correctMany, failureText, setFavorites, type Correction } from "../../shared/api";
import type { AudioPlayer } from "../../shared/audio-player";
import { openCollectionPicker } from "../../shared/collection-picker";
import { createDialog } from "../../shared/dialog";
import { el } from "../../shared/dom";
import { field } from "../../shared/fields";
import { formatCount } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon, type IconName } from "../../shared/icons";
import { showToast } from "../../shared/toast";
import type { LibraryKind, MediaItem } from "../../shared/types";
import { showRated } from "./cards";

/** The server takes no more at once. */
export const MOST_TICKED = 1000;

export interface Ticked {
  item: MediaItem;
  card: HTMLElement;
}

interface SelectionBarOptions {
  kind: LibraryKind;
  player: AudioPlayer;
  rights: { collections: boolean; favorite: boolean; editTags: boolean; downloadSelection: boolean };
  /** The ticked files and their cards, in the order they stand on the page. */
  ticked(): Ticked[];
  /** Whether the page shows files that are not ticked. */
  more(): boolean;
  tickAll(on: boolean): void;
  download(): Promise<void>;
}

/** What can be done with the ticked files, at the foot of the page for as long as something is ticked. */
export function createSelectionBar(options: SelectionBarOptions): { element: HTMLElement; sync(): void } {
  const { kind, player, rights, ticked } = options;
  const number = el("b");
  const count = el("div", { className: "selection-bar__count", attrs: { role: "status" } }, el("span", { text: `${t("Wybrano:")} ` }), number);
  const button = (glyph: IconName, label: string, press: (button: HTMLButtonElement) => void): HTMLButtonElement => {
    const made = el("button", { className: "button button--secondary", attrs: { type: "button", "aria-label": label }, dataset: { tooltip: label } }, icon(glyph), el("span", { text: label }));
    made.addEventListener("click", () => press(made));
    return made;
  };
  const busy = async (pressed: HTMLButtonElement, failed: string, work: () => Promise<unknown>): Promise<void> => {
    pressed.disabled = true;
    try {
      await work();
    } catch (error) {
      showToast(failureText(error, failed), "error");
    } finally {
      pressed.disabled = false;
    }
  };
  const undo = (run: () => Promise<unknown>): { label: string; run: () => void } => ({
    label: t("Cofnij"), run: () => void run().catch((error: unknown) => showToast(failureText(error, t("Nie udało się cofnąć zmiany.")), "error"))
  });

  const play = (): void => {
    const items = ticked().map(({ item }) => item);
    void player.setQueue(items, items[0]?.id, true, { offset: 0, total: items.length, context: t("Wybrane utwory") });
  };

  const love = async (): Promise<void> => {
    const files = ticked();
    const favorite = files.some(({ item }) => !item.favorite);
    const give = async (which: Ticked[], on: boolean): Promise<Ticked[]> => {
      const changed = new Set(await setFavorites(which.map(({ item }) => item.id), on));
      for (const { item: { id, rating, avg_rating, rating_count }, card } of which) {
        showRated(card, { id, rating, avg_rating, rating_count, favorite: on });
        player.applyItemUpdate({ id, favorite: on });
      }
      sync();
      return which.filter(({ item }) => changed.has(item.id));
    };
    const changed = await give(files, favorite);
    showToast(favorite
      ? tn(changed.length, { one: "Dodano do ulubionych: {count} pozycja.", few: "Dodano do ulubionych: {count} pozycje.", many: "Dodano do ulubionych: {count} pozycji." })
      : tn(changed.length, { one: "Usunięto z ulubionych: {count} pozycja.", few: "Usunięto z ulubionych: {count} pozycje.", many: "Usunięto z ulubionych: {count} pozycji." }),
    "success", changed.length > 0 ? undo(() => give(changed, !favorite)) : undefined);
  };

  const askForGenre = (): void => {
    const items = ticked().map(({ item }) => item);
    const shared = new Set(items.map(({ genre }) => genre ?? ""));
    const genre = el("input", { className: "input", attrs: { type: "text", maxlength: 191, value: shared.size === 1 ? [...shared][0]! : "" } });
    const status = el("span", { className: "form-status", attrs: { role: "status" } });
    const save = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz"));
    const form = el("form", { className: "dialog__body" }, field(t("Gatunek"), genre),
      el("p", { className: "field__hint", text: t("Puste pole przywraca gatunek zapisany w pliku.") }), el("div", { className: "dialog__actions" }, status, save));
    const dialog = createDialog({
      eyebrow: tn(items.length, { one: "{count} pozycja", few: "{count} pozycje", many: "{count} pozycji" }), title: t("Gatunek"), panelClass: "dialog__panel--compact"
    }, form);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      save.disabled = true;
      const wanted = genre.value.trim() || null;
      const had = new Map(items.map((item) => [item, item.genre]));
      const give = async (changes: Correction[], named: (item: MediaItem) => string | null | undefined): Promise<Correction[]> => {
        const before = await correctMany(changes);
        for (const item of items) item.genre = named(item) ?? null;
        return before;
      };
      give([{ genre: wanted, media_item_ids: items.map(({ id }) => id) }], () => wanted).then((before) => {
        dialog.close();
        showToast(tn(items.length, { one: "Zmieniono gatunek {count} pozycji.", few: "Zmieniono gatunek {count} pozycji.", many: "Zmieniono gatunek {count} pozycji." }),
          "success", undo(() => give(before, (item) => had.get(item))));
      }, (error: unknown) => {
        status.textContent = failureText(error, t("Nie udało się zapisać zmian."));
        save.disabled = false;
      });
    });
    dialog.open(genre);
  };

  const heart = button("heart", t("Ulubione"), (pressed) => void busy(pressed, t("Nie udało się zmienić ulubionych."), love));
  const all = button("check", t("Zaznacz wszystkie"), () => options.tickAll(true));
  const none = el("button", { className: "icon-button", attrs: { type: "button", "aria-label": t("Odznacz wszystkie") }, dataset: { tooltip: t("Odznacz wszystkie") } }, icon("close"));
  none.addEventListener("click", () => options.tickAll(false));
  const element = el("div", { className: "selection-bar hidden", attrs: { role: "group", "aria-label": t("Zaznaczone pozycje") } }, count,
    kind === "music" ? button("play", t("Odtwórz"), play) : null,
    rights.collections ? button("list", t("Dodaj do kolekcji"), () => openCollectionPicker(kind, { media_item_ids: ticked().map(({ item }) => item.id) })) : null,
    rights.favorite ? heart : null,
    rights.editTags ? button("edit", t("Gatunek"), askForGenre) : null,
    rights.downloadSelection ? button("download", t("Pobierz"), (pressed) => void busy(pressed, t("Nie udało się przygotować archiwum wybranych plików."), options.download)) : null,
    all, none);
  const sync = (): void => {
    const files = ticked();
    element.classList.toggle("hidden", files.length === 0);
    number.textContent = formatCount(files.length);
    heart.classList.toggle("is-active", files.length > 0 && files.every(({ item }) => item.favorite));
    all.classList.toggle("hidden", !options.more());
  };
  return { element, sync };
}
