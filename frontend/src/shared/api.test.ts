import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { settled, storage } from "../../scripts/test-fakes.mjs";
import { stub } from "../../scripts/test-hooks.mjs";

const asked = { signIn: 0, password: 0, toasts: [] as string[] };
let answer: (yes: boolean) => void = () => undefined;
const question = (name: "signIn" | "password") => (): Promise<boolean> => {
  asked[name] += 1;
  return new Promise((resolve) => { answer = resolve; });
};
const here = (file: string): string => new URL(file, import.meta.url).href;
stub(here("./password-dialogs.ts"), { askToSignIn: question("signIn"), askForPassword: question("password") });
stub(here("./step-up.ts"), { runStepUp: async (_challenge: unknown, submit: (token: string) => Promise<void>) => submit("solved") });
stub(here("./toast.ts"), { showToast: (text: string) => { asked.toasts.push(text); } });
const api = await import("./api.ts");

interface Sent { action: string; token: string | undefined; keepalive: boolean; body: Record<string, unknown> }
/** A status of 0: nobody answers. */
type Reply = [status: number, body: unknown];
const sent: Sent[] = [];
/** What the bridge answers to each action, in order; the last answer stays. */
const replies = new Map<string, Reply[]>();
globalThis.fetch = (async (address: string, init: RequestInit = {}) => {
  const action = new URL(address, "http://media.test/").searchParams.get("action") ?? "";
  sent.push({ action, token: (init.headers as Record<string, string>)["X-CSRF-Token"], keepalive: init.keepalive === true, body: JSON.parse(String(init.body ?? "{}")) as Record<string, unknown> });
  const line = replies.get(action) ?? [];
  const [status, body] = (line.length > 1 ? line.shift() : line[0]) ?? [200, { success: true }];
  if (status === 0) throw new TypeError("Failed to fetch");
  return { ok: status < 300, status, json: async () => structuredClone(body) };
}) as unknown as typeof fetch;
const went: string[] = [];
Object.assign(globalThis, { location: Object.assign(new URL("http://media.test/music/?sort=title#x"), { assign: (address: string) => { went.push(address); }, reload: () => { went.push("reload"); } }) });

const tokens = (action: string): Array<string | undefined> => sent.filter((one) => one.action === action).map((one) => one.token);
const signedOut: Reply = [401, { error: "authentication_required", message: "Zaloguj się." }];
const state = (userId: number | null, token: string): Reply => [200, { authenticated: userId !== null, user_id: userId, csrf_token: token, captcha: { provider: "none", login: false } }];

const actions = (): string[] => sent.map((one) => one.action);

beforeEach(async () => {
  replies.clear();
  storage.clear();
  replies.set("session", [[200, { csrf_token: "first", user: { id: 7, username: "ola", is_guest: false }, preferences: {} }]]);
  await api.getSession();
  sent.length = 0;
  went.length = 0;
  Object.assign(asked, { signIn: 0, password: 0, toasts: [] });
});

test("a save with the token of an earlier session goes again with the new one, and only once", async () => {
  replies.set("auth_state", [state(7, "second")]);
  replies.set("guest_link_revoke", [[403, { error: "csrf_invalid" }], [200, { success: true }]]);
  await api.revokeAllGuestLinks();
  assert.deepEqual(tokens("guest_link_revoke"), ["first", "second"]);

  replies.set("guest_link_revoke", [[403, { error: "csrf_invalid", message: "Odśwież stronę." }]]);
  sent.length = 0;
  await assert.rejects(api.revokeAllGuestLinks(), (error: InstanceType<typeof api.ApiError>) => error.status === 403 && error.code === "csrf_invalid");
  assert.equal(tokens("guest_link_revoke").length, 2);
});

test("a request the ladder stopped goes again once a person has shown up", async () => {
  replies.set("guest_link_revoke", [[428, { error: "captcha_required", captcha: { provider: "pow", site_key: "" }, csrf_token: "third" }], [200, { success: true }]]);
  await api.revokeAllGuestLinks();
  assert.deepEqual(sent.map((one) => [one.action, one.token]), [["guest_link_revoke", "first"], ["captcha_pass", "third"], ["guest_link_revoke", "third"]]);
});

test("a puzzle of another site is left to the sign-in page, the only one whose policy admits its script", async () => {
  replies.set("login", [[428, { error: "captcha_required", captcha: { provider: "turnstile", site_key: "k" } }]]);
  await assert.rejects(api.signIn("ola", "x"), { code: "captcha_required" });
  assert.deepEqual(sent.map((one) => one.action), ["login"]);
});

test("a page of somebody who has left the browser to another person repeats nothing for them", async () => {
  replies.set("auth_state", [state(8, "theirs")]);
  replies.set("guest_link_revoke", [[403, { error: "csrf_invalid" }]]);
  void api.revokeAllGuestLinks();
  await settled(20);
  assert.deepEqual(went, ["reload"]);
  assert.equal(tokens("guest_link_revoke").length, 1);
});

test("two saves refused together ask once, and both go again after the answer", async () => {
  replies.set("guest_link_revoke", [signedOut, signedOut, [200, { success: true }]]);
  const both = Promise.all([api.revokeGuestLink(1), api.revokeGuestLink(2)]);
  await settled(20);
  assert.equal(asked.signIn, 1);
  answer(true);
  await both;
  assert.equal(tokens("guest_link_revoke").length, 4);

  replies.set("guest_link_revoke", [[403, { error: "confirm_password", two_factor: false }]]);
  const refused = api.revokeGuestLink(3);
  await settled(20);
  answer(false);
  await assert.rejects(refused, { code: "confirm_password" });
  assert.equal(asked.password, 1);
});

test("a film goes on when the session has ended: that is said once, and nobody is sent away", async () => {
  replies.set("playback_queue_save", [signedOut]);
  const queue = { device_id: "a", device_label: "", source: null, offset: 0, total: 0, media_item_id: null, position_ms: 0, is_playing: true, repeat: "off" as const, context: "" };
  for (let save = 0; save < 3; save += 1) await assert.rejects(api.savePlaybackQueue(queue), { status: 401 });
  assert.equal(asked.toasts.length, 1);
  assert.deepEqual([asked.signIn, went.length], [0, 0]);

  await assert.rejects(api.savePlaybackQueue(queue, { keepalive: true }), { status: 401 });
  assert.ok(sent.at(-1)?.keepalive);
  assert.equal(asked.toasts.length, 1);
});

test("a place in a film that nobody took waits for the network, and is told with its age", async () => {
  replies.set("playback", [[0, null]]);
  await api.recordPlayback(5, "start", 1000);
  await api.recordPlayback(5, "progress", 60_000);
  await api.recordPlayback(5, "progress", 70_000);
  sent.length = 0;
  replies.clear();
  window.dispatchEvent(new Event("online"));
  await settled(20);
  assert.deepEqual(sent.map(({ action, body }) => [action, body.event, body.position_ms]), [["playback", "start", 1000], ["playback", "progress", 70_000]]);
  assert.ok(sent.every(({ body }) => Number.isInteger(body.age_ms)));
  sent.length = 0;
  window.dispatchEvent(new Event("online"));
  await settled(20);
  assert.deepEqual(actions(), []);
});

test("what a session that ended did not let through is told after signing in, and what is refused for good is not", async () => {
  replies.set("playback", [signedOut]);
  await api.recordPlayback(5, "progress", 60_000);
  replies.set("playback", [[404, { error: "not_found" }]]);
  sent.length = 0;
  await api.getSession();
  await settled(20);
  assert.deepEqual(actions(), ["session", "playback"]);
  await api.getSession();
  await settled(20);
  assert.deepEqual(actions(), ["session", "playback", "session"]);
});

test("a page that is going away keeps its last word until it is taken", async () => {
  replies.set("playback", [[0, null]]);
  const leaving = api.recordPlayback(5, "progress", 60_000, true);
  assert.match(localStorage.getItem("media-outbox-v1:7") ?? "", /60000/);
  await leaving;
  assert.match(localStorage.getItem("media-outbox-v1:7") ?? "", /60000/);
  replies.clear();
  await api.recordPlayback(5, "progress", 61_000, true);
  assert.equal(localStorage.getItem("media-outbox-v1:7"), null);
});

test("stars given without a network are shown as given and told later; a wrong press is still refused", async () => {
  const film = { id: 5, rating: 3, favorite: false, avg_rating: 3.5, rating_count: 2, favorite_count: 0 } as never;
  replies.set("rating", [[0, null]]);
  assert.deepEqual(await api.updateRating(film, { rating: null }), { user_rating: null, user_favorite: false, avg_rating: 3.5, rating_count: 2, favorite_count: 0 });
  assert.equal((await api.updateRating(film, { favorite: true })).user_favorite, true);
  assert.match(asked.toasts[0] ?? "", /Zapisze się, gdy wróci/);
  replies.set("rating", [[403, { error: "forbidden", message: "Ocenianie jest wyłączone dla Twojej grupy." }]]);
  await assert.rejects(api.updateRating(film, { rating: 1 }), { status: 403 });
  replies.clear();
  sent.length = 0;
  window.dispatchEvent(new Event("online"));
  await settled(20);
  assert.deepEqual(sent.map(({ body }) => [body.rating, body.favorite]), [[null, undefined], [undefined, true]]);
});

test("a page that only reads goes to the sign-in page and comes back to its place", async () => {
  replies.set("collections", [signedOut]);
  await assert.rejects(api.getCollections(), { status: 401 });
  assert.deepEqual(went, ["/login/?next=%2Fmusic%2F%3Fsort%3Dtitle%23x"]);
});

test("a wrong password at signing in is an answer, not the end of a session", async () => {
  replies.set("login", [[401, { error: "invalid_credentials" }]]);
  await assert.rejects(api.signIn("ola", "x"), { status: 401 });
  assert.deepEqual([asked.signIn, went.length, asked.toasts.length], [0, 0, 0]);
});

test("a limit says when another try will work", async () => {
  const said = async (seconds: number): Promise<string> => {
    replies.set("login", [[429, { error: "too_many_requests", message: "Zbyt wiele żądań.", retry_after: seconds }]]);
    return api.signIn("ola", "x").then(() => "", (error: Error) => error.message);
  };
  const waits = [];
  for (const seconds of [0, 20, 60, 61, 840, 5940, 6000, 86_000]) waits.push((await said(seconds)).replace("Zbyt wiele żądań.", "").trim());
  assert.deepEqual(waits, [
    "", "Spróbuj ponownie za chwilę.", "Spróbuj ponownie za minutę.", "Spróbuj ponownie za 2 minuty.", "Spróbuj ponownie za 14 minut.",
    "Spróbuj ponownie za 99 minut.", "Spróbuj ponownie za 2 godziny.", "Spróbuj ponownie jutro."
  ]);
});
