import { t } from "./i18n";
import type { CollectionRules } from "./types";

/** Whether a smart list goes by what its author rated, loved or played: whoever reads it learns that. A range from 0 to 0 excludes nothing. */
export function isAboutItsAuthor(rules: CollectionRules | null | undefined): boolean {
  if (!rules) return false;
  return rules.favorite !== "any" || rules.rating_status !== "all" || rules.play_scope === "unplayed"
    || (rules.rating_scope !== "community" && rules.min_user_rating + rules.max_user_rating > 0)
    || (rules.play_scope === "own" && rules.min_plays + rules.max_plays > 0)
    || (rules.date_scope === "own" && (rules.played_from ?? rules.played_to) !== null);
}

export const aboutItsAuthor = (): string =>
  t("Reguły tej listy mówią o Twoich ocenach, sercach albo odtworzeniach. Inni zobaczą te same pozycje co Ty, więc dowiedzą się, co lubisz.");
