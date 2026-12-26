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

/** The channel the tabs of one browser talk through, without the thread Node's own would keep open. */
class Channel extends EventTarget {
  static all = new Set<Channel>();
  constructor() {
    super();
    Channel.all.add(this);
  }
  postMessage(data: unknown) {
    for (const other of Channel.all) if (other !== this) setImmediate(() => other.dispatchEvent(new MessageEvent("message", { data })));
  }
}
(globalThis as { BroadcastChannel: unknown }).BroadcastChannel = Channel;

/** What the dock shows, as the player last told it. */
const dock = { title: "", status: null as string | null, playing: false, busy: false, favorite: false, shuffle: "", sleep: null as unknown };
let press: Record<string, (...args: never[]) => void> = {};
let queueRow: { playAt(index: number): void; loadPage(direction: string): Promise<number> };
const silent = new Proxy(class {}, {
  construct: () => new Proxy({}, { get: (_target, name) => (name === "isOpen" ? () => false : name === "context" ? "" : () => undefined), set: () => true })
});
stub(new URL("./player/dock.ts", import.meta.url), {
  PlayerDock: class {
    root = new EventTarget();
    constructor(_session: unknown, handlers: typeof press) { press = handlers; }
    showTrack(item: { title: string }) { dock.title = item.title; dock.status = null; }
    updateTrack(item: { title: string }) { dock.title = item.title; }
    setStatus(text: string | null) { dock.status = text; }
    setPlaying(playing: boolean) { dock.playing = playing; }
    setBusy(busy: boolean) { dock.busy = busy; }
    setFavorite(favorite: boolean) { dock.favorite = favorite; }
    flashStatus(text: string) { dock.status = text; }
    setShuffle(mode: string) { dock.shuffle = mode; }
    setSleep(choice: unknown) { dock.sleep = choice; }
    show() {} setProgress() {} setSource() {} setRepeat() {} setVolume() {} setVolumeControllable() {}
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
let ticketPath = "/stream/";
stub(new URL("./api.ts", import.meta.url), {
  ApiError,
  failureText: (_error: unknown, fallback: string) => fallback,
  previewUrl: (id: number) => `/cover/${id}?x`,
  createFileTransfer: async (id: number) => {
    tickets.push(id);
    if (heldTickets) await new Promise<void>((resolve) => heldTickets!.push(resolve));
    const refusal = refusals.get(id)?.shift();
    if (refusal) throw refusal;
    return { url: `${ticketPath}${id}` };
  },
  recordPlayback: async (id: number, event: string) => {
    plays.push(`${event} ${id}`);
  },
  updateRating: async ({ id }: { id: number }, change: { favorite?: boolean }) => {
    favorites.push(id);
    return { user_favorite: change.favorite, user_rating: null, avg_rating: 0, rating_count: 0 };
  },
  getQueuePage: (_id: number, place: Place, source: { shuffleMode?: string }) => listing(place, source.shuffleMode !== "off"),
  getCollection: (_id: number, _page: number, limit: number, options: Place & { sort: string }) => listing(options, options.sort === "random", limit)
});

type Place = { offset: number; around?: number };
/** The folder or playlist behind the queue: tracks 1…size, and their shuffle, as the bridge would page them. */
const folder = { size: 0, broken: false, hold: null as (() => void)[] | null };
async function listing(place: Place, shuffled: boolean, limit = 160) {
  if (folder.broken) throw new TypeError("Failed to fetch");
  if (folder.hold) await new Promise<void>((resolve) => folder.hold!.push(resolve));
  const ids = Array.from({ length: folder.size }, (_, index) => index + 1);
  if (shuffled) ids.sort((a, b) => ((a * 7919) % 1009) - ((b * 7919) % 1009));
  const at = place.around === undefined ? -1 : ids.indexOf(place.around);
  const offset = at < 0 ? place.offset : Math.max(0, Math.min(ids.length - limit, at - Math.floor(limit / 3)));
  const items = ids.slice(offset, offset + limit).map((id) => {
    FakeAudio.files.set(`/stream/${id}`, { duration: 200 });
    return track(id);
  });
  return { items, offset, total: ids.length, has_more: offset + items.length < ids.length };
}

const { AudioPlayer } = await import("./audio-player.ts");
const { playSource, restoreQueueWindows } = await import("./queue-loaders.ts");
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
  Channel.all.clear();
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

test("a queue dealt anew while the track waits for the network keeps its second", async (t) => {
  const { audio } = await playingFrom(t, 300, 20);
  audio.playTo(73);
  await settled();
  refusals.set(20, Array.from({ length: 6 }, () => new TypeError("Failed to fetch")));
  audio.breakOff(2);
  await settled();
  press.setShuffle!("current" as never);
  await settled();
  refusals.clear();
  page.dispatchEvent(new Event("online"));
  await clock.pass(5_000);
  assert.equal(audio.paused, false);
  assert.equal(audio.currentTime, 73);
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

const source = (kind: "directory" | "collection" = "directory", shuffleMode = "off") =>
  ({ kind, id: 9, query: "", sort: "path_asc", shuffleMode, shuffleSeed: "seed", label: "Lista" }) as never;
/** Track `start` of a listing of `size`, playing in its window. */
async function playingFrom(t: TestContext, size: number, start: number, from = source()): Promise<{ player: Player; audio: FakeAudio }> {
  const held = await playing(t, 1);
  press.setShuffle!((from as { shuffleMode: string }).shuffleMode as never);
  folder.size = size;
  folder.broken = false;
  folder.hold = null;
  FakeAudio.files.set(`/stream/${start}`, { duration: 200 });
  assert.equal(await playSource(held.player, from, { start: track(start), context: "Folder: Lista" }), "playing");
  await settled();
  return held;
}
const endOf = async (audio: FakeAudio): Promise<void> => { audio.finish(); await settled(); };

test("a track picked while more of the queue loads stays the one that plays", async (t) => {
  const { player, audio } = await playingFrom(t, 400, 1);
  folder.hold = [];
  const more = queueRow.loadPage("after");
  queueRow.playAt(9);
  await settled();
  folder.hold.splice(0).forEach((arrive) => arrive());
  folder.hold = null;
  await more;
  assert.equal(player.currentItem()?.id, 10);
  press.toggleFavorite!();
  await settled();
  assert.deepEqual(favorites, [10]);
  await endOf(audio);
  assert.equal(player.currentItem()?.id, 11);
});

test("a track picked in a folder sounds at once and goes on with its neighbours", async (t) => {
  const held = await playing(t, 1);
  folder.size = 300;
  folder.hold = [];
  FakeAudio.files.set("/stream/150", { duration: 200 });
  const started = playSource(held.player, source(), { start: track(150), context: "" });
  await settled();
  assert.equal(held.audio.currentSrc, "/stream/150");
  assert.equal(held.audio.paused, false);
  held.audio.playTo(30);
  folder.hold.splice(0).forEach((arrive) => arrive());
  folder.hold = null;
  assert.equal(await started, "playing");
  assert.equal(held.audio.currentTime, 30);
  await endOf(held.audio);
  assert.equal(held.player.currentItem()?.id, 151);
});

test("a listing is played through without a gap or a repeat, in order and shuffled", async (t) => {
  for (const mode of ["off", "current"]) {
    const { player, audio } = await playingFrom(t, 420, mode === "off" ? 1 : 250, source("directory", mode));
    const heard: number[] = [];
    while (dock.playing && heard.length < 500) {
      heard.push(player.currentItem()!.id);
      await endOf(audio);
    }
    assert.equal(heard.length, 420, mode);
    assert.equal(new Set(heard).size, 420, mode);
  }
});

test("shuffle switched off goes on from the track that plays, in a folder and in a playlist", async (t) => {
  for (const kind of ["directory", "collection"] as const) {
    const { player, audio } = await playingFrom(t, 300, 250, source(kind, "current"));
    press.setShuffle!("off" as never);
    await settled();
    assert.equal(player.currentItem()?.id, 250);
    const next: number[] = [];
    for (let turn = 0; turn < 3; turn += 1) {
      await endOf(audio);
      next.push(player.currentItem()!.id);
    }
    assert.deepEqual(next, [251, 252, 253], kind);
    assert.ok(await queueRow.loadPage("before") > 0, kind);
  }
});

test("of two quick choices of shuffle the last one holds, whichever answer comes first", async (t) => {
  const { player, audio } = await playingFrom(t, 300, 100);
  folder.hold = [];
  press.setShuffle!("current" as never);
  await settled();
  press.setShuffle!("off" as never);
  await settled();
  const [first, second] = folder.hold.splice(0);
  second!();
  await settled();
  first!();
  await settled();
  folder.hold = null;
  assert.equal(player.queueSourceInfo()?.shuffleMode, "off");
  await endOf(audio);
  assert.equal(player.currentItem()?.id, 101);
});

test("a shuffle that did not arrive changes neither the queue nor what is said about it", async (t) => {
  const { player, audio } = await playingFrom(t, 300, 100);
  folder.broken = true;
  press.setShuffle!("current" as never);
  await settled();
  folder.broken = false;
  assert.equal(dock.shuffle, "off");
  assert.equal(player.queueSourceInfo()?.shuffleMode, "off");
  assert.equal(dock.status, "Nie udało się zmienić losowania.");
  await endOf(audio);
  assert.equal(player.currentItem()?.id, 101);
});

test("the end of the loaded part is no end of the music, and a press of next no silence, when the rest does not come", async (t) => {
  const { player, audio } = await playingFrom(t, 400, 1);
  folder.broken = true;
  queueRow.playAt(159);
  await settled();
  press.next!();
  await settled();
  assert.equal(dock.status, "Nie udało się wczytać następnego utworu.");
  assert.equal(audio.paused, false);
  await endOf(audio);
  assert.equal(dock.playing, false);
  assert.equal(dock.status, "Nie udało się wczytać następnego utworu.");
  folder.broken = false;
  press.next!();
  await settled();
  assert.equal(player.currentItem()?.id, 161);
  assert.equal(dock.playing, true);
});

test("a queue scrolled far away from the track that plays still goes on after it", async (t) => {
  for (const mode of ["off", "current"]) {
    const { player, audio } = await playingFrom(t, 2000, 5, source("directory", mode));
    await endOf(audio);
    const left = player.currentItem()!.id;
    const order = (await listing({ offset: 0 }, mode !== "off", 2000)).items.map((item) => (item as { id: number }).id).filter((id) => id !== 5);
    for (let page = 0; page < 8; page += 1) assert.ok(await queueRow.loadPage("after") > 0);
    assert.equal(player.currentItem()?.id, left);
    assert.equal(JSON.parse(storage.get("media-player-state-v1:1")!).queue[0].id, left);
    await endOf(audio);
    assert.equal(player.currentItem()?.id, order[order.indexOf(left) + 1], mode);
  }
});

test("a list played in a loop starts over from its beginning, not from the loaded part's", async (t) => {
  const { player, audio } = await playingFrom(t, 900, 899);
  for (let turn = 0; turn < 3; turn += 1) press.cycleRepeat!();
  await endOf(audio);
  assert.equal(player.currentItem()?.id, 900);
  await endOf(audio);
  assert.equal(player.currentItem()?.id, 1);
});

test("a queue stored by an older version finds its place in the folder's order", async (t) => {
  storage.clear();
  FakeAudio.files.clear();
  folder.size = 300;
  FakeAudio.files.set("/stream/200", { duration: 200 });
  storage.set("media-player-state-v1:1", JSON.stringify({
    version: 1, queue: [track(77), track(200), track(3)], index: 1, offset: 0, total: 300, position: 50, playing: false,
    shuffleMode: "off", repeat: "off", playbackHistory: [], savedAt: Date.now(),
    source: { kind: "directory", id: 9, query: "", shuffleMode: "off", shuffleSeed: "", label: "Lista" }
  }));
  let audio!: FakeAudio;
  (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio = this as never; } };
  const player = new AudioPlayer(session);
  t.after(() => player.pause());
  await player.ready();
  restoreQueueWindows(player);
  await settled();
  await clock.pass(200);
  assert.equal(audio.paused, true);
  assert.equal(audio.currentTime, 50);
  press.playPause!();
  await settled();
  assert.equal(audio.currentTime, 50);
  await endOf(audio);
  assert.equal(player.currentItem()?.id, 201);
});

test("of the tabs of one browser one sounds, and only that one writes", async (t) => {
  const first = await playing(t, 3);
  const pressFirst = press;
  const stored = () => JSON.parse(storage.get("media-player-state-v1:1")!).queue.length;
  assert.equal(stored(), 3);
  let audio!: FakeAudio;
  (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio = this as never; } };
  const second = new AudioPlayer(session);
  t.after(() => second.pause());
  await second.ready();
  await settled();
  await clock.pass(200);
  assert.equal(second.currentItem()?.id, 1);
  assert.equal(audio.paused, true);
  assert.equal(first.audio.paused, false);
  await second.setQueue([track(1), track(2)], 2);
  await settled();
  assert.equal(audio.paused, false);
  assert.equal(first.audio.paused, true);
  assert.equal(stored(), 2);
  first.player.setQueueSource(null);
  assert.equal(stored(), 2);
  pressFirst.playPause!();
  await settled();
  assert.equal(audio.paused, true);
  assert.equal(first.audio.paused, false);
});

test("a tab nobody has pressed play in remembers its modes, unless another one plays", async (t) => {
  const first = await playing(t, 3);
  const repeat = () => JSON.parse(storage.get("media-player-state-v1:1")!).repeat;
  const open = async (): Promise<void> => {
    (globalThis as { Audio?: unknown }).Audio = FakeAudio;
    await new AudioPlayer(session).ready();
    await settled();
    await clock.pass(200);
    press.cycleRepeat!();
  };
  await open();
  assert.equal(repeat(), "off");
  first.player.pause();
  await open();
  assert.notEqual(repeat(), "off");
});

test("a tab opened after the one that played was closed carries on by itself", async (t) => {
  await playing(t, 3);
  Channel.all.clear();
  let audio!: FakeAudio;
  (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio = this as never; } };
  const next = new AudioPlayer(session);
  t.after(() => next.pause());
  await next.ready();
  await clock.pass(200);
  assert.equal(audio.paused, false);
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

test("a track this browser does not know comes converted, and the one after it is asked for in advance", async (t) => {
  const asked: string[] = [];
  const real = globalThis.fetch;
  globalThis.fetch = (async (url: string, options: RequestInit) => { asked.push(`${options.method} ${url}`); return new Response(); }) as typeof fetch;
  ticketPath = "/v1/files/";
  FakeAudio.foreign.add("audio/x-ms-wma");
  const settings = (session as { settings: { audio_cache_gb?: number } }).settings;
  t.after(() => { globalThis.fetch = real; ticketPath = "/stream/"; FakeAudio.foreign.clear(); delete settings.audio_cache_gb; });
  const wma = (id: number) => ({ ...(track(id) as object), mime_type: "audio/x-ms-wma" }) as never;

  const { player, audio } = await playing(t, 1);
  for (const id of [1, 2, 3, 4]) FakeAudio.files.set(`/v1/audio/${id}`, { duration: 200 });
  await player.setQueue([wma(2), wma(3), track(4)]);
  await settled(12);
  assert.match(audio.src, /^\/v1\/files\//, "switched off, nothing is converted");

  settings.audio_cache_gb = 10;
  await player.setQueue([wma(2), wma(3), track(4)]);
  await settled(6);
  assert.equal(audio.src, "/v1/audio/2");
  assert.deepEqual(asked, ["HEAD /v1/audio/3"]);

  // The browser took it for a kind it knows, and could not play it after all.
  asked.length = 0;
  await player.setQueue([track(4)]);
  await settled(12);
  assert.equal(audio.src, "/v1/audio/4");
  assert.equal(audio.error, null);
  FakeAudio.files.set("/v1/files/1", { duration: 200 });
  await player.setQueue([track(5), track(1)]);
  await settled(30);
  assert.equal(player.currentItem()?.id, 1, "nor converted: passed over");
});

test("a track picked by hand ends the way back through the ones played before", async (t) => {
  const { player, audio } = await playing(t, 7);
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
    await clock.pass(200);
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

test("the music fades out and stops at the time asked for, and is as loud as before when it plays again", async (t) => {
  const { audio } = await playing(t, 3);
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() });
  press.setVolume!(0.8 as never);
  press.setSleep!(15 as never);
  t.mock.timers.tick(14.5 * 60_000);
  audio.playTo(100);
  await settled();
  assert.deepEqual([audio.paused, audio.volume, dock.sleep], [false, 0.4, 15]);
  assert.match(dock.status ?? "", /cichnie/);
  t.mock.timers.tick(60_000);
  audio.playTo(101);
  await settled();
  assert.deepEqual([audio.paused, dock.playing, dock.sleep], [true, false, null]);
  press.playPause!();
  await settled();
  assert.deepEqual([audio.paused, audio.volume], [false, 0.8]);
});

test("music turned up while it fades plays on, and a time that passed in a pause stops nothing", async (t) => {
  const { audio } = await playing(t, 3);
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() });
  press.setSleep!(15 as never);
  t.mock.timers.tick(14.5 * 60_000);
  audio.playTo(100);
  await settled();
  press.setVolume!(0.9 as never);
  t.mock.timers.tick(5 * 60_000);
  audio.playTo(110);
  await settled();
  assert.deepEqual([audio.paused, audio.volume, dock.sleep], [false, 0.9, null]);
  press.setSleep!(15 as never);
  press.playPause!();
  await settled();
  t.mock.timers.tick(60 * 60_000);
  press.playPause!();
  audio.playTo(120);
  await settled();
  assert.deepEqual([audio.paused, audio.volume], [false, 0.9]);
});

test("asked to stop after this track, the music does, and the next one does not begin", async (t) => {
  const { player, audio } = await playing(t, 3);
  press.setSleep!("track" as never);
  audio.finish();
  await settled();
  assert.deepEqual([player.currentItem()?.id, dock.playing, dock.sleep, tickets], [1, false, null, [1]]);
  press.playPause!();
  await settled();
  audio.finish();
  await settled();
  assert.equal(player.currentItem()?.id, 2);
});

test("a loud recording is played quieter, a quiet one as it is, unless the account wants them as they were made", async (t) => {
  const { player, audio } = await playing(t, 1);
  const loud = { ...(track(1) as object), gain: -8 }, quiet = { ...(track(2) as object), gain: 3 }, unknown = track(3);
  FakeAudio.files.set("/stream/2", { duration: 200 });
  FakeAudio.files.set("/stream/3", { duration: 200 });
  await player.setQueue([loud, quiet, unknown] as never, 1);
  press.setVolume!(0.8 as never);
  assert.equal(audio.volume.toFixed(3), "0.401");
  for (const _ of [quiet, unknown]) {
    press.next!();
    await settled();
    assert.equal(audio.volume, 0.8);
  }
  press.previous!();
  press.previous!();
  await settled();
  const preferences = (session as unknown as { preferences: { level_loudness?: boolean } }).preferences;
  preferences.level_loudness = false;
  t.after(() => { delete preferences.level_loudness; });
  await player.setQueue([loud] as never, 1);
  assert.equal(audio.volume, 0.8);
});
