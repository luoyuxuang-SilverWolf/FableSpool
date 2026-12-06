import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js';
import { ThreeMFLoader } from 'three/examples/jsm/loaders/3MFLoader.js';
import { strFromU8, unzipSync } from 'fflate';
import type { DefectPoint, RepairUnit } from '@/types/api';
import type { ShadingMode } from '@/stores/preferences';

export type CameraPreset = 'iso' | 'front' | 'back' | 'left' | 'right' | 'top';

export interface ModelMetrics {
  sizeX: number;
  sizeY: number;
  sizeZ: number;
  triangles: number;
  hasTextures: boolean;
  unitLabel: 'mm' | 'unit';
}

export interface OrbitSnapshot {
  position: [number, number, number];
  target: [number, number, number];
}

export interface ProjectedPin {
  index: number;
  x: number;
  y: number;
  visible: boolean;
  defect: DefectPoint;
}

interface StoredMaterialEntry {
  mesh: THREE.Mesh;
  original: THREE.Material | THREE.Material[];
}

const MM_PER_UNIT: Record<RepairUnit, number> = { mm: 1, cm: 10, m: 1000, inch: 25.4 };
const THREE_MF_UNITS: Record<string, number> = {
  micron: 0.001, millimeter: 1, centimeter: 10, inch: 25.4, foot: 304.8, meter: 1000,
};

function threeMfScale(buffer: ArrayBuffer): number {
  const bytes = new Uint8Array(buffer);
  const relationships = unzipSync(bytes, { filter: (file) => file.name === '_rels/.rels' })['_rels/.rels'];
  if (!relationships) throw new Error('3MF 缺少模型关系文件。');
  const links = new DOMParser().parseFromString(strFromU8(relationships), 'application/xml');
  const modelPath = Array.from(links.getElementsByTagNameNS('*', 'Relationship'))
    .find((link) => link.getAttribute('Type')?.endsWith('/3dmodel'))?.getAttribute('Target');
  if (!modelPath) throw new Error('3MF 缺少构建模型。');
  const entry = decodeURIComponent(modelPath.replace(/^\/+/, ''));
  const model = unzipSync(bytes, { filter: (file) => file.name === entry })[entry];
  if (!model) throw new Error('无法读取 3MF 构建模型。');
  const root = new DOMParser().parseFromString(strFromU8(model), 'application/xml').documentElement;
  const scale = THREE_MF_UNITS[root.getAttribute('unit') ?? 'millimeter'];
  if (root.localName !== 'model' || !scale) throw new Error('3MF 使用了未知的模型单位。');
  return scale;
}

export class ThreeViewportEngine {
  private container: HTMLElement;
  private renderer: THREE.WebGLRenderer;
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private controls: OrbitControls;
  private pmrem: THREE.PMREMGenerator;
  private envTarget: THREE.WebGLRenderTarget;

  private modelGroup = new THREE.Group();
  private plateGroup = new THREE.Group();
  private storedMaterials: StoredMaterialEntry[] = [];
  private clayMaterial: THREE.MeshStandardMaterial;
  private wireMaterial: THREE.MeshStandardMaterial;

  private rafId = 0;
  private resizeObserver: ResizeObserver;
  private disposed = false;
  private loadGeneration = 0;
  private currentScale = 1;
  private modelOffset = new THREE.Vector3();
  private modelRadius = 100;
  private modelCenter = new THREE.Vector3(0, 60, 0);
  private defects: DefectPoint[] = [];
  private isInternalCameraSync = false;

  private onOrbitChange?: (snapshot: OrbitSnapshot) => void;
  private onPinsUpdate?: (pins: ProjectedPin[]) => void;

  constructor(
    container: HTMLElement,
    callbacks: {
      onOrbitChange?: (snapshot: OrbitSnapshot) => void;
      onPinsUpdate?: (pins: ProjectedPin[]) => void;
      highPerformance?: boolean;
    } = {},
  ) {
    this.container = container;
    this.onOrbitChange = callbacks.onOrbitChange;
    this.onPinsUpdate = callbacks.onPinsUpdate;

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true,
      powerPreference: callbacks.highPerformance === false ? 'low-power' : 'high-performance' });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.domElement.style.display = 'block';
    this.renderer.domElement.style.width = '100%';
    this.renderer.domElement.style.height = '100%';
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();

    this.pmrem = new THREE.PMREMGenerator(this.renderer);
    this.envTarget = this.pmrem.fromScene(new RoomEnvironment(), 0.04);
    this.scene.environment = this.envTarget.texture;

    const width = Math.max(container.clientWidth, 1);
    const height = Math.max(container.clientHeight, 1);
    this.camera = new THREE.PerspectiveCamera(38, width / height, 0.2, 10000);
    this.camera.position.set(220, 180, 260);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.screenSpacePanning = true;
    this.controls.minDistance = 5;
    this.controls.maxDistance = 4000;
    this.controls.target.set(0, 60, 0);

    this.controls.addEventListener('change', () => {
      this.projectDefectPins();
      if (!this.isInternalCameraSync && this.onOrbitChange) {
        this.onOrbitChange(this.getOrbitSnapshot());
      }
    });

    // Studio 3-point lighting
    const hemi = new THREE.HemisphereLight(0xf4f7ff, 0x2a2f3a, 0.7);
    this.scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xffffff, 1.35);
    keyLight.position.set(260, 380, 240);
    this.scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0x9bd5ff, 0.65);
    rimLight.position.set(-240, 200, -260);
    this.scene.add(rimLight);

    this.clayMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color('#9ea6b2'),
      roughness: 0.78,
      metalness: 0.06,
    });

    this.wireMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color('#00B96B'),
      roughness: 0.6,
      metalness: 0.1,
      wireframe: true,
    });

    this.buildA1Plate();
    this.scene.add(this.plateGroup);
    this.scene.add(this.modelGroup);

    this.resize();
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(container);

    const animate = () => {
      if (this.disposed) return;
      this.rafId = requestAnimationFrame(animate);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    };
    animate();
  }

  private buildA1Plate(): void {
    // Bambu Lab A1 build volume: 256 x 256 x 256 mm
    const size = 256;
    const grid = new THREE.GridHelper(size, 16, 0x4b5563, 0x2c3340);
    (grid.material as THREE.Material).transparent = true;
    (grid.material as THREE.Material).opacity = 0.55;
    this.plateGroup.add(grid);

    const plateGeo = new THREE.PlaneGeometry(size, size);
    const plateMat = new THREE.MeshStandardMaterial({
      color: 0x1b2028,
      roughness: 0.92,
      metalness: 0.05,
      transparent: true,
      opacity: 0.45,
      side: THREE.DoubleSide,
    });
    const plate = new THREE.Mesh(plateGeo, plateMat);
    plate.rotation.x = -Math.PI / 2;
    plate.position.y = -0.15;
    this.plateGroup.add(plate);

    // Subtle 256x256x256 bounding cage
    const cageGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(size, size, size));
    const cageMat = new THREE.LineBasicMaterial({ color: 0x00b96b, transparent: true, opacity: 0.16 });
    const cage = new THREE.LineSegments(cageGeo, cageMat);
    cage.position.y = size / 2;
    this.plateGroup.add(cage);
  }

  setAccentColor(hex: string): void {
    try {
      this.wireMaterial.color.set(hex);
    } catch {
      // Ignore invalid color
    }
  }

  setShowPlate(visible: boolean): void {
    this.plateGroup.visible = visible;
  }

  setTheme(isLight: boolean): void {
    this.clayMaterial.color.set(isLight ? '#86909e' : '#a8b0bc');
  }

  setDefects(defects: DefectPoint[]): void {
    this.defects = defects;
    this.projectDefectPins();
  }

  resize(): void {
    if (this.disposed) return;
    const width = Math.max(this.container.clientWidth, 1);
    const height = Math.max(this.container.clientHeight, 1);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height, false);
    this.projectDefectPins();
  }

  clearModel(): void {
    this.loadGeneration++;
    this.releaseModel();
  }

  private releaseModel(): void {
    for (const { mesh, original } of this.storedMaterials) mesh.material = original;
    this.storedMaterials = [];
    while (this.modelGroup.children.length > 0) {
      const child = this.modelGroup.children[0];
      this.modelGroup.remove(child);
      this.disposeModel(child);
    }
  }

  private disposeModel(root: THREE.Object3D): void {
    const materials = new Set<THREE.Material>();
    const textures = new Set<THREE.Texture>();
    root.traverse((obj) => {
      const mesh = obj as THREE.Mesh;
      if (!mesh.isMesh) return;
      mesh.geometry.dispose();
      (Array.isArray(mesh.material) ? mesh.material : [mesh.material]).forEach((material) => materials.add(material));
    });
    for (const material of materials) {
      if (material === this.clayMaterial || material === this.wireMaterial) continue;
      for (const value of Object.values(material)) if (value instanceof THREE.Texture) textures.add(value);
      material.dispose();
    }
    for (const texture of textures) texture.dispose();
  }

  async loadModel(
    url: string,
    formatHint: string,
    shading: ShadingMode,
    onProgress?: (ratio: number) => void,
    preserveOrbit?: OrbitSnapshot | null,
    inputUnit: RepairUnit = 'mm',
  ): Promise<ModelMetrics> {
    const gen = ++this.loadGeneration;
    const ext = (formatHint || url.split('?')[0].split('.').pop() || 'glb').toLowerCase().replace(/^\./, '');

    let root: THREE.Object3D;
    let scale = MM_PER_UNIT[inputUnit];

    if (ext === 'stl') {
      const loader = new STLLoader();
      const geometry = await loader.loadAsync(url, (evt) => {
        if (evt.total > 0) onProgress?.(evt.loaded / evt.total);
      });
      geometry.computeVertexNormals();
      const mesh = new THREE.Mesh(geometry, this.clayMaterial.clone());
      // STL files from Blender/FreeCAD are Z-up; rotate -90 deg around X to Y-up for Three.js
      mesh.rotation.x = -Math.PI / 2;
      root = new THREE.Group();
      root.add(mesh);
    } else if (ext === 'obj') {
      const loader = new OBJLoader();
      root = await loader.loadAsync(url, (evt) => {
        if (evt.total > 0) onProgress?.(evt.loaded / evt.total);
      });
      root.rotation.x = -Math.PI / 2;
    } else if (ext === '3mf') {
      const file = new THREE.FileLoader().setResponseType('arraybuffer');
      const buffer = await file.loadAsync(url, (evt) => {
        if (evt.total > 0) onProgress?.(evt.loaded / evt.total);
      }) as ArrayBuffer;
      scale = threeMfScale(buffer);
      root = new ThreeMFLoader().parse(buffer);
      root.rotation.x = -Math.PI / 2;
    } else {
      const loader = new GLTFLoader();
      const gltf = await loader.loadAsync(url, (evt) => {
        if (evt.total > 0) onProgress?.(evt.loaded / evt.total);
      });
      root = gltf.scene;
      scale = 1000;
    }

    if (gen !== this.loadGeneration || this.disposed) {
      this.disposeModel(root);
      throw new Error('stale_load');
    }

    this.releaseModel();

    let triangles = 0;
    let hasTextures = false;
    root.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        const mesh = obj as THREE.Mesh;
        const geo = mesh.geometry;
        if (geo) {
          triangles += geo.index ? geo.index.count / 3 : (geo.attributes.position?.count ?? 0) / 3;
        }
        this.storedMaterials.push({ mesh, original: mesh.material });
        const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        for (const mat of mats) {
          const std = mat as THREE.MeshStandardMaterial;
          if (std && (std.map || std.normalMap || std.roughnessMap || std.emissiveMap)) {
            hasTextures = true;
          }
        }
      }
    });

    this.currentScale = scale;
    const scaled = new THREE.Group();
    scaled.add(root);
    scaled.scale.setScalar(scale);
    scaled.updateMatrixWorld(true);

    const scaledBox = new THREE.Box3().setFromObject(scaled);
    const scaledCenter = scaledBox.getCenter(new THREE.Vector3());
    const scaledSize = scaledBox.getSize(new THREE.Vector3());

    // Place model centered on X/Z and resting on Y=0 build plate
    this.modelOffset.set(-scaledCenter.x, -scaledBox.min.y, -scaledCenter.z);
    scaled.position.copy(this.modelOffset);

    this.modelGroup.add(scaled);
    this.applyShading(shading, hasTextures);

    this.modelRadius = Math.max(scaledSize.length() * 0.5, 18);
    this.modelCenter.set(0, scaledSize.y * 0.5, 0);
    this.controls.maxDistance = Math.max(4000, this.modelRadius * 4);
    this.camera.far = Math.max(10000, this.modelRadius * 8);
    this.camera.updateProjectionMatrix();

    if (preserveOrbit) {
      this.setOrbitSnapshot(preserveOrbit);
    } else {
      this.setCameraPreset('iso');
    }

    this.projectDefectPins();

    return {
      sizeX: Number(scaledSize.x.toFixed(1)),
      sizeY: Number(scaledSize.z.toFixed(1)), // Depth in CAD/printing terms
      sizeZ: Number(scaledSize.y.toFixed(1)), // Height (vertical)
      triangles: Math.round(triangles),
      hasTextures,
      unitLabel: 'mm',
    };
  }

  applyShading(mode: ShadingMode, hasTextures?: boolean): void {
    const useOriginal = mode === 'original' && (hasTextures ?? true);
    for (const entry of this.storedMaterials) {
      if (mode === 'wireframe') {
        entry.mesh.material = this.wireMaterial;
      } else if (useOriginal) {
        entry.mesh.material = entry.original;
      } else {
        entry.mesh.material = this.clayMaterial;
      }
    }
  }

  setCameraPreset(preset: CameraPreset): void {
    const dist = Math.max(this.modelRadius * 2.35, 90);
    const c = this.modelCenter;
    const nextPos = new THREE.Vector3();

    switch (preset) {
      case 'front':
        nextPos.set(c.x, c.y, c.z + dist);
        break;
      case 'back':
        nextPos.set(c.x, c.y, c.z - dist);
        break;
      case 'left':
        nextPos.set(c.x - dist, c.y, c.z);
        break;
      case 'right':
        nextPos.set(c.x + dist, c.y, c.z);
        break;
      case 'top':
        nextPos.set(c.x, c.y + dist * 1.15, c.z + 0.01);
        break;
      case 'iso':
      default:
        nextPos.set(c.x + dist * 0.68, c.y + dist * 0.48, c.z + dist * 0.78);
        break;
    }

    this.isInternalCameraSync = true;
    this.camera.position.copy(nextPos);
    this.controls.target.copy(c);
    this.controls.update();
    this.isInternalCameraSync = false;
    this.projectDefectPins();
  }

  getOrbitSnapshot(): OrbitSnapshot {
    return {
      position: [this.camera.position.x, this.camera.position.y, this.camera.position.z],
      target: [this.controls.target.x, this.controls.target.y, this.controls.target.z],
    };
  }

  setOrbitSnapshot(snapshot: OrbitSnapshot): void {
    this.isInternalCameraSync = true;
    this.camera.position.set(...snapshot.position);
    this.controls.target.set(...snapshot.target);
    this.controls.update();
    this.isInternalCameraSync = false;
    this.projectDefectPins();
  }

  private projectDefectPins(): void {
    if (!this.onPinsUpdate) return;
    if (this.defects.length === 0) {
      this.onPinsUpdate([]);
      return;
    }
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (width <= 0 || height <= 0) return;

    const pins: ProjectedPin[] = [];
    const vec = new THREE.Vector3();

    this.defects.forEach((defect, index) => {
      const coords = defect.position_m ?? defect.position ?? (
        typeof defect.x === 'number' && typeof defect.y === 'number' && typeof defect.z === 'number'
          ? [defect.x, defect.y, defect.z]
          : null
      );
      if (!coords) return;
      const scale = defect.position_m ? 1000 : this.currentScale;
      // Blender Z-up -> glTF/Three Y-up swizzle: (x, z, -y) scaled to viewport mm space
      vec.set(
        coords[0] * scale + this.modelOffset.x,
        coords[2] * scale + this.modelOffset.y,
        -coords[1] * scale + this.modelOffset.z,
      );
      vec.project(this.camera);
      const visible = vec.z >= -1 && vec.z <= 1;
      const x = (vec.x * 0.5 + 0.5) * width;
      const y = (-vec.y * 0.5 + 0.5) * height;
      pins.push({ index, x, y, visible, defect });
    });

    this.onPinsUpdate(pins);
  }

  dispose(): void {
    this.disposed = true;
    cancelAnimationFrame(this.rafId);
    this.resizeObserver.disconnect();
    this.clearModel();
    this.clayMaterial.dispose();
    this.wireMaterial.dispose();
    this.envTarget.dispose();
    this.pmrem.dispose();
    this.controls.dispose();
    this.renderer.dispose();
    if (this.renderer.domElement.parentNode === this.container) {
      this.container.removeChild(this.renderer.domElement);
    }
  }
}
