import type { PresetChoice } from "./choice";

/** One preset's picture on a fading stage: a canvas, or a box a visualization draws into. */
export interface StageLayer {
  /** The preset it shows. */
  readonly id: string;
  readonly element: HTMLElement;
  /** Draws a frame; false while there is nothing to see yet. Throws when it cannot. */
  paint(time: number): boolean;
  /** Lets go of what it holds; the stage takes the element away. */
  drop(): void;
}

/**
 * A layer whose picture has to be fetched or started first: nothing to see until `start` is through,
 * and what it throws counts as the first frame's failure. One dropped meanwhile is closed on arrival.
 */
export interface StartedLayer<T> extends StageLayer {
  id: string;
  readonly made: T | null;
}

export function startedLayer<T>(
  id: string,
  element: HTMLElement,
  start: Promise<T>,
  use: { paint(made: T, time: number): boolean | void; close(made: T): void }
): StartedLayer<T> {
  let made: T | null = null;
  let problem: { error: unknown } | null = null;
  let dropped = false;
  start.then((value) => {
    if (dropped) use.close(value);
    else made = value;
  }, (error: unknown) => {
    problem = { error };
  });
  return {
    id,
    element,
    get made(): T | null {
      return made;
    },
    paint(time): boolean {
      if (problem) throw problem.error;
      return made !== null && use.paint(made, time) !== false;
    },
    drop(): void {
      dropped = true;
      if (made !== null) use.close(made);
      made = null;
    }
  };
}

/** Frames in a row the preset on screen may fail before it counts as broken; an incoming one has only its first. */
const BAD_FRAMES = 30;

interface Place<L> {
  layer: L;
  drawnAt: number;
  fadeAt: number;
  bad: number;
  /** Broken: its last picture stays until something else has come in. */
  dead: boolean;
}

/**
 * The stage of a visualizer whose presets each draw on an element of their own. The next preset
 * draws above the one on screen, unseen, and fades in (player.css, .fading-stage). A change made
 * while one is still coming in starts at once: the pictures under it stay, still, until it covers them.
 */
export class FadingStage<L extends StageLayer> {
  public readonly element: HTMLDivElement;
  private base: Place<L> | null = null;
  private incoming: Place<L> | null = null;
  private leaving: { place: Place<L>; until: number }[] = [];

  /** `failed`: a preset could not be started or drawn; `warmupMs`: how long a new one draws unseen before it fades in. */
  public constructor(
    className: string,
    private readonly fadeMs: number,
    private readonly failed: (id: string, error: unknown) => void,
    private readonly warmupMs = 0
  ) {
    this.element = document.createElement("div");
    this.element.className = `visualizer-panel__canvas visualizer-panel__canvas--webgl fading-stage ${className}`;
    this.element.style.setProperty("--fade", `${fadeMs}ms`);
  }

  /** A frame of the visualizer: what the choice asks for starts, what nobody waits for goes, and the choice learns what is seen. */
  public play(choice: PresetChoice, time: number, start: (id: string) => void): void {
    const next = choice.due(time);
    if (this.unseen && !choice.wants(this.unseen.id)) this.cancel();
    if (next !== null) {
      try {
        start(next);
      } catch (error) {
        this.failed(next, error);
      }
    }
    this.paint(time);
    const seen = this.shown?.id;
    if (seen && seen !== choice.current && choice.offers(seen)) choice.shown(seen);
  }

  /** The preset the listener sees: the one coming in from the moment its fade begins. */
  public get shown(): L | null {
    const place = this.incoming?.fadeAt ? this.incoming : this.base;
    return place && !place.dead ? place.layer : null;
  }

  /** The preset on its way, not seen yet. */
  public get unseen(): L | null {
    return this.incoming && !this.incoming.fadeAt ? this.incoming.layer : null;
  }

  /** Every layer still drawing. */
  public get layers(): L[] {
    return [this.base, this.incoming].flatMap((place) => (place && !place.dead ? [place.layer] : []));
  }

  /** A preset above the ones on the stage; one that was still unseen gives way to it. */
  public enter(layer: L): void {
    if (this.incoming?.fadeAt) {
      if (this.base) this.leaving.push({ place: this.base, until: this.incoming.fadeAt + this.fadeMs });
      this.base = this.incoming;
      this.incoming = null;
    }
    this.cancel();
    layer.element.classList.add("fading-stage__layer");
    this.element.append(layer.element);
    this.incoming = { layer, drawnAt: 0, fadeAt: 0, bad: 0, dead: false };
  }

  /** Nobody waits for the unseen preset any more. */
  public cancel(): void {
    if (!this.incoming || this.incoming.fadeAt) return;
    this.drop(this.incoming);
    this.incoming = null;
  }

  /** Takes an element off at once, wherever it is: its visualization is about to use it again. */
  public evict(element: HTMLElement): void {
    const uses = (place: Place<L> | null): place is Place<L> => place?.layer.element === element;
    for (const { place } of this.leaving) if (uses(place)) this.drop(place);
    this.leaving = this.leaving.filter(({ place }) => !uses(place));
    if (uses(this.base)) {
      this.drop(this.base);
      this.base = null;
    }
    if (uses(this.incoming)) {
      this.drop(this.incoming);
      this.incoming = null;
    }
  }

  private paint(time: number): void {
    for (const { place, until } of this.leaving) if (time >= until) this.drop(place);
    this.leaving = this.leaving.filter(({ until }) => time < until);
    for (const place of [this.base, this.incoming]) if (place && !place.dead) this.frame(place, time);
    const coming = this.incoming;
    if (!coming?.drawnAt) return;
    if (coming.fadeAt) {
      if (time - coming.fadeAt < this.fadeMs) return;
      if (this.base) this.drop(this.base);
    } else if (this.base) {
      // A frame after its first at the soonest: made visible in the same task, it would cut in.
      if (time === coming.drawnAt || time - coming.drawnAt < this.warmupMs) return;
      coming.fadeAt = time;
      coming.layer.element.classList.add("is-visible");
      return;
    }
    coming.layer.element.classList.add("is-visible");
    this.base = coming;
    this.incoming = null;
  }

  public clear(): void {
    for (const place of [this.base, this.incoming, ...this.leaving.map((entry) => entry.place)]) if (place) this.drop(place);
    this.base = null;
    this.incoming = null;
    this.leaving = [];
  }

  private frame(place: Place<L>, time: number): void {
    try {
      if (place.layer.paint(time)) place.drawnAt ||= time;
      place.bad = 0;
    } catch (error) {
      place.bad += 1;
      if (place.drawnAt && place.bad < BAD_FRAMES) return;
      place.dead = true;
      if (place === this.incoming) this.cancel();
      this.failed(place.layer.id, error);
    }
  }

  private drop(place: Place<L>): void {
    try {
      place.layer.drop();
    } catch (error) {
      console.warn("Closing a visualization failed", place.layer.id, error);
    }
    place.layer.element.classList.remove("is-visible");
    place.layer.element.remove();
  }
}
