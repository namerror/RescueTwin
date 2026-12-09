import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { MTLLoader } from 'three/addons/loaders/MTLLoader.js';
import { OBJLoader } from 'three/addons/loaders/OBJLoader.js';

export type Pose = { x: number; y: number; yaw: number };
export type HumanPose = { x: number; y: number; z: number; rotation: [number, number, number, number] };
export type Floor = {
  name: string;
  grid: { width: number; height: number; origin: [number, number]; resolution: number };
  blocked: [number, number][];
  has_human: boolean;
  mesh: { file: string; materials: string[]; transform: number[][] } | null;
};

export function mapPoint(x: number, y: number, z = 0) {
  return new THREE.Vector3(x, z, -y);
}

function dispose(object: THREE.Object3D) {
  const textures = new Set<THREE.Texture>();
  object.traverse(child => {
    if (!(child instanceof THREE.Mesh)) return;
    child.geometry.dispose();
    for (const material of Array.isArray(child.material) ? child.material : [child.material]) {
      for (const value of Object.values(material)) {
        if (value instanceof THREE.Texture) textures.add(value);
      }
      material.dispose();
    }
  });
  for (const texture of textures) texture.dispose();
}

export class FloorView {
  private readonly renderer = new THREE.WebGLRenderer({ antialias: true });
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(43, 1, .03, 2000);
  private readonly orbit = new OrbitControls(this.camera, this.renderer.domElement);
  private readonly staticFloor = new THREE.Group();
  private readonly robot = new THREE.Group();
  private readonly human = new THREE.Group();
  private generation = 0;
  private floor: Floor | null = null;

  constructor(private readonly viewport: HTMLElement) {
    this.renderer.localClippingEnabled = true;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.scene.background = new THREE.Color('#15252d');
    this.scene.add(this.staticFloor, this.robot, this.human);
    const light = new THREE.DirectionalLight('#effaf7', 2);
    light.position.set(-3, 8, 5);
    this.scene.add(light, new THREE.AmbientLight('#b7d5db', 1.2));
    this.orbit.maxPolarAngle = Math.PI / 2;
    this.orbit.minDistance = .3;

    const body = new THREE.Mesh(new THREE.CylinderGeometry(.12, .12, .16, 20),
      new THREE.MeshBasicMaterial({ color: '#8ef4df' }));
    body.position.y = .11;
    const arrow = new THREE.Mesh(new THREE.ConeGeometry(.067, .18, 12),
      new THREE.MeshBasicMaterial({ color: '#8ef4df' }));
    arrow.position.set(.16, .12, 0);
    arrow.rotation.z = -Math.PI / 2;
    this.robot.add(body, arrow);
    this.robot.visible = false;
    viewport.append(this.renderer.domElement);
    new ResizeObserver(() => this.resize()).observe(viewport);
  }

  private resize() {
    const { clientWidth: width, clientHeight: height } = this.viewport;
    if (!width || !height) return;
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height, false);
  }

  reset() {
    if (!this.floor) return;
    const { width, height, origin, resolution } = this.floor.grid;
    const span = Math.max(width, height) * resolution;
    const center = mapPoint(origin[0] + width * resolution / 2, origin[1] + height * resolution / 2);
    this.orbit.target.copy(center);
    this.camera.position.copy(center).add(new THREE.Vector3(span * .5, span * .86, span * .78));
    this.orbit.update();
    this.resize();
  }

  clear() {
    this.generation++;
    for (const child of [...this.staticFloor.children]) {
      child.removeFromParent();
      dispose(child);
    }
    for (const child of [...this.human.children]) {
      child.removeFromParent();
      dispose(child);
    }
    this.floor = null;
    this.robot.visible = false;
    this.human.visible = false;
  }

  async load(floor: Floor, url: string) {
    this.clear();
    const generation = this.generation;
    this.floor = floor;
    this.reset();
    if (floor.has_human) void this.loadHuman(url, generation);
    if (!floor.mesh) {
      this.addPublicFloor(floor);
      return;
    }

    const base = url + '/assets/';
    const mesh = floor.mesh;
    const manager = new THREE.LoadingManager();
    const loader = new OBJLoader(manager);
    const materials = await Promise.all(mesh.materials.map(async name => {
      const response = await fetch(base + encodeURIComponent(name));
      if (!response.ok) throw new Error('Scan material unavailable');
      return response.text();
    }));
    if (generation !== this.generation) return;
    if (materials.length) loader.setMaterials(new MTLLoader(manager).parse(materials.join('\n'), base));
    const object = await loader.loadAsync(base + encodeURIComponent(mesh.file));
    if (generation !== this.generation) {
      dispose(object);
      return;
    }
    const cutaway = new THREE.Plane(new THREE.Vector3(0, -1, 0), 1.3);
    object.traverse(child => {
      if (!(child instanceof THREE.Mesh)) return;
      const unlit = (material: THREE.MeshPhongMaterial) => {
        material.dispose();
        return new THREE.MeshBasicMaterial({ map: material.map, color: material.color, side: THREE.DoubleSide,
          clippingPlanes: [cutaway] });
      };
      child.material = Array.isArray(child.material) ? child.material.map(unlit) : unlit(child.material);
    });
    const registration = new THREE.Matrix4().set(
      ...mesh.transform.flat() as Parameters<THREE.Matrix4['set']>,
    );
    const mapToThree = new THREE.Matrix4().makeRotationX(-Math.PI / 2);
    object.applyMatrix4(mapToThree.multiply(registration));
    this.staticFloor.add(object);
  }

  private async loadHuman(url: string, generation: number) {
    try {
      const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
      if (generation !== this.generation) return;
      const { scene } = await new GLTFLoader().loadAsync(url + '/human.glb');
      if (generation !== this.generation) {
        dispose(scene);
        return;
      }
      this.human.add(scene);
    } catch {
      if (generation === this.generation) {
        const marker = new THREE.Mesh(new THREE.CapsuleGeometry(.18, 1.25, 8, 12),
          new THREE.MeshBasicMaterial({ color: '#eac1fc' }));
        marker.position.y = .805;
        this.human.add(marker);
      }
    }
  }

  private addPublicFloor(floor: Floor) {
    const { origin, resolution, width, height } = floor.grid;
    const bottom = new THREE.Mesh(new THREE.BoxGeometry(width * resolution, .1, height * resolution),
      new THREE.MeshBasicMaterial({ color: '#556d72' }));
    bottom.position.copy(mapPoint(origin[0] + width * resolution / 2, origin[1] + height * resolution / 2, -.05));
    const walls = new THREE.InstancedMesh(new THREE.BoxGeometry(resolution, .65, resolution),
      new THREE.MeshLambertMaterial({ color: '#a4bebc' }), floor.blocked.length);
    floor.blocked.forEach(([x, y], i) => {
      const point = mapPoint(origin[0] + (x + .5) * resolution, origin[1] + (y + .5) * resolution, .325);
      walls.setMatrixAt(i, new THREE.Matrix4().makeTranslation(point.x, point.y, point.z));
    });
    this.staticFloor.add(bottom, walls);
  }

  draw(pose: Pose | null, humanPose: HumanPose | null) {
    this.robot.visible = pose !== null;
    if (pose) {
      this.robot.position.copy(mapPoint(pose.x, pose.y));
      this.robot.rotation.y = pose.yaw;
    }
    this.human.visible = humanPose !== null;
    if (humanPose) {
      this.human.position.copy(mapPoint(humanPose.x, humanPose.y, humanPose.z));
      const [x, y, z, w] = humanPose.rotation;
      this.human.quaternion.set(x, z, -y, w);
    }
    this.renderer.render(this.scene, this.camera);
  }
}
