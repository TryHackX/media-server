import { collectionPreviewUrl, deleteCollection, failureText, getCollections, setCollectionShared, updateCollection } from "./api";
import { copyAddress } from "./clipboard";
import { aboutItsAuthor, isAboutItsAuthor } from "./collection-rules";
import { appUrl } from "./config";
import { confirmDialog } from "./confirm";
import { el } from "./dom";
import { checkbox, choice, field, toggle } from "./fields";
import { formatCount, formatRating } from "./format";
import { openGuestLinkDialog } from "./guest-links";
import { t, tn } from "./i18n";
import { icon, type IconName } from "./icons";
import { openRulesDialog } from "./smart-rules";
import { showToast } from "./toast";
import type { CollectionQueueFavorite, CollectionQueueRating, UserCollection } from "./types";

export interface CollectionCard {
  element: HTMLElement;
  editing(): boolean;
  /** Stars, plays and the size of a smart list, which come after the name (getCollections, `namesOnly`). */
  counted(fresh: UserCollection): void;
}

interface CollectionCardOptions {
  /** Change it. One's own can be hidden and thrown away without that. */
  manage: boolean;
  /** Hand it to other accounts, and with `guestLinks` to people without one. */
  share: boolean;
  guestLinks: boolean;
  onDeleted(): void;
}

/** What this list shows in the queue of whoever plays it. Only for music: films have no queue. */
function queueFields(collection: UserCollection): { element: HTMLElement; read(): Partial<Pick<UserCollection, "queue_rating" | "queue_favorite">> } | null {
  if (collection.media_kind !== "music") return null;
  const rating = choice<CollectionQueueRating>([
    ["inherit", t("Jak w ustawieniach słuchacza")], ["owner", t("Moja ocena (autora listy)")], ["viewer", t("Ocena słuchacza")],
    ["average", t("Średnia ocena")], ["none", t("Bez oceny")]
  ], collection.queue_rating ?? "inherit");
  const favorite = choice<CollectionQueueFavorite>([
    ["inherit", t("Jak w ustawieniach słuchacza")], ["owner", t("Moje ulubione (autora listy)")], ["viewer", t("Ulubione słuchacza")], ["none", t("Bez znacznika")]
  ], collection.queue_favorite ?? "inherit");
  const hint = el("p", { className: "field__hint" });
  const explain = (): void => {
    hint.textContent = rating.value === "owner" || favorite.value === "owner"
      ? t("Każdy, kto odtworzy tę listę, zobaczy Twoje oceny i ulubione dla jej pozycji.")
      : t("Ustawienie należy do listy — obowiązuje każdego, kto ją odtwarza.");
  };
  for (const select of [rating, favorite]) select.addEventListener("change", explain);
  explain();
  return {
    element: el("details", { className: "collection-card__queue" },
      el("summary", { text: t("Kolejka tej playlisty") }), field(t("Ocena"), rating), field(t("Ulubione"), favorite), hint),
    read: () => ({ queue_rating: rating.value as CollectionQueueRating, queue_favorite: favorite.value as CollectionQueueFavorite })
  };
}

function collectionLink(collection: UserCollection): string {
  const link = new URL(appUrl(collection.media_kind === "music" ? "music/" : "movies/"), window.location.origin);
  link.searchParams.set("collection", String(collection.id));
  return link.href;
}

/** The address of a playlist, copied; true when the list is there for others. One's own is published first: a private one opens for nobody else. */
export async function shareCollection(collection: UserCollection): Promise<boolean> {
  const publish = collection.is_owned && !collection.is_shared;
  if (publish) {
    if (isAboutItsAuthor(collection.rules) && !await confirmDialog({
      title: t("Udostępnić listę?"), message: aboutItsAuthor(), confirmLabel: t("Udostępnij")
    })) return false;
    try {
      await setCollectionShared(collection.id, true);
    } catch (error) {
      showToast(failureText(error, t("Nie udało się udostępnić playlisty.")), "error");
      return false;
    }
    collection.is_shared = true;
  }
  await copyAddress(collectionLink(collection), publish);
  return true;
}

/** One playlist and everything done to it, in place: the page around it is left alone. */
export function collectionCard(collection: UserCollection, options: CollectionCardOptions): CollectionCard {
  const element = el("article", { className: "collection-card panel" });
  const outcome = el("p", { className: "collection-card__outcome form-status", attrs: { role: "status" } });
  let editing = false;

  const action = (glyph: IconName, label: string, tooltip: string, press: (button: HTMLButtonElement) => void): HTMLButtonElement => {
    const button = el("button", { className: "icon-button", attrs: { type: "button", "aria-label": label }, dataset: { tooltip } }, icon(glyph));
    button.addEventListener("click", () => press(button));
    return button;
  };
  const share = async (button: HTMLButtonElement): Promise<void> => {
    button.disabled = true;
    if (await shareCollection(collection)) show();
    else button.disabled = false;
  };
  const hide = async (button: HTMLButtonElement): Promise<void> => {
    button.disabled = true;
    try {
      await setCollectionShared(collection.id, false);
      collection.is_shared = false;
      show();
    } catch (error) {
      outcome.textContent = failureText(error, t("Nie udało się zapisać zmian."));
      button.disabled = false;
    }
  };
  const remove = async (button: HTMLButtonElement): Promise<void> => {
    if (!await confirmDialog({
      title: t("Usunąć kolekcję?"),
      message: t("Usunąć kolekcję „{name}”? Pliki multimedialne pozostaną bez zmian.", { name: collection.name }),
      confirmLabel: t("Usuń"),
      danger: true
    })) return;
    button.disabled = true;
    try {
      await deleteCollection(collection.id);
      element.remove();
      options.onDeleted();
    } catch (error) {
      outcome.textContent = failureText(error, t("Nie udało się usunąć kolekcji."));
      button.disabled = false;
    }
  };

  const recount = async (): Promise<void> => {
    const fresh = (await getCollections(collection.media_kind, { owner: "mine" })).find(({ id }) => id === collection.id);
    if (fresh) counted(fresh);
  };
  const counted = (fresh: UserCollection): void => {
    if (editing) return;
    Object.assign(collection, fresh);
    show();
  };

  const show = (focusEdit = false): void => {
    editing = false;
    // Drawn again, it gives the keyboard back to the button it was on.
    const held = element.contains(document.activeElement) ? document.activeElement?.getAttribute("aria-label") : null;
    const edit = options.manage
      ? action("edit", t("Edytuj {name}", { name: collection.name }), t("Zmień nazwę, opis, widoczność lub wygląd kolejki"), openForm) : null;
    const rules = options.manage && collection.is_smart
      ? action("filter", t("Reguły listy {name}", { name: collection.name }), t("Zmień reguły"), () => openRulesDialog(collection, () => {
          show();
          recount().catch(() => undefined);
        })) : null;
    const actions = [
      edit,
      rules,
      // One button copies an address only accounts can open, the other makes a link that needs no account.
      options.manage && options.guestLinks
        ? action("link", t("Link gościnny do {name}", { name: collection.name }), t("Link dla osoby bez konta"), () =>
            openGuestLinkDialog({ kind: "collection", id: collection.id, name: collection.name })) : null,
      options.share && (collection.is_owned || collection.is_shared)
        ? action("share", t("Udostępnij {name}", { name: collection.name }), collection.is_shared ? t("Kopiuj link publiczny") : t("Udostępnij i skopiuj link"), (button) => void share(button)) : null,
      !options.manage && collection.is_owned && collection.is_shared
        ? action("lock", t("Przestań udostępniać {name}", { name: collection.name }), t("Przestań udostępniać"), (button) => void hide(button)) : null,
      collection.is_owned ? action("trash", t("Usuń kolekcję {name}", { name: collection.name }), t("Usuń kolekcję"), (button) => void remove(button)) : null
    ].filter((button) => button !== null);
    const size = [
      collection.is_smart ? t("Inteligentna") : "",
      collection.item_count === null ? "" : tn(collection.item_count, { one: "{count} pozycja", few: "{count} pozycje", many: "{count} pozycji" })
    ].filter(Boolean).join(" · ");
    // The list's own stars, then the average of what is on it, then how often it was played; what nobody did yet is left out.
    const facts = [
      collection.rating_count > 0 ? `★ ${formatRating(collection.avg_rating)} (${formatCount(collection.rating_count)})` : "",
      collection.items_rating_count > 0 ? (collection.media_kind === "music" ? t("utwory {value} ({count})", {
        value: formatRating(collection.items_avg_rating), count: formatCount(collection.items_rating_count)
      }) : t("filmy {value} ({count})", { value: formatRating(collection.items_avg_rating), count: formatCount(collection.items_rating_count) })) : "",
      collection.total_play_count > 0 ? tn(collection.total_play_count, { one: "{count} odtworzenie", few: "{count} odtworzenia", many: "{count} odtworzeń" }) : ""
    ].filter(Boolean).join(" · ");
    outcome.textContent = "";
    element.replaceChildren(
      el("a", { className: "collection-card__link", attrs: { href: collectionLink(collection) } },
        el("span", { className: "collection-card__icon" }, collection.has_artwork
          ? el("img", { attrs: { alt: "", loading: "lazy", decoding: "async", src: collectionPreviewUrl(collection.id, collection.artwork_revision) } })
          : icon(collection.media_kind === "music" ? "music" : "film")),
        el("span", { className: "collection-card__copy" },
          el("strong", { text: collection.name, attrs: { title: collection.name } }),
          el("small", { text: `${collection.owner_name} · ${collection.is_shared ? t("publiczna") : t("prywatna")}` }),
          collection.description
            ? el("span", { className: "collection-card__description", text: collection.description, attrs: { title: collection.description } }) : null,
          el("small", { text: size }),
          facts ? el("small", { className: "collection-card__statistics", text: facts }) : null)),
      ...(actions.length > 0 ? [el("div", { className: "collection-card__actions" }, ...actions)] : []),
      outcome);
    if (focusEdit) edit?.focus();
    else if (held) actions.find((button) => button.getAttribute("aria-label") === held)?.focus();
  };

  const openForm = (): void => {
    editing = true;
    const name = el("input", { className: "input", attrs: { type: "text", minlength: 2, maxlength: 191, required: true, value: collection.name } });
    const description = el("input", { className: "input", attrs: { type: "text", maxlength: 500, value: collection.description, placeholder: t("Krótki opis (opcjonalnie)") } });
    const shared = checkbox(collection.is_shared);
    // Whoever may not share may still take back what was shared before.
    const sharing = options.share || collection.is_shared
      ? [toggle(shared, t("Udostępniona innym")), ...(isAboutItsAuthor(collection.rules) ? [el("p", { className: "field__hint", text: aboutItsAuthor() })] : [])] : [];
    const queue = queueFields(collection);
    const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz"));
    const cancel = el("button", { className: "button button--ghost", attrs: { type: "button" } }, t("Anuluj"));
    const status = el("span", { className: "form-status", attrs: { role: "status" } });
    const form = el("form", { className: "collection-card__edit" },
      field(t("Nazwa"), name), field(t("Opis"), description), ...sharing, queue?.element,
      el("div", { className: "collection-card__edit-actions" }, submit, cancel, status));
    cancel.addEventListener("click", () => show(true));
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      submit.disabled = true;
      status.textContent = t("Zapisywanie…");
      const changes = { name: name.value.trim(), description: description.value.trim(), ...queue?.read() };
      updateCollection(collection.id, changes)
        .then(() => {
          Object.assign(collection, changes);
          return shared.checked === collection.is_shared ? undefined : setCollectionShared(collection.id, shared.checked);
        })
        .then(() => {
          collection.is_shared = shared.checked;
          show(true);
        })
        .catch((error: unknown) => {
          status.textContent = failureText(error, t("Nie udało się zapisać zmian."));
          submit.disabled = false;
        });
    });
    element.replaceChildren(form);
    name.focus();
  };
  show();
  return {
    element,
    editing: () => editing,
    counted
  };
}
