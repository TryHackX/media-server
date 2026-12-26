import assert from "node:assert/strict";
import { test } from "node:test";

const { plainLetters, spelled } = await import("./spelling.ts");

test("a title keeps every letter an old font can write in its own way", () => {
  const titles = {
    "Don’t Stop": "Don't Stop", "Søren": "Soren", "Straße": "Strasse", "Đorđe Þór": "Dorde Thor", "Æther œuvre": "Aether oeuvre",
    "„Zażółć” — gęślą…": "\"Zazolc\" - gesla...", "Кино": "Kino", "Щука и Ёж": "Shchuka i Ezh", "Ελλάδα": "Ellada", "2 × 2": "2 x 2", "AC/DC": "AC/DC"
  };
  for (const [title, shown] of Object.entries(titles)) assert.equal(plainLetters(title), shown);
});

test("the accents a font draws itself are left to it, and letters nobody can spell stay as they are", () => {
  assert.equal(spelled("Zażółć Beyoncé"), "Zażółć Beyoncé");
  assert.equal(spelled("東京"), "東京");
});
