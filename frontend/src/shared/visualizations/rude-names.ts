import words from "./rude-names.json";

/**
 * Presets whose name, or whose pack's, is vulgar: a few hundred of other people's. Guests never see
 * them in a list, in the search or on the screen, and Auto passes them over; a member of the house
 * chooses in the account settings. The words are in rude-names.json: `inside` any other, or `whole`.
 */
const rude = new RegExp(`${words.inside.join("|")}|(?:^|\\P{L})(?:${words.whole.join("|")})(?!\\p{L})`, "iu");
const known = new Map<string, boolean>();
let hiding = false;

/** Whether that is a change. */
export function hideRudeNames(on: boolean): boolean {
  const changed = on !== hiding;
  hiding = on;
  return changed;
}

/** Whether a preset or a pack is to be left out for its name. */
export function isHidden(name: string): boolean {
  if (!hiding) return false;
  let answer = known.get(name);
  if (answer === undefined) known.set(name, answer = rude.test(name));
  return answer;
}
