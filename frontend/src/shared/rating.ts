import { failureText } from "./api";
import { el } from "./dom";
import { formatRating } from "./format";
import { t } from "./i18n";
import { pulse } from "./motion";
import { starFill } from "./player-state";
import { ratingAt, ratingStep } from "./rating-steps";
import { showToast } from "./toast";

export function starVisual(rating: number, star: number): HTMLSpanElement {
  return el("span", {
    className: "rating-star-visual",
    attrs: { "aria-hidden": "true" },
    dataset: { fill: starFill(rating, star) }
  });
}

interface RatingPickerOptions {
  /** What this account gave. */
  own: number | null;
  /** What everybody gave, drawn where there is nothing of one's own. */
  average?: number;
  summary: string;
  ariaLabel: string;
  disabled?: boolean;
  /** Null takes the rating back. Refused, the stars return to what they showed and say so. */
  onSelect: (value: number | null) => void | Promise<void>;
}

/** How long the arrow keys may rest before the value they stopped on is saved. */
const KEY_COMMIT_MS = 800;

/**
 * Five stars that take a rating in halves: one slider, not ten buttons. The place pressed along the row is the
 * rating, and pressed again takes it back; the arrows move by half a star, Page Up and Down by a whole one, Home,
 * End and the digits jump, and the value is saved once the keys rest, or at once on Enter and Space. From the
 * keyboard only Delete and Backspace take a rating back: coming to the same value again is not a wish to lose it.
 */
export function ratingPicker(options: RatingPickerOptions): HTMLElement {
  const disabled = options.disabled === true;
  const { own, average = 0 } = options;
  const visuals: HTMLSpanElement[] = [];
  for (let star = 1; star <= 5; star += 1) visuals.push(starVisual(own ?? average, star));
  const valueText = (value: number): string =>
    value > 0 ? t("{value} z 5", { value: formatRating(value) })
      : average > 0 ? t("Brak oceny, średnia {value}", { value: formatRating(average) }) : t("Brak oceny");
  const stars = el(
    "span",
    {
      className: "rating-picker__stars",
      attrs: {
        role: "slider",
        tabindex: disabled ? "-1" : "0",
        "aria-label": options.ariaLabel,
        "aria-valuemin": "0",
        "aria-valuemax": "5",
        "aria-valuenow": String(own ?? 0),
        "aria-valuetext": valueText(own ?? 0),
        ...(disabled ? { "aria-disabled": "true" } : {})
      }
    },
    ...visuals
  );
  const label = el("span", { className: "rating-picker__label", text: options.summary });

  let busy = false;
  /** A value chosen with the keys and not saved yet. */
  let pending: number | null = null;
  let keyTimer = 0;

  const draw = (shown: number, mine: number, text: string): void => {
    visuals.forEach((visual, index) => {
      visual.dataset.fill = starFill(shown, index + 1);
    });
    label.textContent = text;
    stars.setAttribute("aria-valuenow", String(mine));
    stars.setAttribute("aria-valuetext", valueText(mine));
  };
  const preview = (value: number): void => draw(value, value, `${formatRating(value)} / 5`);
  const restore = (): void => {
    window.clearTimeout(keyTimer);
    pending = null;
    draw(own ?? average, own ?? 0, options.summary);
  };
  const commit = (value: number | null): void => {
    window.clearTimeout(keyTimer);
    pending = null;
    if (disabled || busy) return;
    busy = true;
    stars.setAttribute("aria-busy", "true");
    // The stars given answer the press: they fill and lift one after another (styles/motion.css).
    pulse(stars, "is-filling", 520);
    preview(value ?? 0);
    void Promise.resolve(options.onSelect(value))
      .catch((error: unknown) => {
        restore();
        showToast(failureText(error, t("Nie udało się zapisać oceny.")), "error");
      })
      // Ready again whatever the caller does next.
      .finally(() => {
        busy = false;
        stars.removeAttribute("aria-busy");
      });
  };
  const fromPointer = (event: MouseEvent): number => {
    const box = stars.getBoundingClientRect();
    return ratingAt(event.clientX - box.left, box.width);
  };

  if (!disabled) {
    stars.addEventListener("pointermove", (event) => {
      // A finger's preview is its press; only a mouse hovers.
      if (event.pointerType === "mouse" && !busy) preview(fromPointer(event));
    });
    stars.addEventListener("pointerleave", () => {
      if (!busy && pending === null) restore();
    });
    stars.addEventListener("click", (event) => {
      event.stopPropagation();
      const value = fromPointer(event);
      commit(value === own ? null : value);
    });
    const settle = (): void => {
      if (pending === null) return;
      if (pending === own) restore();
      else commit(pending);
    };
    stars.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && pending !== null) {
        event.stopPropagation();
        restore();
        return;
      }
      if ((event.key === "Enter" || event.key === " ") && !event.repeat) {
        event.preventDefault();
        event.stopPropagation();
        settle();
        return;
      }
      if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        event.stopPropagation();
        if (own !== null) commit(null);
        return;
      }
      const next = ratingStep(pending ?? own ?? 0, event.key);
      if (next === null) return;
      event.preventDefault();
      event.stopPropagation();
      if (busy) return;
      pending = next;
      preview(next);
      window.clearTimeout(keyTimer);
      keyTimer = window.setTimeout(settle, KEY_COMMIT_MS);
    });
    // Tabbing on with a value still pending saves it: it is what the stars show.
    stars.addEventListener("blur", settle);
  }

  return el("div", { className: "rating-picker" }, stars, label);
}
