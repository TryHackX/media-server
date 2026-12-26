import { t } from "../i18n";
import { showToast } from "../toast";
import { onCalmChange } from "./calm";
import { failedPresets, heavyPresets, type FailedPresets, type HeavyPresets } from "./failed-presets";
import { quality } from "./quality";
import { amongFavorites } from "./random-next";
import { readStored, writeStored } from "./storage";
import type { ExternalOptions } from "./types";

export const AUTO = "auto";

/** Nothing in the list works here: every preset failed, or there never was one. */
export class NothingToPlay extends Error {}

const MINUTE_MS = 60_000;
/** A pinned preset that could not be fetched is asked for again after 5 and 10 seconds; one that Auto dealt, not for a minute. */
const RETRY_MS = 5000;
const PINNED_TRIES = 3;
const ASIDE_MS = MINUTE_MS;
/** A preset still on its way after this long counts as one that could not be fetched. */
const LOAD_LIMIT_MS = 20_000;
/** A preset whose graphics context was taken away starts again after this long, but not a third time within a minute. */
const COMEBACK_MS = 1000;
const LOSSES = 3;
/** Failures in a row after which Auto waits: it is the machine then, not the presets. */
const STREAK = 6;
/**
 * A preset is too heavy for this device when it gives fewer than some 22 frames a second over two such
 * stretches in a row: in the first its programs may still compile, and its picture gets smaller (adaptive.ts).
 */
const SLOW_FRAME_MS = 45;
const STRETCH_MS = 5000;
/** A frame this long, alone, is a pause: a hidden tab, a page busy with something else. */
const PAUSE_MS = 1000;

export interface ChoiceSetup {
  /** The visualizer's id: its failed presets are kept under it. */
  visualizer: string;
  /** Where the choice is remembered, and the choice when nothing is. */
  key: string;
  fallback?: string | null;
  options: ExternalOptions;
  /** How long Auto shows a preset. */
  seconds: number;
  /** The presets of the list, in its order; the failed ones may be among them. */
  members(): readonly string[];
  /** Whether the list has a preset, for lists of thousands. */
  has?(id: string): boolean;
  /** What › steps through from a pinned preset, when that is not the whole list. */
  steps?(): readonly string[];
  /** What Auto deals when it is not dealing favourites (Shadery: what follows the music; in the calm mode nothing that flashes by nature). */
  dealt?(id: string): boolean;
  /** Presets Auto deals as one (VoltViz: a visualization with its variants). */
  card?(id: string): string;
  /** The graphics card is gone: until the visualizer starts afresh nothing fails and nothing is dealt. */
  lost?(): boolean;
  /** A failure may be the browser's (failed-presets.ts). */
  doubtful?: boolean;
  /** The choice or the list changed by itself. */
  changed(): void;
  random?: () => number;
}

/**
 * What a visualizer shows: the preset the listener pinned, or the ones Auto deals. The visualizer
 * asks `due` every frame, starts what it is given, drops what it started when `wants` says no, and
 * reports how it went: `shown`, `fail` or `miss`. The rules are the same everywhere:
 *
 * - Auto deals like a shuffled deck, every preset once before any comes back, among the favourites
 *   when the list has at least two of them: one favourite is not a choice.
 * - A preset that failed leaves the list; the choice remembered in the browser is not touched.
 * - One too heavy for this device stays in the list too, and Auto goes on from it and passes it over.
 * - A preset that could not be fetched stays in the list. Auto passes it over for a while; a pinned
 *   one is asked for again, and in the end what played before the choice comes back.
 */
export class PresetChoice {
  private pinned: string;
  /** The last choice that did reach the screen. */
  private safe = AUTO;
  private onScreen = "";
  private coming = "";
  private waited = 0;
  private now = 0;
  private switchAt = 0;
  /** › pressed in Auto while a preset was on its way: another follows as soon as that one is seen. */
  private again = false;
  private favorites: ReadonlySet<string> | null;
  private resume: string | undefined;
  private readonly seen = new Set<string>();
  private readonly failed: FailedPresets;
  private readonly aside = new Map<string, number>();
  private readonly heavy: HeavyPresets;
  /** Of the stretch being watched: when it began, its frames, and whether the one before it was slow. */
  private stretch = { from: 0, frames: 0, slow: false };
  private paused = false;
  /** The presets that proved too heavy one after another. */
  private heavies: string[] = [];
  private tries = 0;
  private streak = 0;
  private losses: number[] = [];
  private readonly persist: boolean;
  private readonly random: () => number;
  private readonly online = (): void => {
    this.aside.clear();
    this.tries = 0;
  };
  /** The calm mode may forbid what Auto has just dealt (a visualization that flashes by nature). */
  private readonly calmed = onCalmChange(() => {
    if (this.auto && !this.favorites && this.onScreen && this.setup.dealt?.(this.onScreen) === false) this.hurry();
  });

  public constructor(private readonly setup: ChoiceSetup) {
    const { options, key, visualizer } = setup;
    this.persist = options.persist !== false;
    this.random = setup.random ?? Math.random;
    this.failed = failedPresets(visualizer);
    this.heavy = heavyPresets(visualizer);
    this.favorites = options.autoFilter?.length ? new Set(options.autoFilter) : null;
    this.resume = options.resume;
    const wanted = options.preset !== undefined && this.offers(options.preset) ? options.preset : readStored(key) ?? setup.fallback ?? AUTO;
    this.pinned = this.offers(wanted) ? wanted : AUTO;
    window.addEventListener("online", this.online);
  }

  public dispose(): void {
    window.removeEventListener("online", this.online);
    this.calmed();
  }

  /** "auto", or the preset pinned. */
  public get chosen(): string {
    return this.pinned;
  }

  /** The preset on screen, "" before the first. */
  public get current(): string {
    return this.onScreen;
  }

  public get auto(): boolean {
    return this.pinned === AUTO;
  }

  /** In the list and not known to fail. */
  public offers(id: string): boolean {
    return !this.failed.has(id) && (this.setup.has ? this.setup.has(id) : this.setup.members().includes(id));
  }

  public list(): readonly string[] {
    return this.setup.members().filter((id) => !this.failed.has(id));
  }

  public choose(id: string): void {
    this.pinned = this.offers(id) ? id : AUTO;
    this.tries = 0;
    this.again = false;
    this.aside.delete(id);
    if (this.auto) {
      this.safe = AUTO;
      this.hurry();
    }
    if (this.persist && id === this.pinned) writeStored(this.setup.key, id);
  }

  /** ›: the one after the pinned preset, pinned in its turn; in Auto the next one, now. */
  public next(): void {
    if (this.auto) {
      if (this.coming) this.again = true;
      else this.hurry();
      return;
    }
    const list = this.setup.steps?.() ?? this.list();
    const following = list[(list.indexOf(this.pinned) + 1) % Math.max(1, list.length)];
    if (following === undefined) return;
    this.choose(following);
    this.setup.changed();
  }

  /** Auto over these presets only, or over the whole list; the one on screen goes at once when it is none of them. */
  public setFavorites(ids: readonly string[] | null): void {
    this.favorites = ids?.length ? new Set(ids) : null;
    const among = this.favorites && this.onScreen ? amongFavorites(this.list(), this.favorites) : null;
    if (this.auto && among && !among.includes(this.onScreen)) this.hurry();
  }

  /** The list is another pack's now: Auto shows it at once, and so does a pinned preset it does not have. */
  public relist(): void {
    if (this.auto || !this.offers(this.pinned)) {
      this.pinned = AUTO;
      this.hurry();
    }
    this.setup.changed();
  }

  /** Auto changes at the next frame. */
  public hurry(): void {
    this.switchAt = 0;
  }

  /** What to start now, or null to go on. */
  public due(time: number): string | null {
    // A closed panel or a hidden tab draws no frames, and nothing is late meanwhile.
    const passed = Math.max(0, time - this.now);
    this.waited += Math.min(100, passed);
    this.now = time;
    if (this.setup.lost?.()) return null;
    this.watch(passed);
    if (this.coming && this.waited > LOAD_LIMIT_MS) this.miss(this.coming);
    if (!this.auto && !this.offers(this.pinned)) this.pinned = AUTO;
    if (this.coming && this.wants(this.coming) && this.offers(this.coming)) return null;
    this.coming = "";
    let next: string | null = null;
    if (!this.auto) next = this.pinned !== this.onScreen && this.reachable(this.pinned) ? this.pinned : null;
    else if (time >= this.switchAt) {
      next = this.draw();
      this.switchAt = time + RETRY_MS;
    }
    if (next === null) return null;
    this.coming = next;
    this.waited = 0;
    return next;
  }

  /** Whether a preset on its way is still to be shown. */
  public wants(id: string): boolean {
    return id === (this.auto ? this.coming : this.pinned);
  }

  /** `id` is on screen: Auto keeps it for its time, or for `times` as long. */
  public shown(id: string, times = 1): void {
    this.onScreen = id;
    this.stretch = { from: this.now, frames: 0, slow: false };
    if (this.coming === id) this.coming = "";
    this.seen.add(this.cardOf(id));
    this.aside.delete(id);
    this.streak = 0;
    this.switchAt = this.again ? 0 : this.now + this.setup.seconds * 1000 * times;
    this.again = false;
    if (id !== this.pinned) return;
    this.tries = 0;
    this.safe = id;
  }

  /** How far through its turn in Auto the preset on screen is, 0 to 1; a pinned one stays at 0. */
  public progress(): number {
    const turn = this.setup.seconds * 1000;
    return this.auto && this.switchAt > 0 ? Math.min(1, Math.max(0, 1 - (this.switchAt - this.now) / turn)) : 0;
  }

  /** The preset itself failed: out of the list. */
  public fail(id: string): void {
    if (!id || this.setup.lost?.()) return;
    if (this.coming === id) this.coming = "";
    if (this.onScreen === id) this.onScreen = "";
    if (this.failed.has(id)) return;
    this.failed.add(id, this.setup.doubtful);
    if (this.pinned === id) this.pinned = AUTO;
    this.streak += 1;
    if (this.streak < STREAK) this.hurry();
    else {
      this.streak = 0;
      this.switchAt = this.now + RETRY_MS;
    }
    this.setup.changed();
  }

  /** The preset could not be fetched: the network's fault, not its own. */
  public miss(id: string): void {
    if (this.coming === id) this.coming = "";
    if (id !== this.pinned) {
      this.aside.set(id, this.now + ASIDE_MS);
      this.switchAt = this.now + RETRY_MS;
      return;
    }
    this.tries += 1;
    this.aside.set(id, this.now + RETRY_MS * this.tries);
    if (this.tries < PINNED_TRIES) return;
    this.tries = 0;
    this.pinned = this.offers(this.safe) ? this.safe : AUTO;
    showToast(t("Nie udało się pobrać presetu. Sprawdź połączenie z internetem."), "error");
    this.setup.changed();
  }

  /**
   * The graphics context `ids` drew with was taken away, which is no fault of theirs: they start
   * again in a moment. The third time within a minute this machine cannot draw them, and every
   * preset of `kind` is out of the list.
   */
  public gone(ids: readonly string[], kind: readonly string[] = ids): void {
    this.losses = [...this.losses.filter((at) => this.now - at < MINUTE_MS), this.now];
    if (this.losses.length >= LOSSES) {
      for (const id of kind) this.fail(id);
      return;
    }
    for (const id of ids) {
      if (this.coming === id) this.coming = "";
      if (this.onScreen === id) this.onScreen = "";
      this.resume = id;
      this.switchAt = this.now + COMEBACK_MS;
      this.aside.set(id, this.switchAt);
    }
  }

  /** Nothing is on screen any more: the next frame starts afresh. */
  public reset(): void {
    this.onScreen = "";
    this.coming = "";
    this.hurry();
  }

  /** Not waiting for its next try after it could not be fetched. */
  public reachable(id: string): boolean {
    return this.now >= (this.aside.get(id) ?? 0);
  }

  /** Whether this device keeps up with the preset on screen; when it does not, Auto goes on. */
  private watch(passed: number): void {
    const pause = passed > PAUSE_MS && !this.paused;
    this.paused = pause;
    if (pause || !this.onScreen || this.coming || quality() === "full") {
      this.stretch = { from: this.now, frames: 0, slow: false };
      return;
    }
    this.stretch.frames += 1;
    const { from, frames, slow: before } = this.stretch;
    if (this.now - from < STRETCH_MS) return;
    const slow = (this.now - from) / frames > SLOW_FRAME_MS;
    this.stretch = { from: this.now, frames: 0, slow };
    if (!slow) this.heavies = [];
    if (!slow || !before || this.heavies.length >= STREAK || this.heavies.includes(this.onScreen)) return;
    this.heavies.push(this.onScreen);
    this.heavy.add(this.onScreen);
    // Everything is slow: it is the machine, and nothing is to be learnt of presets until one runs well.
    if (this.heavies.length === STREAK) this.heavy.forget(this.heavies);
    else if (this.auto) this.hurry();
  }

  private cardOf(id: string): string {
    return this.setup.card?.(id) ?? id;
  }

  private draw(): string | null {
    const first = this.resume;
    this.resume = undefined;
    if (first !== undefined && this.offers(first)) return first;
    const list = this.list();
    const among = amongFavorites(list, this.favorites);
    const { dealt } = this.setup;
    const possible = (among ?? list).filter((id) => id !== this.onScreen && this.reachable(id));
    const fitting = !among && dealt ? possible.filter(dealt) : possible;
    const willing = fitting.length ? fitting : possible;
    const light = quality() === "full" ? willing : willing.filter((id) => !this.heavy.has(id));
    const pool = light.length ? light : willing;
    let fresh = pool.filter((id) => !this.seen.has(this.cardOf(id)));
    if (!fresh.length) {
      this.seen.clear();
      const last = this.cardOf(this.onScreen);
      fresh = pool.filter((id) => this.cardOf(id) !== last);
      if (!fresh.length) fresh = pool;
    }
    const cards = [...new Set(fresh.map((id) => this.cardOf(id)))];
    const card = cards[Math.floor(this.random() * cards.length)];
    const members = fresh.filter((id) => this.cardOf(id) === card);
    return members[Math.floor(this.random() * members.length)] ?? null;
  }
}
