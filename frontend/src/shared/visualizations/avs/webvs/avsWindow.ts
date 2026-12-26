// @ts-nocheck — part of this project's webvs fork (MIT), not upstream.
/**
 * AVS drew in a window some 480 lines tall, and its presets were made for that. A taller frame
 * stands for such a window, `scale` times as large: whatever AVS counted in pixels (a line's width,
 * a sprite, a shift, the size of letters) is counted in the window's and drawn that much larger.
 * Every effect's code is told the window's size too (w and h, Movement's sw and sh): told the
 * frame's, what it works out from it would be enlarged twice, and a preset that draws a few pixels
 * with one effect and blows them up with another would miss them. The exception is `movedFrame`.
 */
const WINDOW_LINES = 480;

export const windowScale = (height: number): number => Math.max(1, height / WINDOW_LINES);

/** The frame's size in pixels, the window's, and the scale between them. */
export function avsFrame(main): { w: number; h: number; avsW: number; avsH: number; scale: number } {
    const gl = main.getRctx().getGl();
    const w = gl.drawingBufferWidth;
    const h = gl.drawingBufferHeight;
    const scale = windowScale(h);
    return { avsH: Math.max(1, Math.round(h / scale)), avsW: Math.max(1, Math.round(w / scale)), h, scale, w };
}

/**
 * What the code of Movement and Dynamic Movement is told. Where a preset lays anything over every
 * other pixel it is the frame's own size: that pattern is made of the frame's pixels, and such
 * presets blow a few of them up to fill the screen (`x=x/(sw/8)`: eight squares).
 */
export function movedFrame(main): { w: number; h: number } {
    const { w, h, avsW, avsH } = avsFrame(main);
    return main.everyOtherPixel ? { h, w } : { h: avsH, w: avsW };
}
