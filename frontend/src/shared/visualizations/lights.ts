/**
 * Light around things on a 2D canvas. `shadowBlur` blurs every thing it is set for, anew in every
 * frame: a few hundred notes or snowflakes took most of the frame. A picture of the light made once,
 * or two wide faint lines under a sharp one, look much the same and cost next to nothing.
 */

/** A picture drawn once, blur and all; its middle is at (0, 0). */
export function drawnOnce(width: number, draw: (context: CanvasRenderingContext2D) => void, height = width): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (context) {
    context.translate(width / 2, height / 2);
    draw(context);
  }
  return canvas;
}

/** Pictures made when they are first asked for; past `most` of them all go. */
export class Pictures {
  private readonly made = new Map<string, HTMLCanvasElement>();

  public constructor(private readonly most: number) {}

  public get(key: string, make: () => HTMLCanvasElement): HTMLCanvasElement {
    let picture = this.made.get(key);
    if (!picture) {
      if (this.made.size >= this.most) this.made.clear();
      this.made.set(key, picture = make());
    }
    return picture;
  }
}

const SIDE = 64;

/** A round light of one colour, fading out from the middle. */
function lightOf(colour: string): HTMLCanvasElement {
  return drawnOnce(SIDE, (context) => {
    const fading = context.createRadialGradient(0, 0, 0, 0, 0, SIDE / 2);
    for (let step = 0; step <= 8; step += 1) {
      const out = step / 8;
      fading.addColorStop(out, `rgba(255, 255, 255, ${(Math.exp(-4 * out * out) * (1 - out ** 6)).toFixed(3)})`);
    }
    context.fillStyle = fading;
    context.fillRect(-SIDE / 2, -SIDE / 2, SIDE, SIDE);
    context.globalCompositeOperation = "source-in";
    context.fillStyle = colour;
    context.fillRect(-SIDE / 2, -SIDE / 2, SIDE, SIDE);
  });
}

/** The lights of the colours asked for so far. */
export class Lights {
  private readonly made = new Pictures(64);

  /** The light `shadowBlur = blur` lays around a disc at (x, y), `radius` pixels wide to each side and `high` up and down. */
  public draw(context: CanvasRenderingContext2D, colour: string, x: number, y: number, blur: number, radius: number, high = radius): void {
    const light = this.made.get(colour, () => lightOf(colour));
    const { globalAlpha } = context;
    // The blur is a Gaussian of half its size: the smaller the disc in it, the fainter its light.
    context.globalAlpha = globalAlpha * (1 - Math.exp(-2 * radius * high / (blur * blur)));
    const [wide, tall] = [radius + blur, high + blur];
    context.drawImage(light, x - wide, y - tall, wide * 2, tall * 2);
    context.globalAlpha = globalAlpha;
  }
}

/**
 * Strokes the path as `stroke()` does, over the light `shadowBlur = blur` would lay around it;
 * `strength` is the alpha of the shadow's colour.
 */
export function strokeLit(context: CanvasRenderingContext2D, blur: number, strength = 1): void {
  const { globalAlpha, lineWidth } = context;
  const light = strength * (1 - Math.exp(-0.8 * lineWidth / Math.max(0.01, blur)));
  for (const [wide, share] of [[1.5, 0.4], [0.65, 0.5]] as const) {
    context.globalAlpha = globalAlpha * light * share;
    context.lineWidth = lineWidth + blur * wide;
    context.stroke();
  }
  context.globalAlpha = globalAlpha;
  context.lineWidth = lineWidth;
  context.stroke();
}
