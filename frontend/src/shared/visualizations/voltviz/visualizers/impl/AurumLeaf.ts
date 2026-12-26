// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
import * as THREE from 'three';
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js';
import { beatStrength } from '../lib/audio';
import { compiled, createRenderer, disposeRenderer } from '../lib/three';
import type { VisualizerFactory } from '../runtime/types';

const TENTACLE_COUNT = 8;
const CORE_LINES_PER_TENTACLE = 5;
const GLOW_LINES_PER_TENTACLE = 45;
const POINTS_PER_LINE = 150;
const PARTICLE_COUNT = 3100;

const BASE_CAPSULE_RADIUS = 5.418;
const BASE_CAPSULE_LENGTH = 10.0;
const BASE_CAPSULE_OPACITY = 0.0415;
const BASE_GROUP_SPACING = 4.0;
const BASE_SPREAD = 0.6223;
const BASE_TAPER = 4.248;
const BASE_CURL = 0.2625;
const BASE_WAVE_SPEED = 1.4;
const BASE_WRITHE_AMP = 1.4;
const BASE_PARTICLE_SPEED = 0.735;
const BASE_PARTICLE_ORBIT = 0.33;
const BASE_PARTICLE_SIZE = 0.04802;
const BASE_BLOOM_STRENGTH = 0.264;
const BASE_BLOOM_RADIUS = 0.516;
const BASE_BLOOM_THRESHOLD = 0.2;

const START_Y = -(BASE_CAPSULE_LENGTH + BASE_CAPSULE_RADIUS * 2) / 2 + 0.5;

const KICK_BLOOM_PEAK = 1.4;
const KICK_PARTICLE_PEAK = 2.5;
const KICK_BLOOM_TAU = 0.18;
const KICK_PARTICLE_TAU = 0.30;

/**
 * Fork: where a point of a tentacle is, worked out by the vertex shader. Upstream did it in JavaScript
 * for 60,000 points in every frame and sent them to the graphics card as 400 buffers.
 */
const TENTACLES = `
  uniform float uPhase, uWave, uWrithe;
  uniform vec4 uBase[${TENTACLE_COUNT}]; // x, z, phaseX, phaseY
  uniform float uPhaseZ[${TENTACLE_COUNT}];

  vec3 tentacleAt(int index, float t, float microPhase) {
    vec4 base = uBase[index];
    float y = ${(-START_Y).toFixed(4)} * (2.0 * t - 1.0);
    float phase = uPhase + microPhase * min(t * 5.0, 1.0) * uWave;
    float curl = y * ${BASE_CURL};
    vec2 sway = uWrithe * vec2(
      sin(curl + phase + base.z) + 0.5 * sin(curl * 0.5 - phase * 0.7 + base.w),
      cos(curl * 0.8 + phase * 1.1 + uPhaseZ[index]) + 0.5 * cos(curl * 0.4 - phase * 0.5 + base.z)
    );
    vec2 at = (base.xy + sway) * sin(t * PI);
    return vec3(at.x, y, at.y);
  }

  float groupTaper(float t) {
    vec2 ends = min(pow(vec2(t, 1.0 - t) * ${BASE_TAPER}, vec2(2.0)), 1.0);
    return ends.x * ends.y;
  }
`;

const AurumLeaf: VisualizerFactory = async ({ container, width: w, height: h, dpr }) => {
  let bassSmoothed = 0;
  let bloomImpulse = 0;
  let particleImpulse = 0;

  // ---- Renderer ----
  let DPR = Math.min(dpr, 1.0) * 0.8;
  const renderer = createRenderer(container, w, h, DPR, { antialias: false });
  renderer.setClearColor(0x000000, 1);
  renderer.outputColorSpace = THREE.SRGBColorSpace;

  // ---- Scene ----
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(60, w / h, 0.1, 100);
  camera.position.set(0, 0, 25);

  const ambientLight = new THREE.AmbientLight(0xffffff, 0.8);
  scene.add(ambientLight);

  const masterGroup = new THREE.Group();
  scene.add(masterGroup);

  // ---- Post-processing ----
  const renderTarget = new THREE.WebGLRenderTarget(w, h, {
    type: THREE.HalfFloatType,
    samples: 4,
  });
  const composer = new EffectComposer(renderer, renderTarget);
  composer.addPass(new RenderPass(scene, camera));
  const bloomPass = new UnrealBloomPass(
    new THREE.Vector2(w, h),
    BASE_BLOOM_STRENGTH,
    BASE_BLOOM_RADIUS,
    BASE_BLOOM_THRESHOLD,
  );
  composer.addPass(bloomPass);
  composer.addPass(new OutputPass());

  // ---- Colors (base HSL cached for hue shifting) ----
  const baseCoreColor = new THREE.Color('#ffd500');
  const baseGlowColor = new THREE.Color('#ffbf52');
  const coreHSL = { h: 0, s: 0, l: 0 };
  const glowHSL = { h: 0, s: 0, l: 0 };
  baseCoreColor.getHSL(coreHSL);
  baseGlowColor.getHSL(glowHSL);
  const tmpCore = new THREE.Color();
  const tmpGlow = new THREE.Color();

  // ---- Materials ----
  const uniforms = {
    uPhase: { value: 0 },
    uWave: { value: BASE_WAVE_SPEED },
    uWrithe: { value: BASE_WRITHE_AMP },
    uBase: { value: [] as THREE.Vector4[] },
    uPhaseZ: { value: [] as number[] },
    /** How far a particle of speed 1 has come, and how far one has turned. */
    uWay: { value: 0 },
    uTurn: { value: 0 },
  };
  /** Fork: `material` with its points put where `position` (GLSL) says. */
  const placed = <M extends THREE.Material>(material: M, declarations: string, position: string): M => {
    material.onBeforeCompile = shader => {
      Object.assign(shader.uniforms, uniforms);
      shader.vertexShader = shader.vertexShader
        .replace('#include <common>', `#include <common>\n${TENTACLES}\n${declarations}`)
        .replace('#include <begin_vertex>', position);
    };
    return material;
  };
  /** A strand's point: `position` is (t, offset x, offset z), `strand` (tentacle, phase of its own). */
  const strand = <M extends THREE.Material>(material: M): M => placed(material, 'attribute vec2 strand;', `
    vec3 transformed = tentacleAt(int(strand.x), position.x, strand.y);
    transformed.xz += position.yz * groupTaper(position.x);
  `);

  const coreLineMaterial = strand(new THREE.LineBasicMaterial({
    color: baseCoreColor.clone(),
    transparent: true,
    opacity: 0.4,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  }));

  const glowLineMaterial = strand(new THREE.LineBasicMaterial({
    color: baseGlowColor.clone(),
    transparent: true,
    opacity: 0.05,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  }));

  // A particle: `position` is (where it starts, its orbit's radius, its angle), `speeds` (down, round).
  // It flows down a tentacle, and at the end goes to the top of another.
  const particleMaterial = placed(new THREE.PointsMaterial({
    color: baseCoreColor.clone(),
    size: BASE_PARTICLE_SIZE,
    transparent: true,
    opacity: 0.9,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  }), 'uniform float uWay, uTurn;\nattribute vec2 speeds;', `
    float way = position.x - speeds.x * uWay;
    float t = fract(way);
    float dice = fract(sin(dot(vec2(float(gl_VertexID), floor(way)), vec2(12.9898, 78.233))) * 43758.5453);
    float angle = position.z + speeds.y * uTurn;
    vec3 transformed = tentacleAt(int(dice * ${TENTACLE_COUNT}.0), t, 0.0);
    transformed.xz += vec2(sin(angle), cos(angle)) * position.y * ${BASE_PARTICLE_ORBIT} * sin(t * PI) * groupTaper(t);
  `);

  // ---- Capsule ----
  const capsuleGeometry = new THREE.CapsuleGeometry(
    BASE_CAPSULE_RADIUS,
    BASE_CAPSULE_LENGTH,
    16,
    32,
  );
  const capsuleMaterial = new THREE.MeshPhysicalMaterial({
    color: baseGlowColor.clone(),
    transparent: true,
    opacity: BASE_CAPSULE_OPACITY,
    roughness: 0.15,
    metalness: 1.0,
    clearcoat: 1.0,
    clearcoatRoughness: 0.15,
    specularIntensity: 0.0,
    envMapIntensity: 0.0,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.DoubleSide,
  });
  const capsuleMesh = new THREE.Mesh(capsuleGeometry, capsuleMaterial);
  masterGroup.add(capsuleMesh);

  // ---- Tentacles ----
  const addTentacles = (linesPerTentacle: number, spread: number, material: THREE.LineBasicMaterial) => {
    const positions: number[] = [];
    const strands: number[] = [];
    const index: number[] = [];
    for (let line = 0; line < TENTACLE_COUNT * linesPerTentacle; line++) {
      const tentacle = Math.floor(line / linesPerTentacle);
      const localOffsetX = (Math.random() - 0.5) * spread;
      const localOffsetZ = (Math.random() - 0.5) * spread;
      const microPhase = Math.random() * 0.5;
      for (let i = 0; i < POINTS_PER_LINE; i++) {
        if (i > 0) index.push(strands.length / 2 - 1, strands.length / 2);
        positions.push(i / (POINTS_PER_LINE - 1), localOffsetX, localOffsetZ);
        strands.push(tentacle, microPhase);
      }
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
    geometry.setAttribute('strand', new THREE.Float32BufferAttribute(strands, 2));
    geometry.setIndex(index);
    const lines = new THREE.LineSegments(geometry, material);
    lines.frustumCulled = false;
    masterGroup.add(lines);
    return geometry;
  };

  for (let r = 0; r < TENTACLE_COUNT; r++) {
    uniforms.uBase.value.push(new THREE.Vector4(
      (Math.random() - 0.5) * BASE_GROUP_SPACING,
      (Math.random() - 0.5) * BASE_GROUP_SPACING,
      Math.random() * Math.PI * 2,
      Math.random() * Math.PI * 2,
    ));
    uniforms.uPhaseZ.value.push(Math.random() * Math.PI * 2);
  }
  const lineGeometries = [
    addTentacles(CORE_LINES_PER_TENTACLE, 0.2, coreLineMaterial),
    addTentacles(GLOW_LINES_PER_TENTACLE, BASE_SPREAD, glowLineMaterial),
  ];

  // ---- Particles ----
  const particleGeometry = new THREE.BufferGeometry();
  const particlePositions = new Float32Array(PARTICLE_COUNT * 3);
  const particleSpeeds = new Float32Array(PARTICLE_COUNT * 2);
  for (let i = 0; i < PARTICLE_COUNT; i++) {
    particlePositions.set([Math.random(), Math.random(), Math.random() * Math.PI * 2], i * 3);
    particleSpeeds.set([(Math.random() * 0.8 + 0.2) * 0.002, (Math.random() - 0.5) * 2.0], i * 2);
  }
  particleGeometry.setAttribute('position', new THREE.BufferAttribute(particlePositions, 3));
  particleGeometry.setAttribute('speeds', new THREE.BufferAttribute(particleSpeeds, 2));
  const particles = new THREE.Points(particleGeometry, particleMaterial);
  particles.frustumCulled = false;
  masterGroup.add(particles);

  // ---- Animation loop ----
  let elapsed = 0;

  await compiled(renderer, scene, camera, composer);

  return {
    resize(width, height, d) {
      if (width === 0 || height === 0) return;
      DPR = Math.min(d, 1.0) * 0.8;
      renderer.setPixelRatio(DPR);
      composer.setPixelRatio(DPR);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height);
      composer.setSize(width, height);
      bloomPass.setSize(width, height);
    },
    frame({ audio, settings: s, dt }) {
      elapsed += dt;

      // --- Audio: bass band (60-250Hz) ---
      const freqData = audio.spectrum({ fftSize: 2048, smoothing: 0.7 });
      const freqBins = freqData.length;
      const sampleRate = audio.sampleRate;
      const binHz = sampleRate / 2048;
      const bassLo = Math.max(1, Math.floor(60 / binHz));
      const bassHi = Math.min(Math.ceil(250 / binHz), freqBins);
      let bassSum = 0;
      for (let i = bassLo; i < bassHi; i++) bassSum += freqData[i];
      const bassRaw = bassHi > bassLo ? bassSum / ((bassHi - bassLo) * 255) : 0;
      bassSmoothed += (bassRaw - bassSmoothed) * 0.15;

      // --- Kick: heard beats (accents as fallback) ---
      const kick = beatStrength(audio);
      if (kick > 0) {
        bloomImpulse = Math.max(bloomImpulse, kick * (KICK_BLOOM_PEAK - BASE_BLOOM_STRENGTH));
        particleImpulse = Math.max(particleImpulse, kick * (KICK_PARTICLE_PEAK - BASE_PARTICLE_SPEED));
      }
      bloomImpulse *= Math.exp(-dt / KICK_BLOOM_TAU);
      particleImpulse *= Math.exp(-dt / KICK_PARTICLE_TAU);

      // --- Effective parameters ---
      const effectiveWriteAmp = BASE_WRITHE_AMP + bassSmoothed * s.sensitivity * 3.5;
      const effectiveWaveSpeed = BASE_WAVE_SPEED * s.speed;
      const effectiveParticleSpeed =
        (BASE_PARTICLE_SPEED + particleImpulse * s.sensitivity) * s.speed;
      bloomPass.strength = BASE_BLOOM_STRENGTH + bloomImpulse * s.sensitivity;

      // --- Hue shift (reset-and-rotate to avoid offsetHSL compounding) ---
      const hueDelta = s.hueShift / 360;
      tmpCore.setHSL(((coreHSL.h + hueDelta) % 1 + 1) % 1, coreHSL.s, coreHSL.l);
      tmpGlow.setHSL(((glowHSL.h + hueDelta) % 1 + 1) % 1, glowHSL.s, glowHSL.l);
      coreLineMaterial.color.copy(tmpCore);
      particleMaterial.color.copy(tmpCore);
      glowLineMaterial.color.copy(tmpGlow);
      capsuleMaterial.color.copy(tmpGlow);

      // --- Scale & auto-rotate ---
      masterGroup.scale.setScalar(s.scale);
      masterGroup.rotation.y += dt * 0.14;

      // --- Move the tentacles and the particles ---
      // Whole turns of every sine in the shader, so that hours do not wear its precision off.
      uniforms.uPhase.value = (elapsed * effectiveWaveSpeed) % (Math.PI * 20);
      uniforms.uWave.value = effectiveWaveSpeed;
      uniforms.uWrithe.value = effectiveWriteAmp;
      uniforms.uWay.value += effectiveParticleSpeed;
      uniforms.uTurn.value += 0.02;

      composer.render();
    },
    dispose() {
      capsuleGeometry.dispose();
      capsuleMaterial.dispose();
      for (const geometry of lineGeometries) geometry.dispose();
      coreLineMaterial.dispose();
      glowLineMaterial.dispose();
      particleGeometry.dispose();
      particleMaterial.dispose();
      for (const pass of composer.passes) pass.dispose();
      composer.dispose();
      renderTarget.dispose();
      disposeRenderer(renderer);
    },
  };
};

export default AurumLeaf;
