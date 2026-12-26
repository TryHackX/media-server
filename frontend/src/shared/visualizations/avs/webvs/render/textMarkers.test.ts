import assert from "node:assert/strict";
import test from "node:test";

import { fillMarkers } from "./textMarkers.ts";

const source = { title: "Artist - A Long Title", position: 83.456, duration: 200.9, register: (index: number) => (index === 7 ? 12.5 : index === 26 ? 3.7 : 0) };
const shows = (word: string, more: object = {}): string => fillMarkers(word, { ...source, ...more });

test("the title, whole or cut, and the times as AVS wrote them", () => {
    assert.equal(shows("$(title)"), "Artist - A Long Title");
    assert.equal(shows("$(title:9)"), "Artist - ");
    assert.equal(shows("$(title:n)"), "Artist - A Long Title", "n is no length: it kept the song's number in the playlist");
    assert.equal(shows("$(title:n6)"), "Artist");
    assert.equal(shows("$(playpos)/$(playlen)"), "1:23/3:20");
    assert.equal(shows("$(playpos.2) $(PlayPos.9)"), "1:23.45 1:23.456", "cut, not rounded, three digits at most");
    assert.equal(shows("[$(playpos)]", { position: 5, duration: Number.NaN }), "[0:05]");
    assert.equal(shows("$(playlen)", { duration: Number.NaN }), "0:00");
});

test("a register as C printed it", () => {
    assert.equal(shows("$(reg07)"), "12.500000");
    assert.equal(shows("$(reg07:1.0)"), "13");
    assert.equal(shows("$(reg26:6.2)|$(reg26:06.2)|$(reg26:.1)"), "  3.70|003.70|3.7");
    assert.equal(shows("$(reg99)"), "0.000000");
});

test("what AVS did not know stays as it is written", () => {
    for (const word of ["5$ each", "$(foo)", "$(reg7)", "$(title", "a (b) c"]) assert.equal(shows(word), word);
});
