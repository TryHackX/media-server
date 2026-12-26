interface Support {
  /** WebGL 2 with a float format to draw into (the HDR pipeline). */
  drawn: boolean;
  /** Shaders are compiled while the page goes on (Chrome, Safari; not Firefox). */
  background: boolean;
}

let support: Support | null = null;

/** What this browser can do, asked once. */
function asked(): Support {
  if (support) return support;
  support = { drawn: false, background: false };
  try {
    const gl = document.createElement("canvas").getContext("webgl2");
    if (gl) {
      support.drawn = Boolean(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"));
      support.background = Boolean(gl.getExtension("KHR_parallel_shader_compile"));
      // The probe's context is given back at once: browsers allow only so many.
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    }
  } catch { /* neither */ }
  return support;
}

/** Whether the Fable visualizations can be drawn. Internal's list and the panel's search both go by it, so neither offers a preset the other does not. */
export const fableSupported = (): boolean => asked().drawn;
export const compilesInBackground = (): boolean => asked().background;
