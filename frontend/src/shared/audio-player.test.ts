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
const told: string[] = [];
let serverAway = false;
globalThis.fetch = (async (url: string, options: RequestInit) => {
  told.push(`${options.method} ${url}`);
  if (serverAway) throw new TypeError("Failed to fetch");
  return new Response();
}) as typeof fetch;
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
  HTMLMediaElement: { HAVE_METADATA: 1, HAVE_CURRENT_DATA: 2, HAVE_FUTURE_DATA: 3 },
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
FakeAudio.clock = () => clock.now;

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
async function playing(t: TestContext, count: number, start = 1, made: FakeAudio[] = []): Promise<{ player: Player; audio: FakeAudio }> {
  storage.clear();
  refusals.clear();
  heldTickets = null;
  FakeAudio.files.clear();
  Channel.all.clear();
  for (let id = 1; id <= count; id += 1) FakeAudio.files.set(`/stream/${id}`, { duration: 200 });
  const Real = FakeAudio;
  (globalThis as { Audio?: unknown }).Audio = class extends Real { constructor() { super(); made.push(this as never); } };
  const player = new AudioPlayer(session);
  await player.ready();
  tickets.length = plays.length = favorites.length = told.length = 0;
  serverAway = false;
  t.after(() => { player.pause(); clock.timers.clear(); });
  await player.setQueue(Array.from({ length: count }, (_, index) => track(index + 1)), start);
  await settled();
  return { player, audio: made[0]! };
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
  assert.ok(audio.currentTime >= 73 && audio.currentTime < 79);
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
async function playingFrom(t: TestContext, size: number, start: number, from = source(), made: FakeAudio[] = []): Promise<{ player: Player; audio: FakeAudio }> {
  const held = await playing(t, 1, 1, made);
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
  (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio ??= this as never; } };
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
  (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio ??= this as never; } };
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
  (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio ??= this as never; } };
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
  const asked = (): string[] => told.filter((word) => word.startsWith("HEAD"));
  ticketPath = "/v1/files/";
  FakeAudio.foreign.add("audio/x-ms-wma");
  const settings = (session as { settings: { audio_cache_gb?: number } }).settings;
  t.after(() => { ticketPath = "/stream/"; FakeAudio.foreign.clear(); delete settings.audio_cache_gb; });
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
  assert.deepEqual(asked(), ["HEAD /v1/audio/3"]);

  // The browser took it for a kind it knows, and could not play it after all.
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
    (globalThis as { Audio?: unknown }).Audio = class extends FakeAudio { constructor() { super(); audio ??= this as never; } };
    const player = new AudioPlayer(session);
    t.after(() => player.pause());
    await player.ready();
    await clock.pass(200);
    assert.equal(audio.paused, !plays);
    assert.equal(Math.floor(audio.currentTime), 50);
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

async function evening(t: TestContext, count: number, start = 1) {
  const made: FakeAudio[] = [];
  const { player } = await playing(t, count, start, made);
  press.setShuffle!("off" as never);
  await settled();
  told.length = 0;
  const heard = (): FakeAudio => made.find((element) => !element.paused) ?? made[0]!;
  const other = (): FakeAudio => made.find((element) => element !== heard())!;
  const reach = async (second: number, loaded: [number, number][] = [[0, 200]]): Promise<void> => {
    heard().loaded = loaded;
    heard().playTo(second);
    await settled();
  };
  const end = async (): Promise<void> => { heard().finish(); await settled(); };
  return { player, made, heard, other, reach, end };
}

const words = (): string[] => told.splice(0).map((word) => word.replace("POST /stream/", ""));

test("a track is asked for with the reserve of the account, and the server hears what becomes of it", async (t) => {
  const { player, audio } = await playing(t, 3);
  assert.equal(audio.address, "/stream/1?reserve=180&length=200.0&playing=1");
  assert.deepEqual(words(), ["1?reserve=180&playing=1"]);

  audio.loaded = [[0, 90]];
  audio.playTo(20);
  await settled();
  assert.deepEqual(words(), []);
  press.playPause!();
  await settled();
  assert.deepEqual(words(), ["1?reserve=180&playing=0&ahead=70.0"]);

  audio.loaded.push([150, 152.5]);
  press.seek!(0.75 as never);
  press.seek!(0.6 as never);
  press.seek!(0.75 as never);
  await settled();
  await clock.pass(700);
  assert.deepEqual(words(), Array.from({ length: 2 }, () => "1?reserve=180&playing=0&ahead=2.5"));
  press.playPause!();
  await settled();
  assert.deepEqual(words(), ["1?reserve=180&playing=1&ahead=2.5"]);

  const preferences = (session as unknown as { preferences: { music_reserve?: number } }).preferences;
  t.after(() => { delete preferences.music_reserve; });
  preferences.music_reserve = 10;
  player.preferencesChanged();
  assert.deepEqual(words(), ["1?reserve=600&playing=1&ahead=2.5"]);
  press.next!();
  await settled();
  assert.equal(audio.address, "/stream/2?reserve=600&length=200.0&playing=1");
  preferences.music_reserve = 0;
  press.next!();
  await settled();
  assert.equal(audio.address, "/stream/3");
  words();
  press.playPause!();
  await settled();
  assert.deepEqual(words(), []);
});

test("a listener who runs dry, or has far too much, says so again after a while", async (t) => {
  const { audio } = await playing(t, 1);
  words();
  audio.loaded = [[0, 26]];
  for (const [second, passes, ahead] of [[10, 5_000, null], [15, 6_000, "11.0"], [16, 3_000, null], [20, 8_000, "6.0"]] as const) {
    await clock.pass(passes);
    audio.playTo(second);
    await settled();
    assert.deepEqual(words(), ahead === null ? [] : [`1?reserve=180&playing=1&ahead=${ahead}`]);
  }
  audio.stand();
  audio.dispatchEvent(new Event("waiting"));
  await clock.pass(250);
  assert.deepEqual(words(), []);
  audio.loaded = [[0, 20]];
  await clock.pass(1200);
  assert.deepEqual(words(), Array.from({ length: 2 }, () => "1?reserve=180&playing=1&ahead=0.0&dry=1"));
  audio.loaded = [[0, 26]];
  audio.go();
  audio.dispatchEvent(new Event("playing"));
  await clock.pass(5000);
  assert.deepEqual(words(), ["1?reserve=180&playing=1&ahead=5.8"]);
  audio.dispatchEvent(new Event("waiting"));
  audio.playTo(20.4);
  await settled();
  await clock.pass(3000);
  assert.deepEqual(words(), ["1?reserve=180&playing=1&ahead=5.3"]);
  audio.duration = 9000;
  audio.loaded = [[0, 500]];
  await clock.pass(11_000);
  audio.playTo(30);
  await settled();
  assert.deepEqual(words(), ["1?reserve=180&playing=1&ahead=470.0"]);
  audio.duration = 500;
  await clock.pass(11_000);
  audio.playTo(31);
  await settled();
  assert.deepEqual(words(), []);
});

test("a word that did not reach the server is said again until it does, and only about the track that plays", async (t) => {
  const { audio } = await playing(t, 3);
  words();
  serverAway = true;
  press.playPause!();
  await settled();
  await clock.pass(7_000);
  assert.deepEqual(new Set(words()), new Set(["1?reserve=180&playing=0"]));
  serverAway = false;
  await clock.pass(3_000);
  assert.equal(words().length, 1);
  await clock.pass(60_000);
  assert.deepEqual(words(), []);
  serverAway = true;
  press.playPause!();
  await settled();
  press.next!();
  await settled();
  words();
  serverAway = false;
  await clock.pass(60_000);
  assert.deepEqual(words().filter((word) => word.startsWith("1")), []);
  assert.equal(audio.currentSrc, "/stream/2");
});

test("a browser that does not say what it has tells how far it jumped instead", async (t) => {
  const { audio } = await playing(t, 1);
  audio.playTo(40);
  await settled();
  words();
  for (const [fraction, moved] of [[0.1, "-19.5"], [0.4, "60.0"]] as const) {
    press.seek!(fraction as never);
    await settled();
    audio.playTo(audio.currentTime + 0.2);
    await clock.pass(1000);
    assert.deepEqual(words(), [`1?reserve=180&playing=1&moved=${moved}`]);
  }
});

test("of many quick jumps the browser makes the first and the last, and the bar shows the last", async (t) => {
  const { player, audio } = await playing(t, 1);
  audio.slow = true;
  for (const fraction of [0.1, 0.2, 0.9, 0.5, 0.75]) press.seek!(fraction as never);
  await clock.pass(400);
  assert.deepEqual([audio.jumps, player.playbackPosition()], [[20], 150]);
  audio.land();
  await settled();
  audio.land();
  await settled();
  assert.deepEqual([audio.jumps, audio.currentTime, player.playbackPosition()], [[20, 150], 150, 150]);
  audio.slow = false;
  for (let turn = 0; turn < 8; turn += 1) {
    await clock.pass(250);
    press.seek!((0.1 * (turn + 1)) as never);
    await settled();
  }
  assert.deepEqual(audio.jumps, [20, 150, 20]);
  await clock.pass(400);
  assert.deepEqual(audio.jumps, [20, 150, 20, 160]);
  await clock.pass(600);
  audio.slow = true;

  refusals.set(1, [new TypeError("Failed to fetch"), new TypeError("Failed to fetch")]);
  press.seek!(0.1 as never);
  press.seek!(0.4 as never);
  audio.breakOff(2);
  await settled();
  assert.match(dock.status ?? "", /Brak sieci/);
  page.dispatchEvent(new Event("online"));
  await settled();
  press.seek!(0.3 as never);
  audio.slow = false;
  page.dispatchEvent(new Event("online"));
  await settled();
  assert.deepEqual([audio.paused, audio.currentTime], [false, 60]);
});

test("a browser that takes a jump without a network for the end of the track does not end it", async (t) => {
  const { player, audio } = await playing(t, 3);
  refusals.set(1, Array.from({ length: 3 }, () => new TypeError("Failed to fetch")));
  audio.slow = true;
  press.seek!(0.4 as never);
  await settled();
  audio.breakOff(2);
  await settled();
  audio.finish();
  await settled();
  assert.deepEqual([player.currentItem()?.id, player.playbackPosition(), dock.playing], [1, 80, true]);
  assert.match(dock.status ?? "", /Brak sieci/);
  audio.slow = false;
  await clock.pass(40_000);
  assert.deepEqual([audio.paused, Math.floor(audio.currentTime / 40), audio.currentSrc], [false, 2, "/stream/1"]);
  assert.deepEqual(plays.filter((event) => event.startsWith("complete")), []);
});

test("a paused track whose ticket ran out waits for a press, and goes on from its second", async (t) => {
  const { audio } = await playing(t, 3);
  audio.playTo(73);
  await settled();
  press.playPause!();
  await settled();
  audio.breakOff(2);
  await clock.pass(120_000);
  assert.deepEqual(tickets, [1]);
  press.seek!(0.5 as never);
  press.playPause!();
  await settled();
  assert.deepEqual(tickets, [1, 1]);
  assert.deepEqual([audio.paused, audio.currentTime], [false, 100]);
});

test("the beginning of the next track is there before this one ends, and it plays from what is there", async (t) => {
  const { player, made, heard, other, reach, end } = await evening(t, 3);
  await reach(139);
  assert.deepEqual([tickets, other().src], [[1], ""]);
  await reach(141, [[0, 180]]);
  assert.deepEqual(tickets, [1]);
  await reach(142);
  assert.deepEqual(tickets, [1, 2]);
  assert.equal(other().address, "/stream/2?reserve=180&length=200.0&playing=0");
  assert.deepEqual([other().preload, other().paused, player.currentItem()?.id], ["auto", true, 1]);
  await reach(150);
  assert.deepEqual(tickets, [1, 2]);

  words();
  const next = other();
  refusals.set(2, [new TypeError("Failed to fetch")]);
  await end();
  assert.deepEqual([player.currentItem()?.id, heard() === next, dock.title, dock.playing, dock.busy], [2, true, "Utwór 2", true, false]);
  assert.deepEqual([tickets, made[0]!.src, next.currentTime], [[1, 2], "", 0]);
  assert.deepEqual(words(), ["2?reserve=180&playing=1"]);
  assert.deepEqual(plays.filter((event) => !event.startsWith("progress")), ["complete 1"]);
  await reach(150);
  assert.equal(made[0]!.address, "/stream/3?reserve=180&length=200.0&playing=0");
  await end();
  assert.deepEqual([player.currentItem()?.id, heard() === made[0], tickets], [3, true, [1, 2, 3]]);
  await reach(199);
  await end();
  assert.deepEqual([tickets, dock.playing], [[1, 2, 3], false]);
});

test("a browser that does not say what it has loaded is given the next track in the last half a minute", async (t) => {
  const { other, reach } = await evening(t, 2);
  await reach(165, []);
  assert.equal(other().src, "");
  await reach(171, []);
  assert.equal(other().src, "/stream/2");
});

test("whatever the order, the track that waits is the one that follows", async (t) => {
  const run = async (hands: Awaited<ReturnType<typeof evening>>, passes: number): Promise<number[]> => {
    const order: number[] = [];
    for (let turn = 0; turn < passes && dock.playing; turn += 1) {
      order.push(hands.player.currentItem()!.id);
      await hands.reach(150);
      const waits = hands.other().src;
      const asked = tickets.length;
      await hands.end();
      if (dock.playing && waits !== "") assert.deepEqual([hands.heard().src, tickets.length], [waits, asked]);
      if (dock.playing && turn < passes - 1) assert.notEqual(waits, "");
    }
    return order;
  };

  const inOrder = await evening(t, 5);
  assert.deepEqual(await run(inOrder, 9), [1, 2, 3, 4, 5]);
  const round = await evening(t, 3);
  for (let turn = 0; turn < 3; turn += 1) press.cycleRepeat!();
  assert.deepEqual(await run(round, 7), [1, 2, 3, 1, 2, 3, 1]);

  const back = await evening(t, 5);
  await run(back, 3);
  for (let turn = 0; turn < 2; turn += 1) {
    press.previous!();
    await settled();
  }
  assert.equal(back.player.currentItem()?.id, 2);
  assert.deepEqual(await run(back, 9), [2, 3, 4, 5]);

  const mixed = await evening(t, 8);
  storage.set("media-shuffle-within-queue", "true");
  press.setShuffle!("current" as never);
  (queueRow as unknown as { toggleShuffleWithinQueue(): void }).toggleShuffleWithinQueue();
  const dealt = await run(mixed, 20);
  assert.deepEqual([dealt.length, new Set(dealt).size], [8, 8]);

  for (const mode of ["off", "current"]) {
    const made: FakeAudio[] = [];
    const listing = await playingFrom(t, 330, 5, source("directory", mode), made);
    const heard = (): FakeAudio => made.find((element) => !element.paused) ?? made[0]!;
    const hands = {
      player: listing.player, made, heard, other: () => made.find((element) => element !== heard())!,
      reach: async (second: number) => { heard().loaded = [[0, 200]]; heard().playTo(second); await settled(); },
      end: async () => { heard().finish(); await settled(); }
    };
    const order = await run(hands, 400);
    assert.equal(new Set(order).size, mode === "off" ? 326 : 330, mode);
    assert.equal(tickets.length, new Set(order).size + 1, mode);
  }
});

test("a change of what follows, or a wish to stop, takes the waiting track away", async (t) => {
  const { player, heard, other, reach, end } = await evening(t, 4);
  await reach(150);
  assert.equal(other().src, "/stream/2");
  press.cycleRepeat!();
  assert.equal(other().src, "");
  await reach(151);
  assert.equal(other().src, "");
  for (let turn = 0; turn < 3; turn += 1) press.cycleRepeat!();
  await reach(152);
  assert.equal(other().src, "/stream/2");
  press.setSleep!("track" as never);
  assert.equal(other().src, "");
  press.setSleep!(1 as never);
  await reach(100);
  await reach(155);
  assert.equal(other().src, "/stream/2");
  press.setSleep!(null as never);
  await player.setQueue([track(1), track(3), track(4)], 1);
  assert.equal(other().src, "");
  await reach(156);
  assert.equal(other().src, "/stream/3");
  queueRow.playAt(2);
  await settled();
  assert.deepEqual([heard().src, other().src], ["/stream/4", ""]);
  queueRow.playAt(0);
  await settled();
  await reach(157);
  queueRow.playAt(1);
  await settled();
  assert.deepEqual([heard().src, other().src, tickets.at(-1)], ["/stream/3", "", 3]);
  await end();
  assert.equal(player.currentItem()?.id, 4);
});

test("a pause stops the waiting track where it is, and playing lets it go on", async (t) => {
  const { other, reach } = await evening(t, 3);
  await reach(150);
  words();
  press.playPause!();
  await settled();
  assert.deepEqual(words().sort(), ["1?reserve=180&playing=0&ahead=50.0", "2?reserve=1&playing=0"]);
  assert.equal(other().src, "/stream/2");
  press.playPause!();
  await settled();
  assert.deepEqual(words().sort(), ["1?reserve=180&playing=1&ahead=50.0", "2?reserve=180&playing=0"]);

  press.playPause!();
  await settled();
  words();
  press.next!();
  await settled();
  assert.deepEqual([words(), dock.playing], [["2?reserve=180&playing=0", "2?reserve=180&playing=1"], true]);

  const held = await evening(t, 3);
  heldTickets = [];
  await held.reach(150);
  press.playPause!();
  heldTickets.splice(0).forEach((arrive) => arrive());
  heldTickets = null;
  await settled();
  assert.equal(held.other().src, "");
  press.playPause!();
  await settled();
  await held.reach(151);
  assert.equal(held.other().src, "/stream/2");
});

test("a jump back leaves the beginning of the next track where it is", async (t) => {
  const { player, other, reach, end } = await evening(t, 3);
  await reach(150);
  press.seek!(0.1 as never);
  await settled();
  await reach(30);
  await reach(150);
  assert.deepEqual([other().src, tickets], ["/stream/2", [1, 2]]);
  await end();
  assert.deepEqual([player.currentItem()?.id, tickets], [2, [1, 2]]);
});

test("a next track that will not come or play is no loss to the one that plays", async (t) => {
  const { player, heard, other, reach, end } = await evening(t, 4);
  refusals.set(2, [new TypeError("Failed to fetch")]);
  await reach(150);
  await reach(151);
  assert.deepEqual([tickets, other().src, dock.status], [[1, 2], "", null]);
  await clock.pass(10_000);
  await reach(152);
  assert.deepEqual([tickets, other().src], [[1, 2, 2], "/stream/2"]);
  other().breakOff(2);
  await settled();
  assert.equal(other().src, "");
  FakeAudio.files.set("/stream/2", { error: 4 });
  await clock.pass(10_000);
  await reach(153);
  await clock.pass(20_000);
  await reach(154);
  assert.deepEqual([tickets, heard().src, dock.playing], [[1, 2, 2, 2], "/stream/1", true]);
  await end();
  assert.equal(player.currentItem()?.id, 3);
});

test("a phone that lets only the first element sound gets the next track there", async (t) => {
  const { player, made, heard, other, reach, end } = await evening(t, 3);
  await reach(150);
  (other() as unknown as { blocked: boolean }).blocked = true;
  await end();
  assert.deepEqual([player.currentItem()?.id, heard() === made[0], made[0]!.src, made[1]!.src, dock.playing], [2, true, "/stream/2", "", true]);
  assert.deepEqual(tickets, [1, 2, 2]);
});

test("each track has its own loudness, whichever element it plays from", async (t) => {
  const { player, heard, reach, end } = await evening(t, 1);
  FakeAudio.files.set("/stream/2", { duration: 200 });
  await player.setQueue([{ ...(track(1) as object), gain: -8 }, { ...(track(2) as object), gain: 3 }] as never, 1);
  press.setVolume!(0.8 as never);
  assert.equal(heard().volume.toFixed(3), "0.401");
  await reach(150);
  await end();
  assert.deepEqual([player.currentItem()?.id, heard().volume], [2, 0.8]);
});

test("a long track that repeats has its beginning waiting only when the browser has let go of it", async (t) => {
  const { player, made, heard, other, reach, end } = await evening(t, 2);
  press.cycleRepeat!();
  press.cycleRepeat!();
  await reach(150);
  assert.equal(other().src, "");
  await reach(151, [[90, 200]]);
  assert.equal(other().src, "/stream/1");
  await end();
  assert.deepEqual([player.currentItem()?.id, heard() === made[1], heard().currentTime, tickets], [1, true, 0, [1, 1]]);
  await reach(150);
  await end();
  assert.deepEqual([heard() === made[1], tickets], [true, [1, 1]]);
});

test("a stream that goes quiet without a word is taken up again from the same second", async (t) => {
  const { audio } = await playing(t, 2);
  tickets.length = 0;
  audio.loaded = [[0, 80]];
  audio.playTo(60);
  await settled();
  await clock.pass(20_000);
  audio.stand();
  assert.deepEqual(tickets, []);
  await clock.pass(1000);
  assert.deepEqual(tickets, [1]);
  assert.equal(Math.floor(audio.currentTime), 80);
  assert.equal(audio.paused, false);
});

test("a slow network is not a dead one, and a connection that brings nothing gets more time with every try", async (t) => {
  const { audio } = await playing(t, 2);
  audio.playTo(40);
  await settled();
  tickets.length = 0;
  audio.stand();
  for (let step = 0; step < 10; step += 1) {
    audio.loaded = [[0, 40 + step / 10]];
    await clock.pass(2000);
  }
  await clock.pass(3000);
  assert.deepEqual(tickets, []);
  FakeAudio.files.set("/stream/1", { duration: 200, stands: true });
  await clock.pass(2000);
  assert.deepEqual(tickets, [1]);
  for (const patience of [12_000, 24_000]) {
    tickets.length = 0;
    await clock.pass(patience - 2000);
    assert.deepEqual(tickets, []);
    await clock.pass(3000);
    assert.deepEqual(tickets, [1]);
  }
  assert.equal(audio.currentTime, 40);
});

test("a stream that comes back to life while a new one is asked for plays on where it is", async (t) => {
  const { audio } = await playing(t, 2);
  audio.loaded = [[0, 40]];
  audio.playTo(40);
  await settled();
  refusals.set(1, Array.from({ length: 6 }, () => new TypeError("Failed to fetch")));
  audio.stand();
  await clock.pass(9000);
  assert.match(dock.status ?? "", /Brak sieci/);
  audio.loaded = [[0, 100]];
  audio.go();
  await clock.pass(1000);
  assert.equal(dock.status, null);
  refusals.clear();
  tickets.length = 0;
  await clock.pass(20_000);
  assert.deepEqual(tickets, []);
  assert.equal(Math.floor(audio.currentTime), 61);
});

test("a track that does not even open is asked for again after half a minute", async (t) => {
  const { audio } = await playing(t, 2);
  tickets.length = 0;
  audio.readyState = 0;
  audio.dispatchEvent(new Event("play"));
  await clock.pass(29_000);
  assert.deepEqual(tickets, []);
  await clock.pass(3000);
  assert.deepEqual(tickets, [1]);
});

test("a clock that stands over plenty of music is no reason to ask for more", async (t) => {
  const { audio } = await playing(t, 2);
  audio.loaded = [[0, 100]];
  audio.playTo(40);
  await clock.pass(1000);
  tickets.length = 0;
  words();
  audio.stand();
  await clock.pass(60_000);
  assert.deepEqual([tickets, words(), dock.busy], [[], [], false]);
});
