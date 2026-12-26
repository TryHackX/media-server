/**
 * Titles in the letters the old programs' fonts have: typographic marks as the typewriter's,
 * Scandinavian and other single letters as the pairs they are written with, Cyrillic and Greek in
 * Latin letters. Without imports, so the tests run it as it is.
 */

const STAND_INS = new Map<string, string>();
const add = (from: string, to: string): void => {
  const letters = [...from];
  to.split(" ").forEach((written, index) => STAND_INS.set(letters[index]!, written));
};
add("‘’‚‛′“”„‟″«»‹›", "' ' ' ' ' \" \" \" \" \" \" \" ' '");
add("‐‑‒–—―−", "- - - - - - -");
add("…×·•", "... x . .");
add("øđðþæœßı", "o d d th ae oe ss i");
add("абвгдежзийклмнопрстуфхцчшщыэюя", "a b v g d e zh z i i k l m n o p r s t u f kh ts ch sh shch y e yu ya");
add("іїєґјљњћђџў", "i yi ye g j lj nj c dj dz u");
add("αβγδεζηθικλμνξοπρστυφχψω", "a v g d e z i th i k l m n x o p r s t y f ch ps o");
for (const silent of ["ъ", "ь"]) STAND_INS.set(silent, "");
STAND_INS.set("ς", "s");

/** Every character that has a stand-in as that one; accents over Latin letters stay. */
export function spelled(text: string): string {
  let out = "";
  for (const char of text.normalize("NFC")) {
    const small = char.toLowerCase();
    const written = STAND_INS.get(small) ?? STAND_INS.get(small.normalize("NFD")[0]!);
    if (written === undefined) out += char;
    else out += char === small ? written : written.charAt(0).toUpperCase() + written.slice(1);
  }
  return out;
}

/** The same without accents: what a font of plain letters can show. */
export function plainLetters(text: string): string {
  return spelled(text).normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ł/g, "l").replace(/Ł/g, "L");
}

/** Whether anything of a title is left to read in what a font could show of it. */
export function readable(shown: string): boolean {
  return /[\p{L}\p{N}]/u.test(shown);
}
