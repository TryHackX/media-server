// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
/**
 * three.js helpers: renderer creation (pixel ratio capped at 2 by the host) and thorough
 * disposal of scenes, materials, textures and render targets.
 */
import * as THREE from 'three';
import type { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js';

export function createRenderer(container: HTMLElement, width: number, height: number, dpr: number,
  params: THREE.WebGLRendererParameters = {}): THREE.WebGLRenderer {
  const renderer = new THREE.WebGLRenderer({ antialias: true, ...params });
  renderer.setPixelRatio(dpr);
  renderer.setSize(width, height);
  renderer.domElement.style.display = 'block';
  container.appendChild(renderer.domElement);
  return renderer;
}

/**
 * Fork: has the graphics driver compile what the scene and the composer's passes draw with, while the
 * page goes on. Asked for with the first frame, it held the page for up to half a second.
 */
export async function compiled(renderer: THREE.WebGLRenderer, scene: THREE.Object3D, camera: THREE.Camera, composer?: EffectComposer): Promise<void> {
  const gl = renderer.getContext();
  const materials = new Set<THREE.Material>();
  const compile = (what: THREE.Object3D, target: THREE.WebGLRenderTarget | null): void => {
    renderer.setRenderTarget(target);
    for (const material of renderer.compile(what, camera)) materials.add(material);
  };
  compile(scene, composer?.renderTarget1 ?? null);
  // A pass draws a shape without normals; with them three would compile programs nobody uses.
  const square = new THREE.PlaneGeometry(2, 2).deleteAttribute('normal');
  const squares = new THREE.Group();
  for (const pass of composer?.passes ?? []) {
    for (const material of Object.values(pass).flat()) if (material instanceof THREE.Material) squares.add(new THREE.Mesh(square, material));
  }
  if (composer) compile(squares, composer.renderTarget1);
  renderer.setRenderTarget(null);
  const programs = [...materials].flatMap(material => [...(renderer.properties.get(material).programs?.values() ?? [])]);
  while (!gl.isContextLost() && !programs.every(program => program.isReady())) await new Promise(resolve => setTimeout(resolve, 5));
}

export function disposeObject(root: THREE.Object3D): void {
  root.traverse(obj => {
    const mesh = obj as THREE.Mesh;
    mesh.geometry?.dispose();
    const mat = mesh.material as THREE.Material | THREE.Material[] | undefined;
    const mats = Array.isArray(mat) ? mat : mat ? [mat] : [];
    for (const m of mats) {
      for (const v of Object.values(m)) if (v instanceof THREE.Texture) v.dispose();
      const u = (m as THREE.ShaderMaterial).uniforms;
      if (u) for (const val of Object.values(u)) if (val?.value instanceof THREE.Texture) val.value.dispose();
      m.dispose();
    }
  });
}

export function disposeRenderer(renderer: THREE.WebGLRenderer): void {
  renderer.dispose();
  renderer.forceContextLoss();
  renderer.domElement.remove();
}
