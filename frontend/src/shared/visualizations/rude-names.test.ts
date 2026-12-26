import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, fakeAnalyser, forget, network, play } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import { prepareCatalog, foundRows } from "./preset-search.ts";
import { hideRudeNames, isHidden } from "./rude-names.ts";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
stub("virtual:avs-presets", {
  default: { index: "/avs/index.json", packs: [{ id: "Nice", name: "Nice", count: 3, categories: [] }, { id: "DaftCunt", name: "DaftCunt", count: 1, categories: [] }] }, resources: "/avs/r/", images: []
});
const { createAvs } = await import("./avs/index.ts");
const { PresetChoice } = await import("./choice.ts");
const { failedPresets } = await import("./failed-presets.ts");
const { foldText } = await import("../list-picker-model.ts");

beforeEach(() => {
  forget();
  hideRudeNames(true);
});

test("vulgar names are told from innocent ones that only look like them", () => {
  const rude = [
    "Fuckingdelic trip", "what the FUCK is this — Pack", "bullshit 2", "MINDFUCK", "Motherfucker (remix)", "asshole", "Kick ass", "cock & ball", "dickhead",
    "Pussy galore", "cum on", "rape", "Suicide note", "murder in the dark", "teensex", "horny devil", "kurwa mać", "spwhore", "crap", "an_ass_of_u"
  ];
  const innocent = [
    "Yohei Nishitsuji - 1", "Cocktail glass", "Peacock", "Uranus and Sussex", "class of bass", "Massive passage", "Dickens", "Cumulus", "panspermia", "analysis",
    "Pissarro", "Fukushima", "grape scrape", "therapist", "Essex", "assassin", "Scunthorpe united", "title", "petits", "crapaud", "Moby", "torturous-looking"
  ];
  assert.deepEqual(rude.filter((name) => !isHidden(name)), []);
  assert.deepEqual(innocent.filter(isHidden), ["Scunthorpe united"], "one town pays for the word inside it");
  hideRudeNames(false);
  assert.deepEqual(rude.filter(isHidden), [], "nothing is hidden from who did not ask for it");
});

test("a hidden preset is not in the list, not dealt by Auto, not pinned and not found", () => {
  const members = ["one", "bullshit", "two", "fuck me plastic"];
  const setup = { visualizer: "words", key: "words", options: { preset: "bullshit" }, seconds: 1, members: () => members, changed: () => undefined };
  const choice = new PresetChoice(setup);
  assert.deepEqual([choice.list(), choice.chosen, choice.offers("bullshit")], [["one", "two"], "auto", false]);
  const dealt = new Set<string>();
  for (let index = 0; index < 60; index += 1) {
    clock.now += 2000;
    const next = choice.due(clock.now);
    if (next === null) continue;
    dealt.add(next);
    choice.shown(next);
  }
  assert.deepEqual([...dealt].sort(), ["one", "two"]);
  const catalog = prepareCatalog("words", members.map((id) => ({ id, label: id })), foldText);
  const failed = failedPresets("words");
  const found = foundRows([{ visualizer: "words", label: "Words", catalog, exclude: failed }], ["l"], { expanded: new Set(), pending: false, labels: { more: String, loading: "" } });
  assert.equal(found?.matches ?? 0, 0);
  assert.equal(failed.size, 0, "it has not failed: there is nothing to restore");
  choice.dispose();
});

test("a pack with a vulgar name is not there to choose", async () => {
  network.files.set("/avs/index.json", {
    packs: {
      Nice: { chunks: ["n.json"], groups: [{ category: "", group: "", folder: "", presets: [["calm", 0], ["shit happens", 0], ["blue", 0]] }] },
      DaftCunt: { chunks: ["d.json"], groups: [{ category: "", group: "", folder: "", presets: [["lovely", 0]] }] }
    }
  });
  for (const file of ["n", "d"]) network.files.set(`/avs/${file}.json`, Object.fromEntries(["calm", "shit happens", "blue", "lovely"].map((name) => [name, { components: [] }])));
  const shown = async (): Promise<{ packs: string; presets: number }> => {
    const avs = await createAvs(fakeAnalyser() as never, {});
    avs.resize(640, 360);
    await play(avs, 300);
    const packs = avs.pools!().map((pool) => pool.label).join();
    const presets = avs.presets().length;
    avs.destroy();
    return { packs, presets };
  };
  const guest = await shown();
  assert.ok(!guest.packs.includes("DaftCunt") && guest.presets === 2, JSON.stringify(guest));
  hideRudeNames(false);
  const house = await shown();
  assert.ok(house.packs.includes("DaftCunt") && house.presets === 4, JSON.stringify(house));
});
