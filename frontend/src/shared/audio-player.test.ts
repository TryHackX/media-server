import assert from "node:assert/strict";
import { setMaxListeners } from "node:events";
import { test, type TestContext } from "node:test";

import { FakeAudio } from "../../scripts/test-audio.mjs";
import { stub } from "../../scripts/test-hooks.mjs";

/** The page's clock, moved by hand: `window.setTimeout` and `performance.now()` read it. */
const clock = {
  now: 0,
  timers: new Map<number, { at: number; run: () => void }>(),
  next: 1,
  async pass(ms: number): Promise<void> {
    const until = clock.now + ms;
    for (;;) {
      const due = [...clock.timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      clock.timers.delete(due[0]);
      clock.now = due[1].at;
      due[1].run();
      await settled();
    }
    clock.now = until;
    await settled();
  }
};
const settled = async (): Promise<void> => {
  for (let turn = 0; turn < 60; turn += 1) await new Promise((resolve) => setImmediate(resolve));
};

const storage = new Map<string, string>();
const page = Object.assign(new EventTarget(), {
  setTimeout: (run: () => void, ms = 0) => { clock.timers.set(clock.next, { at: clock.now + ms, run }); return clock.next++; },
  clearTimeout: (id: number) => { clock.timers.delete(id); },
  requestAnimationFrame: () => 0,
  location: { href: "http://media.test/" }
});
Object.assign(globalThis, {
  window: page,
  Audio: FakeAudio,
  HTMLElement: class {},
  HTMLMediaElement: { HAVE_METADATA: 1, HAVE_CURRENT_DATA: 2 },
  MediaError: { MEDIA_ERR_NETWORK: 2 },
  localStorage: { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => storage.set(key, value) },
  document: Object.assign(new EventTarget(), {
    body: { append: () => undefined },
    documentElement: { classList: { toggle: () => undefined, add: () => undefined } },
    createElement: () => new FakeAudio(),
    visibilityState: "visible"
  })
});
setMaxListeners(0, page, document);
Object.defineProperty(globalThis, "navigator", { value: { onLine: true }, configurable: true });
performance.now = () => clock.now;

/** What the dock shows, as the player last told it. */
const dock = { title: "", status: null as string | null, playing: false, busy: false, favorite: false };
let press: Record<string, (...args: never[]) => void> = {};
let queueRow: { playAt(index: number): void; loadPage(direction: string): Promise<number> };
const silent = new Proxy(class {}, {
  construct: () => new Proxy({}, { get: (_target, name) => (name === "isOpen" ? () => false : name === "context" ? "" : () => undefined), set: () => true })
});
stub(new URL("./player/dock.ts", import.meta.url), {
  PlayerDock: class {
    root = {};
    constructor(_session: unknown, handlers: typeof press) { press = handlers; }
    showTrack(item: { title: string }) { dock.title = item.title; dock.status = null; }
    updateTrack(item: { title: string }) { dock.title = item.title; }
    setStatus(text: string | null) { dock.status = text; }
    setPlaying(playing: boolean) { dock.playing = playing; }
    setBusy(busy: boolean) { dock.busy = busy; }
    setFavorite(favorite: boolean) { dock.favorite = favorite; }
    flashStatus(text: string) { dock.status = text; }
    show() {} setProgress() {} setSource() {} setShuffle() {} setRepeat() {} setVolume() {} setVolumeControllable() {}
    setEditable() {} setRating() {} setVisualizerAvailable() {}
  }
});
stub(new URL("./player/queue-panel.ts", import.meta.url), {
  QueuePanel: class {
    constructor(model: typeof queueRow) { queueRow = model; return new Proxy({ context: "" }, { get: (target, name) => (name === "context" ? target.context : name === "isOpen" ? () => false : () => undefined) }) as never; }
  }
});
stub(new URL("./player/visualizer-panel.ts", import.meta.url), { VisualizerPanel: silent });
stub(new URL("./queue-sync.ts", import.meta.url), { QueueSync: silent });
stub(new URL("./rating.ts", import.meta.url), { ratingPicker: () => ({}) });
stub(new URL("./toast.ts", import.meta.url), { showToast: () => undefined });

class ApiError extends Error {
  status: number;
  constructor(status: number) {
    super(String(status));
    this.status = status;
  }
}
/** What the bridge does with the next request for a ticket, by track; without an entry it hands one out. */
const refusals = new Map<number, Error[]>();
const tickets: number[] = [];
const plays: string[] = [];
const favorites: number[] = [];
let heldTickets: (() => void)[] | null = null;
stub(new URL("./api.ts", import.meta.url), {
  ApiError,
  failureText: (_error: unknown, fallback: string) => fallback,
  previewUrl: (id: number) => `/cover/${id}?x`,
  createFileTransfer: async (id: number) => {
    tickets.push(id);
    if (heldTickets) await new Promise<void>((resolve) => heldTickets!.push(resolve));
    const refusal = refusals.get(id)?.shift();
    if (refusal) throw refusal;
    return { url: `/stream/${id}` };
  },
  recordPlayback: async (id: number, event: string) => { plays.push(`${event} ${id}`); },
  updateRating: async (id: number, change: { favorite?: boolean }) => {
    favorites.push(id);
    return { user_favorite: change.favorite, user_rating: null, avg_rating: 0, rating_count: 0 };
  },
  getQueuePage: async () => { throw new Error("not in this test"); },
  getCollection: async () => { throw new Error("not in this test"); }
});

const { AudioPlayer } = await import("./audio-player.ts");
type Player = InstanceType<typeof AudioPlayer>;

const track = (id: number) => ({ id, title: `Utwór ${id}`, media_kind: "audio", duration_ms: 200_000, rating: null, favorite: false }) as never;
const session = {
  user: { id: 1, is_guest: true, role: "user" },
  permissions: { can_favorite: true },
  settings: { playback_threshold_percent: 15, visualizer_enabled: [] },
  preferences: {}
} as never;

/** A fresh player holding tracks 1…count, and the element inside it. */
async function playing(t: TestContext, count: number, start = 1): Promise<{ player: Player; audio: FakeAudio }> {
  storage.clear();
  refusals.clear();
  heldTickets = null;
  FakeAudio.files.clear();
  for (let id = 1; id <= count; id += 1) FakeAudio.files.set(`/stream/${id}`, { duration: 200 });
  let audio!: FakeAudio;
  const Real = FakeAudio;
  (globalThis as { Audio?: unknown }).Audio = class extends Real { constructor() { super(); audio = this as never; } };
  const player = new AudioPlayer(session);
  await player.ready();
  tickets.length = plays.length = favorites.length = 0;
  t.after(() => { player.pause(); clock.timers.clear(); });
  await player.setQueue(Array.from({ length: count }, (_, index) => track(index + 1)), start);
  await settled();
  return { player, audio };
}

test("a file this browser cannot play is passed over, and the music goes on", async (t) => {
  const { player, audio } = await playing(t, 3);
  FakeAudio.files.set("/stream/2", { error: 4 });
  audio.finish();
  await settled();
  assert.equal(player.currentItem()?.id, 3);
  assert.equal(audio.paused, false);
  assert.equal(dock.playing, true);
});

test("so is a file that is gone from the disk", async (t) => {
  const { player, audio } = await playing(t, 3);
  refusals.set(2, [new ApiError(404)]);
  audio.finish();
  await settled();
  assert.equal(player.currentItem()?.id, 3);
  assert.equal(audio.paused, false);
});

test("five in a row that will not play end it, with a word about it", async (t) => {
  const { audio } = await playing(t, 9);
  for (let id = 2; id <= 9; id += 1) FakeAudio.files.set(`/stream/${id}`, { error: 4 });
  audio.finish();
  await settled();
  assert.equal(dock.playing, false);
  assert.match(dock.status ?? "", /Kilka utworów z rzędu/);
  assert.equal(new Set(tickets).size, 6);
});

test("a track repeated for ever is left when it can no longer be played", async (t) => {
  const { player, audio } = await playing(t, 3, 2);
  press.cycleRepeat!();
  press.cycleRepeat!();
  FakeAudio.files.set("/stream/2", { error: 4 });
  audio.breakOff(3);
  await settled();
  assert.equal(player.currentItem()?.id, 3);
});

test("a ticket that failed leaves no other track to play under the new name", async (t) => {
  const { audio } = await playing(t, 3);
  audio.playTo(42);
  await settled();
  refusals.set(2, [new ApiError(500)]);
  press.next!();
  await settled();
  assert.equal(dock.title, "Utwór 2");
  assert.equal(audio.paused, true);
  press.playPause!();
  press.playPause!();
  await settled();
  assert.equal(audio.currentSrc, "/stream/2");
  assert.equal(audio.paused, false);
  assert.equal(audio.currentTime, 0);
});

test("a server that is away for a while is asked again, without a press", async (t) => {
  const { audio } = await playing(t, 3);
  refusals.set(2, [new ApiError(503), new ApiError(502)]);
  audio.finish();
  await settled();
  assert.match(dock.status ?? "", /Serwer nie odpowiada/);
  await clock.pass(2000);
  assert.notEqual(audio.currentSrc, "/stream/2");
  await clock.pass(5000);
  assert.equal(audio.currentSrc, "/stream/2");
  assert.equal(audio.paused, false);
  assert.equal(dock.status, null);
});

test("the network gone and back: the same second, by itself", async (t) => {
  const { audio } = await playing(t, 3);
  audio.playTo(73);
  await settled();
  refusals.set(1, Array.from({ length: 6 }, () => new TypeError("Failed to fetch")));
  audio.breakOff(2);
  await settled();
  assert.match(dock.status ?? "", /Brak sieci/);
  assert.equal(dock.playing, true);
  await clock.pass(60_000);
  assert.equal(audio.paused, true);
  refusals.clear();
  page.dispatchEvent(new Event("online"));
  await settled();
  assert.equal(audio.paused, false);
  assert.equal(audio.currentTime, 73);
  assert.equal(dock.status, null);
});

test("a pause ends the waiting, and play starts it again from the same second", async (t) => {
  const { audio } = await playing(t, 3);
  audio.playTo(73);
  await settled();
  refusals.set(1, Array.from({ length: 2 }, () => new TypeError("Failed to fetch")));
  audio.breakOff(2);
  await settled();
  press.playPause!();
  await clock.pass(120_000);
  assert.equal(tickets.length, 2);
  assert.equal(dock.status, null);
  refusals.clear();
  press.playPause!();
  await settled();
  assert.equal(audio.paused, false);
  assert.equal(audio.currentTime, 73);
});

test("nobody waits for the network longer than ten minutes", async (t) => {
  const { audio } = await playing(t, 3);
  refusals.set(1, Array.from({ length: 99 }, () => new TypeError("Failed to fetch")));
  audio.breakOff(2);
  await settled();
  await clock.pass(660_000);
  assert.equal(dock.playing, false);
  const asked = tickets.length;
  await clock.pass(660_000);
  assert.equal(tickets.length, asked);
});

test("a pause while the track is on its way is kept", async (t) => {
  const { player, audio } = await playing(t, 3);
  heldTickets = [];
  press.next!();
  await settled();
  player.pause();
  heldTickets.splice(0).forEach((arrive) => arrive());
  await settled();
  assert.equal(audio.currentSrc, "/stream/2");
  assert.equal(audio.paused, true);
  assert.equal(dock.playing, false);
});

test("a track on its way shows as such, and the button takes the wish back", async (t) => {
  const { audio } = await playing(t, 3);
  assert.equal(dock.busy, false);
  heldTickets = [];
  press.next!();
  await settled();
  assert.equal(dock.playing, true);
  assert.equal(dock.busy, false);
  await clock.pass(400);
  assert.equal(dock.busy, true);
  press.playPause!();
  assert.equal(dock.busy, false);
  press.playPause!();
  heldTickets.splice(0).forEach((arrive) => arrive());
  await settled();
  assert.equal(audio.paused, false);
  assert.equal(dock.busy, false);
});

test("a track picked while more of the queue loads stays the one that plays", async (t) => {
  const { player, audio } = await playing(t, 3);
  let deliver!: (page: unknown) => void;
  player.setQueuePaging(() => new Promise((resolve) => { deliver = resolve as never; }), false, true);
  const more = queueRow.loadPage("after");
  queueRow.playAt(2);
  await settled();
  deliver({ items: [track(4), track(5)], next_cursor: 5, has_more: false, offset: 3, total: 5 });
  await more;
  assert.equal(player.currentItem()?.id, 3);
  press.toggleFavorite!();
  await settled();
  assert.deepEqual(favorites, [3]);
  FakeAudio.files.set("/stream/4", { duration: 200 });
  audio.finish();
  await settled();
  assert.equal(player.currentItem()?.id, 4);
});

test("a track repeated three times was listened to three times", async (t) => {
  const { audio } = await playing(t, 1);
  press.cycleRepeat!();
  press.cycleRepeat!();
  for (let pass = 0; pass < 3; pass += 1) {
    for (let second = 1; second <= 40; second += 1) {
      clock.now += 1000;
      audio.playTo(second);
      await new Promise((resolve) => setImmediate(resolve));
    }
    audio.finish();
    await settled();
  }
  assert.deepEqual(plays.filter((event) => !event.startsWith("progress")),
    ["start 1", "complete 1", "start 1", "complete 1", "start 1", "complete 1"]);
});

test("a track picked by hand ends the way back through the ones played before", async (t) => {
  const { player, audio } = await playing(t, 7);
  press.cycleShuffle!();
  for (let turn = 0; turn < 4; turn += 1) press.cycleShuffle!();
  audio.finish();
  await settled();
  audio.finish();
  await settled();
  assert.equal(player.currentItem()?.id, 3);
  press.previous!();
  await settled();
  assert.equal(player.currentItem()?.id, 2);
  queueRow.playAt(4);
  await settled();
  audio.finish();
  await settled();
  assert.equal(player.currentItem()?.id, 6);
});

test("music left running yesterday waits for a press today; a page reloaded a minute ago plays on", async (t) => {
  for (const [hours, plays] of [[14, false], [0.02, true]] as const) {
    storage.clear();
    FakeAudio.files.clear();
    FakeAudio.files.set("/stream/1", { duration: 200 });
    storage.set("media-player-state-v1:1", JSON.stringify({
      version: 1, queue: [track(1)], index: 0, offset: 0, total: 1, position: 50, playing: true,
      shuffleMode: "off", repeat: "off", playbackHistory: [], savedAt: Date.now() - hours * 3_600_000
    }));
    let audio!: FakeAudio;
    (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio = this as never; } };
    const player = new AudioPlayer(session);
    t.after(() => player.pause());
    await player.ready();
    await settled();
    assert.equal(audio.paused, !plays);
    assert.equal(audio.currentTime, 50);
    assert.equal(dock.playing, plays);
  }
});

test("a browser that wants a press first is not shown as playing", async (t) => {
  const { player, audio } = await playing(t, 3);
  (audio as unknown as { blocked: boolean }).blocked = true;
  press.next!();
  await settled();
  assert.equal(player.isPlaying(), false);
  assert.equal(dock.playing, false);
});
