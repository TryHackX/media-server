import { drawnOnce } from "./lights";
import type { FlatVisualization } from "./types";
import { clear, frequencyAverage, frequencyValue, hsla, seeded, title } from "./utils";

interface SpectrumOptions {
  id: string;
  label: string;
  hue: number;
  mirror?: boolean;
  snow?: number;
  particles?: boolean;
  glitch?: boolean;
}

interface Particle {
  x: number; y: number; z: number; speed: number; zSpeed: number; size: number; drift: number;
  snowflake: boolean; rotation: number; rotationSpeed: number; alpha: number;
}

const FLAKE_SIDE = 192;
const FLAKE_FONT = 112;
const DOT_SIDE = 48;
const DOT_RADIUS = 10;

/** A dot and a flake, each drawn once with the light around it. */
interface Snow { dot: HTMLCanvasElement; flake: HTMLCanvasElement | null }

/** The flake is a letter of the icon font: until that has come there is a dot in its place. */
function snowPictures(light: number): Snow {
  const lit = (context: CanvasRenderingContext2D, size: number): void => {
    context.fillStyle = "#e8f7ff";
    context.shadowColor = "rgb(174 224 255 / 60%)";
    context.shadowBlur = size * light;
  };
  const snow: Snow = {
    dot: drawnOnce(DOT_SIDE, (context) => {
      lit(context, DOT_RADIUS * 4);
      context.beginPath();
      context.arc(0, 0, DOT_RADIUS, 0, Math.PI * 2);
      context.fill();
    }),
    flake: null
  };
  const font = `900 ${FLAKE_FONT}px "Font Awesome 7 Free"`;
  void document.fonts.load(font, "\uf2dc").then((faces) => {
    if (!faces.length) return;
    snow.flake = drawnOnce(FLAKE_SIDE, (context) => {
      lit(context, FLAKE_FONT / 1.7);
      context.font = font;
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText("\uf2dc", 0, 0);
    });
  }, () => undefined);
  return snow;
}

function spectrum(options: SpectrumOptions): FlatVisualization {
  let particles: Particle[] = [];
  let snow: { near: Snow; far: Snow };
  const ensureParticles = (count: number, width: number, height: number): void => {
    if (particles.length === count) return;
    particles = Array.from({ length: count }, (_, index) => ({
      x: seeded(index, 2) * width,
      y: seeded(index, 3) * height,
      z: 0.34 + seeded(index, 9) * 2.7,
      speed: 78 + seeded(index, 4) * 166,
      zSpeed: 0.2 + seeded(index, 12) * 0.39,
      size: seeded(index, 7) > 0.965 ? 13 + seeded(index, 5) * 13 : 0.8 + seeded(index, 5) * 2.45,
      drift: (seeded(index, 6) * 2 - 1) * 0.4,
      snowflake: seeded(index, 7) > 0.965,
      rotation: seeded(index, 8) * Math.PI * 2,
      rotationSpeed: (seeded(index, 10) - 0.5) * 0.9,
      alpha: 0.18 + seeded(index, 11) * 0.68
    }));
  };
  const updateSnow = (particle: Particle, frame: Parameters<FlatVisualization["render"]>[0], bass: number): void => {
    const elapsed = Math.min(0.04, frame.delta / 1000);
    if (particle.snowflake) particle.z -= elapsed * particle.zSpeed * (0.92 + bass * 0.12);
    const perspective = 1 / Math.max(0.08, particle.z);
    particle.y += particle.speed * elapsed * (particle.snowflake ? Math.min(3.1, perspective) : 1) * (0.94 + bass * 0.12);
    particle.x += Math.sin(particle.rotation) * particle.drift * elapsed * 60 * (particle.snowflake ? perspective : 1);
    particle.rotation += particle.rotationSpeed * elapsed;
    if (particle.z <= 0.04 || particle.y > frame.height + 260 || particle.x < -260 || particle.x > frame.width + 260) {
      particle.z = particle.snowflake ? 1.5 + Math.random() * 2.5 : 0.55 + Math.random() * 2.4;
      particle.x = Math.random() * frame.width;
      particle.y = -20 - Math.random() * frame.height * 0.22;
    }
  };
  const drawSnow = (particle: Particle, frame: Parameters<FlatVisualization["render"]>[0], foreground: boolean): void => {
    const { context } = frame;
    const scale = 1 / Math.max(0.08, particle.z);
    if ((scale >= 0.92) !== foreground) return;
    const size = particle.snowflake ? particle.size * scale : particle.size * Math.max(0.45, scale);
    let alpha = Math.min(0.96, particle.alpha * (0.45 + scale * 0.58));
    if (particle.z < 0.36) alpha *= Math.max(0, particle.z / 0.36);
    if (alpha <= 0.01) return;
    const x = particle.x;
    const y = particle.y;
    context.save();
    context.translate(x, y);
    context.rotate(particle.rotation);
    // The light lies under the snow too, and shows through it.
    context.globalAlpha = alpha * (1.6 - 0.6 * alpha);
    const { dot, flake } = foreground ? snow.near : snow.far;
    if (flake && particle.snowflake && size > 3) {
      const side = size * 1.7 * FLAKE_SIDE / FLAKE_FONT;
      context.drawImage(flake, -side / 2, -side / 2, side, side);
    } else {
      const side = Math.max(0.68, size * 0.25) * DOT_SIDE / DOT_RADIUS;
      context.drawImage(dot, -side / 2, -side / 2, side, side);
    }
    context.restore();
  };
  return {
    id: options.id,
    label: options.label,
    fftSize: options.particles ? 4096 : 2048,
    smoothing: 0.84,
    reset: () => { particles = []; },
    render(frame) {
      clear(frame, `hsl(${options.hue} 58% 14%)`);
      const { context, width, height, time } = frame;
      const count = Math.max(36, Math.min(128, Math.floor(width / 11)));
      const gap = Math.max(1.5, width / count * 0.14);
      const barWidth = width / count - gap;
      const bass = frequencyAverage(frame, 35, 180);
      if (options.snow) {
        snow ??= { near: snowPictures(0.28), far: snowPictures(0.16) };
        context.imageSmoothingQuality = "high";
        ensureParticles(options.snow, width, height);
        for (const particle of particles) updateSnow(particle, frame, bass);
        [...particles].sort((a, b) => b.z - a.z).forEach((particle) => drawSnow(particle, frame, false));
      }
      for (let index = 0; index < count; index += 1) {
        const progress = index / Math.max(1, count - 1);
        const sourceProgress = options.mirror ? Math.abs(progress - 0.5) * 2 : progress;
        const value = frequencyValue(frame, sourceProgress);
        const barHeight = Math.max(2, value * height * (options.mirror ? 0.72 : 0.84));
        const x = index * (barWidth + gap) + gap / 2;
        const hue = options.hue + progress * 82 + (options.glitch ? Math.sin(time / 90 + index) * 24 : 0);
        context.fillStyle = hsla(hue, 0.5 + value * 0.5, 55 + value * 18);
        if (options.glitch && value > 0.62 && (index + Math.floor(time / 70)) % 7 === 0) {
          context.fillRect(x + Math.sin(time / 18 + index) * 9, height - barHeight, barWidth, barHeight);
        } else if (options.particles) {
          const dots = Math.max(1, Math.round(barHeight / 13));
          for (let dot = 0; dot < dots; dot += 1) {
            const radius = Math.max(1.2, barWidth * 0.34);
            context.beginPath();
            context.arc(x + barWidth / 2, height - dot * 13 - radius, radius, 0, Math.PI * 2);
            context.fill();
          }
        } else {
          context.fillRect(x, height - barHeight, barWidth, barHeight);
        }
      }
      if (options.snow) {
        [...particles].sort((a, b) => b.z - a.z).forEach((particle) => drawSnow(particle, frame, true));
      }
      title(frame, options.label);
    }
  };
}

export const spectrumVisualizers: FlatVisualization[] = [
  spectrum({ id: "snow-spectrum", label: "Snow Spectrum", hue: 202, mirror: true, snow: 430 }),
  spectrum({ id: "particle-spectrum", label: "Particle Spectrum", hue: 276, particles: true }),
  spectrum({ id: "glitch-spectrum", label: "Glitch Spectrum", hue: 326, glitch: true })
];
