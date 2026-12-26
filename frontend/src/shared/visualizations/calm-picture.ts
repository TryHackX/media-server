import { calmMode } from "./calm";

/**
 * How slowly the calm picture follows the real one (seconds), twice over: one step of twice the
 * length would lag as much and still let through a strobe of four to six flashes a second.
 */
const FOLLOW_SECONDS = 0.2;
/** Its pixels at most: it is a smooth picture. */
const MAX_PIXELS = 1920 * 1080;
/**
 * Between two steps where a canvas keeps 8 bits a colour (ms). Small steps are lost in the rounding,
 * and a ghost of the old picture would stay; steps this far apart leave it too faint to see.
 */
const COARSE_MS = 50;

/** A picture that follows another slowly, so that no flash gets through. */
export class SlowPicture {
  public readonly canvas = document.createElement("canvas");
  private readonly halfway = document.createElement("canvas");
  /** The canvases keep colours finer than 8 bits. */
  private fine = false;
  private drawnAt = 0;

  /** The next step takes the source as it is. */
  public restart(): void {
    this.drawnAt = 0;
  }

  /** A step towards `source`, `width × height` pixels, at `time` (ms). */
  public follow(source: CanvasImageSource, width: number, height: number, time: number): void {
    const passed = Math.min(100, time - this.drawnAt);
    if (this.drawnAt && !this.fine && passed < COARSE_MS) return;
    const scale = Math.min(1, Math.sqrt(MAX_PIXELS / (width * height)));
    const pixelWidth = Math.max(1, Math.round(width * scale));
    const pixelHeight = Math.max(1, Math.round(height * scale));
    for (const canvas of [this.halfway, this.canvas]) {
      if (canvas.width === pixelWidth && canvas.height === pixelHeight) continue;
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
      this.drawnAt = 0;
    }
    const part = this.drawnAt ? 1 - Math.exp(-passed / 1000 / FOLLOW_SECONDS) : 1;
    this.mix(this.halfway, source, part);
    this.mix(this.canvas, this.halfway, part);
    this.drawnAt = time;
  }

  /** `canvas` loses `part` of its light and gains as much of `source`: what is see-through stays so. */
  private mix(canvas: HTMLCanvasElement, source: CanvasImageSource, part: number): void {
    // `colorType` is newer than the DOM's types; a browser without it gives 8 bits, and says so.
    const context = canvas.getContext("2d", { colorType: "float16" } as CanvasRenderingContext2DSettings);
    if (!context) return;
    this.fine = (context.getContextAttributes?.() as { colorType?: string } | undefined)?.colorType === "float16";
    context.globalAlpha = part;
    context.globalCompositeOperation = "destination-out";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.globalCompositeOperation = "lighter";
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
  }
}

/**
 * In the calm mode, a slow picture in place of the one a visualizer draws. `target`: the canvas it
 * draws on, or the box that canvas is in.
 */
export class CalmPicture {
  private readonly slow = new SlowPicture();
  private source: HTMLCanvasElement | null = null;

  public constructor(private readonly target: HTMLElement) {
    this.slow.canvas.className = "calm-picture";
  }

  /** After every frame of the visualizer, before the browser shows it: a WebGL canvas is empty later. */
  public follow(time: number): void {
    if (!calmMode()) {
      this.leave();
      return;
    }
    this.source ??= this.target instanceof HTMLCanvasElement ? this.target : this.target.querySelector("canvas");
    const { source, slow } = this;
    if (!source?.width || !source.height) return;
    if (!slow.canvas.isConnected) {
      slow.restart();
      slow.canvas.style.background = source.style.background;
      source.after(slow.canvas);
      source.style.visibility = "hidden";
    }
    slow.follow(source, source.width, source.height, time);
  }

  /** The visualizer's own picture again. */
  public leave(): void {
    if (!this.slow.canvas.isConnected) return;
    this.slow.canvas.remove();
    if (this.source) this.source.style.visibility = "";
  }
}
