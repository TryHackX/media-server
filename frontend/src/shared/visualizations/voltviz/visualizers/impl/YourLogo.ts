// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
// Fork: no React overlay (SVG upload, colour toggle): the adapter hands it the paths of a logo from
// the build (vendor/voltviz-logos), read out of an SVG (../../svg-logo) or traced from a picture (../../logo).
import { beatStrength, STRONG_BEAT } from '../lib/audio';
import { mountCanvas2D } from '../lib/canvas2d';
import { middleOf, rotation } from '../lib/rotation';
import type { VisualizerFactory } from '../runtime/types';
import type { TracedPath } from '../../logo';

type YourLogoApi = {
  /** Returns true when there is something to draw. */
  loadPaths(paths: TracedPath[]): boolean;
};

const YourLogo: VisualizerFactory = ({ container }) => {
  const c = mountCanvas2D(container);
  const canvas = c.canvas;
  const ctx = c.ctx;

  let activeCopies = new Map<number, { dir: number, freqBin: number }>();
  let logoPaths: TracedPath[] | null = null;

  // Particles
  const particles: { x: number, y: number, z: number, vx: number, vy: number, vz: number, life: number, maxLife: number, color: string }[] = [];

  let time = 0;

  return {
    resize: (w, h, dpr) => c.resize(w, h, dpr),
    frame({ audio, settings }) {
      // Nothing is drawn until an SVG has been uploaded
      const svgPaths = logoPaths;
      if (!svgPaths) return;
      const w = canvas.width;
      const h = canvas.height;
      const currentSettings = settings;
      time += 0.01 * currentSettings.speed;

      const dataArray = audio.spectrum({ fftSize: 512, smoothing: 0.8 });

      const bass = dataArray.slice(0, 10).reduce((a, b) => a + b, 0) / 10;
      const treble = dataArray.slice(50, 150).reduce((a, b) => a + b, 0) / 100;

      // Beat-driven switching of 3D copies: a strong heard beat (accents, without a confident
      // tempo, never reach STRONG_BEAT)
      const isBeat = beatStrength(audio) >= STRONG_BEAT;

      if (isBeat || activeCopies.size === 0) {
        const closedIndices: number[] = [];
        svgPaths.forEach((item, idx) => {
          const path = item.path;
          if (path.length > 2) {
            const first = path[0];
            const last = path[path.length - 1];
            if (Math.hypot(first[0] - last[0], first[1] - last[1]) < 0.05) {
              closedIndices.push(idx);
            }
          }
        });

        closedIndices.sort(() => Math.random() - 0.5);
        const numToPick = Math.max(1, Math.floor(closedIndices.length * 0.75));

        const newActive = new Map<number, { dir: number, freqBin: number }>();
        closedIndices.slice(0, numToPick).forEach(idx => {
          newActive.set(idx, {
            dir: Math.random() > 0.5 ? 1 : -1,
            freqBin: Math.floor(Math.random() * 100) // Bass to mid range for more pronounced movement
          });
        });
        activeCopies = newActive;
      }

      ctx.fillStyle = '#050508';
      ctx.fillRect(0, 0, w, h);

      const cx = w / 2;
      const cy = h / 2;
      // Fork: far enough for the whole body, which grows with the window; at 500 it reached behind the camera.
      const camera = Math.max(500, Math.min(w, h) * 0.7);
      const baseRadius = Math.min(w, h) * 0.3 * currentSettings.scale;
      const radius = baseRadius * (1 + (bass / 255) * 0.3 * currentSettings.sensitivity);

      const rotate = rotation(time * 0.5, time * 0.7);

      // Spawn particles from active subpaths
      if (treble * currentSettings.sensitivity > 80 && Math.random() > 0.3) {
        const activeIndices = Array.from(activeCopies.keys());
        if (activeIndices.length > 0) {
          for (let i = 0; i < 8; i++) {
            const randomPathIdx = activeIndices[Math.floor(Math.random() * activeIndices.length)];
            const randomPathItem = svgPaths[randomPathIdx];
            if (!randomPathItem) continue;

            const randomPath = randomPathItem.path;
            const activeData = activeCopies.get(randomPathIdx);

            if (randomPath && randomPath.length > 0 && activeData) {
              const v = randomPath[Math.floor(Math.random() * randomPath.length)];
              const speed = 2 + Math.random() * 8 * currentSettings.speed * (treble/255);

              const freqVal = dataArray[activeData.freqBin] / 255;
              const individualZOffset = freqVal * 200 * currentSettings.sensitivity * activeData.dir;

              // Random directions for 3D effect
              const vx = (Math.random() - 0.5) * speed * 2;
              const vy = (Math.random() - 0.5) * speed * 2;
              const vz = (Math.random() - 0.5) * speed * 2;

              const particleColor = Math.random() > 0.5 ? `hsla(${180 + currentSettings.hueShift}, 100%, 60%, 1)` : `hsla(${300 + currentSettings.hueShift}, 100%, 60%, 1)`;

              particles.push({
                x: v[0] * radius,
                y: v[1] * radius,
                z: v[2] * radius + individualZOffset,
                vx: vx,
                vy: vy,
                vz: vz,
                life: 1,
                maxLife: 0.5 + Math.random() * 1,
                color: particleColor
              });
            }
          }
        }
      }

      // Draw particles
      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];
        p.x += p.vx;
        p.y += p.vy;
        p.z += p.vz;
        p.life -= 0.02 * currentSettings.speed;

        if (p.life <= 0) {
          particles.splice(i, 1);
          continue;
        }

        const [rx, ry, rz] = rotate(p.x, p.y, p.z);
        const scale = camera / (camera + rz);
        const px = cx + rx * scale;
        const py = cy + ry * scale;

        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(px - p.vx * scale * 2, py - p.vy * scale * 2);
        ctx.strokeStyle = p.color.replace('1)', `${p.life / p.maxLife})`);
        ctx.lineWidth = 2 * scale * currentSettings.scale;
        ctx.stroke();
      }

      // Prepare SVG paths for drawing (original and 3D copy)
      const drawItems: { type: 'original' | 'copy', pathIdx: number, path: number[][], z: number, isClosed: boolean, zOffset?: number }[] = [];

      svgPaths.forEach((item, pathIdx) => {
        const path = item.path;
        if (path.length === 0) return;

        // Check if path is closed (first and last point are very close)
        const first = path[0];
        const last = path[path.length - 1];
        const isClosed = path.length > 2 && Math.hypot(first[0] - last[0], first[1] - last[1]) < 0.05;

        // Calculate average Z for original path
        const middle = middleOf(path);
        const [, , zOrig] = rotate(middle[0] * radius, middle[1] * radius, middle[2] * radius);
        drawItems.push({ type: 'original', pathIdx, path, z: zOrig, isClosed });

        // If closed and selected for 3D copy, add a copy pushed out in depth
        const activeData = activeCopies.get(pathIdx);
        if (isClosed && activeData) {
          const freqVal = dataArray[activeData.freqBin] / 255;
          const individualZOffset = freqVal * 200 * currentSettings.sensitivity * activeData.dir;

          const [, , zCopy] = rotate(middle[0] * radius, middle[1] * radius, middle[2] * radius + individualZOffset);
          drawItems.push({ type: 'copy', pathIdx, path, z: zCopy, isClosed, zOffset: individualZOffset });
        }
      });

      // Sort items back-to-front
      drawItems.sort((a, b) => b.z - a.z);

      // Draw items
      drawItems.forEach(item => {
        ctx.beginPath();

        for (let i = 0; i < item.path.length; i++) {
          const v = item.path[i];
          const px = v[0];
          const py = v[1];
          const pz = v[2];

          const [rx, ry, rz] = rotate(px * radius, py * radius, pz * radius + (item.zOffset || 0));
          const scale = camera / (camera + rz);
          const screenX = cx + rx * scale;
          const screenY = cy + ry * scale;

          if (i === 0) {
            ctx.moveTo(screenX, screenY);
          } else {
            ctx.lineTo(screenX, screenY);
          }
        }

        if (item.isClosed) {
          ctx.closePath();
        }

        const hue = item.pathIdx % 2 === 0 ? 180 : 300;
        const finalHue = (hue + currentSettings.hueShift) % 360;

        if (item.type === 'copy') {
          ctx.fillStyle = `hsla(${finalHue}, 100%, 60%, 0.15)`;
          ctx.fill();
          ctx.strokeStyle = `hsla(${finalHue}, 100%, 60%, 0.4)`;
          ctx.lineWidth = 1 * currentSettings.scale;
          ctx.shadowBlur = 0;
          ctx.stroke();
        } else {
          const pulse = bass / 255;
          ctx.strokeStyle = `hsla(${finalHue}, 100%, 60%, 0.8)`;
          ctx.lineWidth = (2 + pulse * 4) * currentSettings.scale;
          ctx.shadowBlur = (10 + pulse * 60 * currentSettings.sensitivity) * currentSettings.scale;
          ctx.shadowColor = `hsla(${finalHue}, 100%, ${50 + pulse * 30}%, ${0.6 + pulse * 0.4})`;
          ctx.stroke();
          ctx.shadowBlur = 0;
        }
      });

      ctx.shadowBlur = 0;
    },
    dispose() {
      particles.length = 0;
      logoPaths = null;
      canvas.remove();
    },
    api: {
      loadPaths: (paths: TracedPath[]) => {
        if (!paths.length) return false;
        activeCopies.clear();
        logoPaths = paths;
        return true;
      },
    },
  };
};

export default YourLogo;
