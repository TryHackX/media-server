// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
import { t } from '../../../../i18n';
import type { VisualizerFactory } from '../runtime/types';
import { Lights, strokeLit } from '../../../lights';

interface Node {
  id: number;
  lon: number;
  lat: number;
  x: number;
  y: number;
  isMajor: boolean;
  energy: number;
}

interface Edge {
  from: number;
  to: number;
  isHighVoltage: boolean;
}

interface Particle {
  edgeIndex: number;
  progress: number;
  direction: 1 | -1;
  speed: number;
  color: string;
  type: 'consumption' | 'return' | 'distribution';
}

interface Spark {
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  color: string;
  size: number;
}

const DutchGrid: VisualizerFactory = async ({ container }) => {
  const wrapper = document.createElement('div');
  wrapper.className = 'w-full h-full relative';
  container.appendChild(wrapper);

  const loading = document.createElement('div');
  loading.className = 'absolute inset-0 flex items-center justify-center bg-[#021210] z-10';
  const loadingText = document.createElement('div');
  loadingText.className = 'text-emerald-400 font-mono animate-pulse';
  loadingText.textContent = 'Initializing Dutch Grid Topology...';
  loading.appendChild(loadingText);
  wrapper.appendChild(loading);

  const canvas = document.createElement('canvas');
  canvas.className = 'w-full h-full block';
  wrapper.appendChild(canvas);
  const ctx = canvas.getContext('2d')!;

  // Load d3-geo and the local GeoJSON map data
  // Fork: the points in the country are a list; finding them among 342 outlines took half a second.
  const [{ geoMercator, geoPath }, { default: mapData }, { default: points }] = await Promise.all([
    import('d3-geo'),
    import('../../data/Netherlands_gemeentes.json'),
    import('../../data/dutch-grid-points.json'),
  ]);

  // Generate Network
  const nodes: Node[] = [];
  const edges: Edge[] = [];

  const majorCities = [
    { lon: 4.9041, lat: 52.3676 }, // Amsterdam
    { lon: 4.4777, lat: 51.9244 }, // Rotterdam
    { lon: 4.3007, lat: 52.0705 }, // The Hague
    { lon: 5.1214, lat: 52.0907 }, // Utrecht
    { lon: 5.4697, lat: 51.4416 }, // Eindhoven
    { lon: 6.5665, lat: 53.2194 }, // Groningen
    { lon: 6.0830, lat: 52.5168 }, // Zwolle
    { lon: 6.8937, lat: 52.2215 }, // Enschede
    { lon: 5.8528, lat: 51.8425 }, // Nijmegen
    { lon: 5.6909, lat: 50.8514 }, // Maastricht
    { lon: 3.6110, lat: 51.4988 }, // Middelburg
    { lon: 5.7999, lat: 53.2012 }, // Leeuwarden
    { lon: 4.7593, lat: 52.9563 }, // Den Helder
    { lon: 6.8914, lat: 52.7858 }, // Emmen
    { lon: 4.7753, lat: 51.5853 }, // Breda
    { lon: 6.1681, lat: 51.3704 }, // Venlo
  ];

  majorCities.forEach((city, i) => {
    nodes.push({ id: i, lon: city.lon, lat: city.lat, x: 0, y: 0, isMajor: true, energy: 0 });
  });

  for (const [lon, lat] of points) nodes.push({ id: nodes.length, lon, lat, x: 0, y: 0, isMajor: false, energy: 0 });

  // Connect major nodes (High Voltage)
  for (let i = 0; i < majorCities.length; i++) {
    const distances = majorCities.map((c, j) => ({ j, d: Math.hypot(c.lon - majorCities[i].lon, c.lat - majorCities[i].lat) }));
    distances.sort((a, b) => a.d - b.d);
    for (let k = 1; k <= 3; k++) {
      if (distances[k]) {
        const target = distances[k].j;
        if (!edges.some(e => (e.from === i && e.to === target) || (e.from === target && e.to === i))) {
          edges.push({ from: i, to: target, isHighVoltage: true });
        }
      }
    }
  }

  // Connect minor nodes (Low Voltage)
  for (let i = majorCities.length; i < nodes.length; i++) {
    const n = nodes[i];

    let minDist = Infinity;
    let nearestMajor = -1;
    for (let j = 0; j < majorCities.length; j++) {
      const d = Math.hypot(n.lon - nodes[j].lon, n.lat - nodes[j].lat);
      if (d < minDist) {
        minDist = d;
        nearestMajor = j;
      }
    }
    if (nearestMajor !== -1) {
      edges.push({ from: i, to: nearestMajor, isHighVoltage: false });
    }

    const minorDistances = [];
    for (let j = majorCities.length; j < nodes.length; j++) {
      if (i !== j) {
        minorDistances.push({ j, d: Math.hypot(n.lon - nodes[j].lon, n.lat - nodes[j].lat) });
      }
    }
    minorDistances.sort((a, b) => a.d - b.d);
    if (minorDistances[0] && minorDistances[0].d < 0.3) {
      const target = minorDistances[0].j;
      if (!edges.some(e => (e.from === i && e.to === target) || (e.from === target && e.to === i))) {
        edges.push({ from: i, to: target, isHighVoltage: false });
      }
    }
  }

  const particles: Particle[] = [];
  const sparks: Spark[] = [];
  const lights = new Lights();
  const consumptionEdges = edges.map((_, i) => i).filter(i => nodes[edges[i].from].isMajor !== nodes[edges[i].to].isMajor);
  const distributionEdges = edges.map((_, i) => i).filter(i => !nodes[edges[i].from].isMajor && !nodes[edges[i].to].isMajor);

  // Fork: the map and the lines of the grid stand still, so they are drawn once for each size.
  let w = 1;
  let h = 1;
  let ratio = 1;
  let drawnFor = '';
  const still = document.createElement('canvas');
  const drawStill = (scale: number, hueShift: number) => {
    const ctx = still.getContext('2d')!;
    still.width = canvas.width;
    still.height = canvas.height;
    ctx.scale(ratio, ratio);

    const padding = Math.min(60, w / 8, h / 8);
    const proj = geoMercator().fitExtent([[padding, padding], [w - padding, h - padding]], mapData);
    for (const node of nodes) {
      const [x, y] = proj([node.lon, node.lat]) || [0, 0];
      // Apply scale from the center of the screen
      node.x = w/2 + (x - w/2) * scale;
      node.y = h/2 + (y - h/2) * scale;
    }

    // Clear background (Dark teal/mint)
    ctx.fillStyle = '#021210';
    ctx.fillRect(0, 0, w, h);

    // Draw map contours
    ctx.save();
    ctx.translate(w/2, h/2);
    ctx.scale(scale, scale);
    ctx.translate(-w/2, -h/2);
    ctx.beginPath();
    geoPath().projection(proj).context(ctx)(mapData);
    ctx.strokeStyle = 'rgba(74, 222, 128, 0.15)'; // Subtle green/teal
    ctx.lineWidth = 1.5 / scale;
    ctx.stroke();
    ctx.fillStyle = 'rgba(74, 222, 128, 0.03)';
    ctx.fill();
    ctx.restore();

    // Draw edges
    ctx.lineCap = 'round';
    for (const edge of edges) {
      ctx.beginPath();
      ctx.moveTo(nodes[edge.from].x, nodes[edge.from].y);
      ctx.lineTo(nodes[edge.to].x, nodes[edge.to].y);

      const baseHue = edge.isHighVoltage ? 170 : 30; // Teal or Orange
      const hue = (baseHue + hueShift) % 360;

      ctx.strokeStyle = `hsla(${hue}, 80%, 40%, 0.4)`;
      ctx.lineWidth = (edge.isHighVoltage ? 2 : 1) * scale;
      ctx.stroke();
    }
  };

  loading.remove();

  return {
    resize(width, height, dpr) {
      w = Math.max(1, width);
      h = Math.max(1, height);
      ratio = dpr;
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
      drawnFor = '';
    },
    frame({ audio, settings }) {
      const currentSettings = settings;
      const sensitivity = currentSettings.sensitivity * 0.8;

      const dataArray = audio.spectrum({ fftSize: 512, smoothing: 0.8 });
      const bufferLength = dataArray.length;

      // Audio analysis (fftSize = 512, bufferLength = 256)
      // Assuming ~44100Hz sample rate, each bin is ~86Hz
      // Bass: 0-250Hz (bins 0-3)
      const bass = dataArray.slice(0, 4).reduce((a, b) => a + b, 0) / 4;
      // Mid: 250-4000Hz (bins 4-46)
      const mid = dataArray.slice(4, 47).reduce((a, b) => a + b, 0) / 43;
      // Treble: 4000-16000Hz (bins 47-185)
      const treble = dataArray.slice(47, 186).reduce((a, b) => a + b, 0) / 139;

      const look = `${currentSettings.scale} ${currentSettings.hueShift}`;
      if (drawnFor !== look) {
        drawStill(currentSettings.scale, currentSettings.hueShift);
        drawnFor = look;
      }
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.drawImage(still, 0, 0);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);

      // Spawn particles
      if (bass * sensitivity > 150 && Math.random() > 0.5) {
        // Return (Generation): Flow from minor to major
        const edgeIdx = Math.floor(Math.random() * edges.length);
        const edge = edges[edgeIdx];
        const isFromMinor = !nodes[edge.from].isMajor;
        particles.push({
          edgeIndex: edgeIdx,
          progress: isFromMinor ? 0 : 1,
          direction: isFromMinor ? 1 : -1,
          speed: 0.01 * currentSettings.speed * (1 + bass/255),
          color: '#4ade80', // Green for return
          type: 'return'
        });
      }

      if (treble * sensitivity > 100 && Math.random() > 0.3) {
        // Consumption: Flow from major to minor
        if (consumptionEdges.length > 0) {
          const i = consumptionEdges[Math.floor(Math.random() * consumptionEdges.length)];
          const isFromMajor = nodes[edges[i].from].isMajor;
          particles.push({
            edgeIndex: i,
            progress: isFromMajor ? 0 : 1,
            direction: isFromMajor ? 1 : -1,
            speed: 0.02 * currentSettings.speed * (1 + treble/255),
            color: '#fb923c', // Orange for consumption
            type: 'consumption'
          });
        }
      }

      if (mid * sensitivity > 120 && Math.random() > 0.4) {
        // Distribution: Flow between minor nodes
        if (distributionEdges.length > 0) {
          const i = distributionEdges[Math.floor(Math.random() * distributionEdges.length)];
          const direction = Math.random() > 0.5 ? 1 : -1;
          particles.push({
            edgeIndex: i,
            progress: direction === 1 ? 0 : 1,
            direction: direction,
            speed: 0.015 * currentSettings.speed * (1 + mid/255),
            color: '#60a5fa', // Blue for distribution
            type: 'distribution'
          });
        }
      }

      // Spawn sparks on heavy bass
      if (bass * sensitivity > 170) {
        const numSparks = Math.floor((bass * sensitivity - 170) / 5);
        for (let i = 0; i < numSparks; i++) {
          const sourceNode = nodes[Math.floor(Math.random() * nodes.length)];
          const angle = Math.random() * Math.PI * 2;
          const speed = 8 + Math.random() * 15 * currentSettings.speed;
          const hue = (Math.random() > 0.5 ? 40 : 150) + currentSettings.hueShift + (Math.random() * 30 - 15);

          sparks.push({
            x: sourceNode.x,
            y: sourceNode.y,
            vx: Math.cos(angle) * speed,
            vy: Math.sin(angle) * speed,
            life: 1.0,
            color: `hsla(${hue}, 100%, 60%, `,
            size: 2 + Math.random() * 3
          });
        }
      }

      // Draw and update particles
      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];
        p.progress += p.speed * p.direction;

        if (p.progress < 0 || p.progress > 1) {
          particles.splice(i, 1);
          continue;
        }

        const edge = edges[p.edgeIndex];
        const n1 = nodes[edge.from];
        const n2 = nodes[edge.to];

        const x = n1.x + (n2.x - n1.x) * p.progress;
        const y = n1.y + (n2.y - n1.y) * p.progress;

        const radius = (p.type === 'return' ? 3 : 2) * currentSettings.scale;
        lights.draw(ctx, p.color, x, y, 10 * currentSettings.scale, radius);
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, Math.PI * 2);
        ctx.fillStyle = p.color;
        ctx.fill();
      }

      // Draw and update sparks
      ctx.lineCap = 'round';
      for (let i = sparks.length - 1; i >= 0; i--) {
        const spark = sparks[i];

        spark.x += spark.vx * currentSettings.scale;
        spark.y += spark.vy * currentSettings.scale;
        spark.life -= 0.005; // Fade out slowly so they can fly off screen

        if (spark.life <= 0 || spark.x < 0 || spark.x > w || spark.y < 0 || spark.y > h) {
          sparks.splice(i, 1);
          continue;
        }

        ctx.beginPath();
        ctx.moveTo(spark.x, spark.y);
        ctx.lineTo(spark.x - spark.vx * 2 * currentSettings.scale, spark.y - spark.vy * 2 * currentSettings.scale);
        ctx.strokeStyle = `${spark.color}${spark.life})`;
        ctx.lineWidth = spark.size * currentSettings.scale;
        strokeLit(ctx, 12 * currentSettings.scale, spark.life);
      }

      // Draw nodes
      nodes.forEach(node => {
        const freqIndex = Math.floor((node.id / nodes.length) * (bufferLength * 0.5));
        const val = dataArray[freqIndex] / 255;

        node.energy = node.energy * 0.8 + val * 0.2;

        const radius = (node.isMajor ? 4 + node.energy * 6 * sensitivity : 2 + node.energy * 3 * sensitivity) * currentSettings.scale;

        const baseHue = node.isMajor ? 170 : 30;
        const hue = (baseHue + currentSettings.hueShift) % 360;

        const color = `hsla(${hue}, 80%, 60%, 1)`;
        if (node.energy > 0.5) lights.draw(ctx, color, node.x, node.y, 15 * node.energy * currentSettings.scale, radius);
        ctx.beginPath();
        ctx.arc(node.x, node.y, radius, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
      });

      // Draw HUD
      // Real-world NL grid averages (2025): Consumption ~116 TWh/y ≈ 13,200 MW avg, Production ~128 TWh/y ≈ 14,600 MW avg
      const consumptionMW = Math.round(10600 + (treble / 255) * 5300 * sensitivity);
      const returnMW = Math.round(11700 + (bass / 255) * 5800 * sensitivity);
      const distributionMW = consumptionMW + returnMW;

      ctx.fillStyle = 'rgba(0, 0, 0, 0.5)';
      ctx.fillRect(20, 20, 240, 110);
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
      ctx.lineWidth = 1;
      ctx.strokeRect(20, 20, 240, 110);

      ctx.font = '14px "JetBrains Mono", monospace';

      ctx.fillStyle = '#fb923c';
      ctx.fillText(`${`${t('ZUŻYCIE')}:`.padEnd(14)}${consumptionMW.toString().padStart(5, ' ')} MW`, 35, 45);

      ctx.fillStyle = '#4ade80';
      ctx.fillText(`${`${t('ZWROT')}:`.padEnd(14)}${returnMW.toString().padStart(5, ' ')} MW`, 35, 75);

      ctx.fillStyle = '#60a5fa';
      ctx.fillText(`${`${t('PRZESYŁ')}:`.padEnd(14)}${distributionMW.toString().padStart(5, ' ')} MW`, 35, 105);
    },
    dispose() {
      particles.length = 0;
      sparks.length = 0;
      wrapper.remove();
    },
  };
};

export default DutchGrid;
