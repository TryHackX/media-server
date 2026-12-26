// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
import { mountCanvas2D } from '../lib/canvas2d';
import type { VisualizerFactory } from '../runtime/types';
import { drawnOnce, Pictures } from '../../../lights';

interface Particle {
  id: number;
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
  color: { h: number; s: number; l: number };
  life: number;
  maxLife: number;
  growth: number;
  wobbleSpeed: number;
  wobbleOffset: number;
}

const MOST_PUFFS = 400;
const PUFF_SIDE = 128;

/** Fork: a puff of a colour drawn once, a 3D-ish volumetric gradient; a new one for each puff in every frame was too much. */
const puffs = new Pictures(200);
function puffOf({ h, s, l }: { h: number; s: number; l: number }): HTMLCanvasElement {
  // Nobody tells apart hues four degrees and shades three percent away from each other.
  const [hue, light] = [Math.round(h / 4) * 4, Math.round(l / 3) * 3];
  return puffs.get(`${hue} ${s} ${light}`, () => drawnOnce(PUFF_SIDE, (ctx) => {
    const radius = PUFF_SIDE / 2;
    const grad = ctx.createRadialGradient(-radius * 0.2, -radius * 0.2, 0, 0, 0, radius);
    // Highlight
    grad.addColorStop(0, `hsla(${hue}, ${s}%, ${Math.min(100, light + 30)}%, 1)`);
    // Midtone
    grad.addColorStop(0.4, `hsla(${hue}, ${s}%, ${light}%, 0.9)`);
    // Shadow/Edge
    grad.addColorStop(1, `hsla(${hue}, ${s}%, ${Math.max(0, light - 20)}%, 0)`);
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(0, 0, radius, 0, Math.PI * 2);
    ctx.fill();
  }));
}

const FluidSmoke: VisualizerFactory = ({ container, settings: initialSettings }) => {
  const c = mountCanvas2D(container);
  const canvas = c.canvas;
  const ctx = c.ctx;

  const particles: Particle[] = [];
  let particleIdCounter = 0;
  let latestSettings = initialSettings;

  let time = 0;
  let sinceDrip = 0;

  const spawnParticles = (x: number, y: number, color: {h: number, s: number, l: number}, count: number, intensity: number) => {
    const currentSettings = latestSettings;
    for (let i = 0; i < count; i++) {
      // Fork: at most so many, and fewer new ones as they near it; loud music made 1,700.
      if (Math.random() < (particles.length / MOST_PUFFS) ** 2) continue;
      const angle = Math.random() * Math.PI * 2;
      const speed = Math.random() * 2 * intensity * currentSettings.speed;
      particles.push({
        id: particleIdCounter++,
        x: x + (Math.random() - 0.5) * 40,
        y: y + (Math.random() - 0.5) * 40,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed - (1 + Math.random() * 2) * currentSettings.speed, // Drift upwards
        radius: (10 + Math.random() * 30) * currentSettings.scale,
        color: {
          h: (color.h + (Math.random() - 0.5) * 20 + currentSettings.hueShift) % 360,
          s: color.s,
          l: color.l + (Math.random() - 0.5) * 10
        },
        life: 1.0,
        maxLife: 0.005 + Math.random() * 0.01, // Decay rate
        growth: (0.5 + Math.random() * 1.5) * currentSettings.scale,
        wobbleSpeed: 0.02 + Math.random() * 0.05,
        wobbleOffset: Math.random() * Math.PI * 2
      });
    }
  };

  return {
    resize: (w, h, dpr) => c.resize(w, h, dpr),
    frame({ audio, settings, dt }) {
      latestSettings = settings;
      const w = canvas.width;
      const h = canvas.height;
      const currentSettings = settings;
      // Fork: upstream moved the smoke by the frame; this many of its sixtieths of a second have passed.
      const k = dt * 60;
      const several = (count: number) => Math.floor(count * k + Math.random());
      time += k * currentSettings.speed;
      sinceDrip += k * currentSettings.speed;

      const dataArray = audio.spectrum({ fftSize: 256, smoothing: 0.8 });

      const bass = dataArray.slice(0, 5).reduce((a, b) => a + b, 0) / 5;
      const mid = dataArray.slice(10, 30).reduce((a, b) => a + b, 0) / 20;
      const treble = dataArray.slice(40, 80).reduce((a, b) => a + b, 0) / 40;

      // Clear background to solid black
      ctx.globalCompositeOperation = 'source-over';
      ctx.fillStyle = '#0a0a0a';
      ctx.fillRect(0, 0, w, h);

      const cx = w / 2;
      const cy = h / 2;

      // Spawn new particles based on audio
      // Orange for bass (top left drift)
      if (bass > 180) {
        spawnParticles(cx - 50, cy - 50, {h: 25, s: 100, l: 50}, several(Math.floor((bass - 180) / 10)), bass / 255);
      }
      // Green for mid (top right drift)
      if (mid > 140) {
        spawnParticles(cx + 50, cy - 50, {h: 110, s: 90, l: 55}, several(Math.floor((mid - 140) / 10)), mid / 255);
      }
      // Yellow for treble (bottom drift)
      if (treble > 100) {
        spawnParticles(cx, cy + 100, {h: 55, s: 100, l: 50}, several(Math.floor((treble - 100) / 10)), treble / 255);
      }

      // Continuous slow spawn to keep it alive even when quiet
      if (sinceDrip >= 5) {
        sinceDrip %= 5;
        spawnParticles(cx, cy, {h: 25, s: 100, l: 50}, 1, 0.2);
        spawnParticles(cx, cy, {h: 110, s: 90, l: 55}, 1, 0.2);
      }

      // Sort particles by life so newer ones draw on top (or vice versa depending on desired effect)
      // Drawing older (larger, faded) ones first makes it look more like volumetric smoke
      particles.sort((a, b) => a.life - b.life);

      // Draw particles
      // We use 'source-over' for thick, opaque smoke, or 'screen' for glowing smoke.
      // The reference image is very opaque and thick, so 'source-over' with soft gradients is best.
      ctx.globalCompositeOperation = 'source-over';

      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];

        // Update physics
        p.x += (p.vx + Math.sin(time * p.wobbleSpeed + p.wobbleOffset) * 2 * currentSettings.speed) * k;
        p.y += p.vy * k;
        p.radius += p.growth * currentSettings.speed * k;
        p.life -= p.maxLife * currentSettings.speed * k;

        // Add some turbulence based on audio
        p.vx += (Math.random() - 0.5) * (bass / 255) * 0.5 * Math.sqrt(k);
        p.vy += (Math.random() - 0.5) * (bass / 255) * 0.5 * Math.sqrt(k);

        // Friction
        p.vx *= Math.pow(0.98, k);
        p.vy *= Math.pow(0.98, k);

        if (p.life <= 0 || p.radius > Math.max(w, h)) {
          particles.splice(i, 1);
          continue;
        }

        // Draw
        // Easing for opacity to make it fade out smoothly
        ctx.globalAlpha = Math.pow(p.life, 1.5) * 0.8;
        ctx.drawImage(puffOf(p.color), p.x - p.radius, p.y - p.radius, p.radius * 2, p.radius * 2);
      }
      ctx.globalAlpha = 1;
    },
    dispose() {
      particles.length = 0;
      canvas.remove();
    },
  };
};

export default FluidSmoke;
