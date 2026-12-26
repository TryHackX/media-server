import { failureText, updateRating } from "../api";
import { el } from "../dom";
import { formatRating } from "../format";
import { fileTitle } from "../home-model";
import { icon } from "../icons";
import { t, tn } from "../i18n";
import { pulse } from "../motion";
import { can } from "../permissions";
import { ratingPicker } from "../rating";
import { showToast } from "../toast";
import type { MediaItem, SessionResponse } from "../types";

/** Stars under the picture: this account's own rating (the slider the cards use), the average of everybody's, and the heart. */
export function ratingRow(item: MediaItem, session: SessionResponse): HTMLElement | null {
  if (item.media_kind !== "video") return null;
  const canRate = can(session, "can_rate");
  const canFavorite = can(session, "can_favorite");
  if (!canRate && !canFavorite && item.rating_count === 0) return null;
  const row = el("div", { className: "viewer__rating" });
  const announce = (): void => {
    document.dispatchEvent(new CustomEvent("media:item-rated", {
      detail: { id: item.id, rating: item.rating, avg_rating: item.avg_rating, rating_count: item.rating_count, favorite: item.favorite }
    }));
  };
  const paint = (): void => {
    const picker = ratingPicker({
      value: item.rating ?? 0,
      summary: item.rating === null ? t("Oceń") : t("Twoja: {value}", { value: formatRating(item.rating) }),
      ariaLabel: t("Ocena filmu {title}", { title: fileTitle(item.title) }),
      disabled: !canRate,
      onSelect: async (value) => {
        const result = await updateRating(item.id, { rating: item.rating === value ? null : value });
        item.rating = result.user_rating;
        item.avg_rating = result.avg_rating;
        item.rating_count = result.rating_count;
        paint();
        announce();
      }
    });
    const average = item.rating_count > 0
      ? el("span", {
        className: "viewer__rating-average",
        text: tn(item.rating_count, {
          one: "Średnia {value} z {count} oceny",
          few: "Średnia {value} z {count} ocen",
          many: "Średnia {value} z {count} ocen"
        }, { value: formatRating(item.avg_rating) })
      })
      : null;
    let heart: HTMLButtonElement | null = null;
    if (canFavorite) {
      const button = el("button", {
        className: `icon-button viewer__favorite${item.favorite ? " is-active" : ""}`,
        attrs: { type: "button", "aria-pressed": String(item.favorite), "aria-label": t("Ulubione"), title: t("Ulubione") }
      }, icon("heart")) as HTMLButtonElement;
      button.addEventListener("click", () => {
        button.disabled = true;
        void updateRating(item.id, { favorite: !item.favorite }).then((result) => {
          item.favorite = result.user_favorite;
          button.classList.toggle("is-active", item.favorite);
          button.setAttribute("aria-pressed", String(item.favorite));
          if (item.favorite) pulse(button, "is-popping", 420);
          announce();
        }).catch((error: unknown) => showToast(failureText(error, t("Nie udało się zmienić ulubionych.")), "error"))
          .finally(() => { button.disabled = false; });
      });
      heart = button;
    }
    row.replaceChildren(picker, ...(average ? [average] : []), ...(heart ? [heart] : []));
  };
  paint();
  return row;
}
