import './styles.css';
import { reportViewerError, startMonitoring } from './monitoring';
import type { Floor, FloorView, HumanPose, Pose } from './floorView';

await startMonitoring().catch(() => {});
await import('../../scripts/gazebo_setup.js');

type SetupStatus = { phase: string; run_id?: string };
type Telemetry = {
  run_id: string;
  sequence: number;
  epoch: number;
  status: 'ready' | 'unavailable' | 'disconnected';
  sim_ms: number | null;
  pose: Pose | null;
  human_pose: HumanPose | null;
  hazard: { heat: number; smoke: number; sim_ms: number } | null;
};
type Preview = {
  id: string;
  epoch: number;
  sim_ms: number;
  width: number;
  height: number;
  rgb: string;
  depth_mm: string;
};
type CameraResponse = { status: 'ready' | 'missing' | 'stale'; frame: Preview | null };

const byId = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const setup = byId('setup');
const live = byId('live');
const rgb = byId<HTMLCanvasElement>('rgb').getContext('2d')!;
const depth = byId<HTMLCanvasElement>('depth').getContext('2d')!;
let view: FloorView | undefined;
let run: LiveRun | undefined;

function blendPose(from: Pose, to: Pose, progress: number): Pose {
  const delta = to.yaw - from.yaw;
  return {
    x: from.x + (to.x - from.x) * progress,
    y: from.y + (to.y - from.y) * progress,
    yaw: from.yaw + Math.atan2(Math.sin(delta), Math.cos(delta)) * progress,
  };
}

function paint(canvas: CanvasRenderingContext2D, width: number, height: number,
  pixel: (index: number) => [number, number, number]) {
  if (canvas.canvas.width !== width || canvas.canvas.height !== height) {
    canvas.canvas.width = width;
    canvas.canvas.height = height;
  }
  const image = canvas.createImageData(width, height);
  for (let i = 0; i < width * height; i++) {
    const [r, g, b] = pixel(i);
    image.data.set([r, g, b, 255], i * 4);
  }
  canvas.putImageData(image, 0, 0);
}

function drawCamera(frame: Preview) {
  const color = Uint8Array.from(atob(frame.rgb), char => char.charCodeAt(0));
  const ranges = Uint8Array.from(atob(frame.depth_mm), char => char.charCodeAt(0));
  if (color.length !== frame.width * frame.height * 3 || ranges.length !== frame.width * frame.height * 2) {
    throw new Error('Incomplete RGB-D preview');
  }
  paint(rgb, frame.width, frame.height, i => [color[i * 3], color[i * 3 + 1], color[i * 3 + 2]]);
  paint(depth, frame.width, frame.height, i => {
    const mm = ranges[i * 2] + 256 * ranges[i * 2 + 1];
    if (mm === 0) return [108, 57, 89];
    const level = Math.round(245 - 205 * Math.max(0, Math.min(1, (mm - 80) / 7920)));
    return [level, level, level];
  });
}

class LiveRun {
  private readonly url: string;
  private readonly lifetime = new AbortController();
  private readonly events: EventSource;
  private telemetry: Telemetry | null = null;
  private received = 0;
  private from: Pose | null = null;
  private animation = 0;
  private frameId = '';
  private cameraTimer = 0;
  private cameraRequest: AbortController | undefined;

  constructor(readonly id: string) {
    this.url = '/api/view/v1/runs/' + encodeURIComponent(id);
    this.events = new EventSource(this.url + '/telemetry');
    this.events.onmessage = event => {
      if (this.lifetime.signal.aborted) return;
      const next = JSON.parse(event.data) as Telemetry | null;
      if (next && (next.run_id !== this.id || next.sequence <= (this.telemetry?.sequence ?? 0))) return;
      if (this.telemetry && next && this.telemetry.epoch !== next.epoch) this.clearCamera('Waiting for camera');
      this.from = next && this.telemetry?.epoch === next.epoch ? this.interpolated(performance.now()) : null;
      this.received = performance.now();
      this.telemetry = next;
      this.showTelemetry();
    };
    this.events.onerror = () => {
      this.telemetry = this.from = null;
      this.showTelemetry('Reconnecting');
    };
    byId('floor-name').textContent = 'Floor view';
    byId('human-label').hidden = true;
    byId('view-error').hidden = true;
    this.showTelemetry('Waiting');
    this.clearCamera('Waiting for camera');
    void this.loadFloor();
    this.animation = requestAnimationFrame(this.render);
    this.syncCamera();
  }

  private async loadFloor() {
    try {
      const response = await fetch(this.url + '/scene', { signal: this.lifetime.signal });
      if (!response.ok) throw new Error('Floor unavailable');
      const floor: Floor = await response.json();
      const { FloorView } = await import('./floorView');
      if (this.lifetime.signal.aborted) return;
      byId('floor-name').textContent = floor.name;
      byId('human-label').hidden = !floor.has_human;
      view ??= new FloorView(byId('viewport'));
      await view.load(floor, this.url);
    } catch (cause) {
      if (this.lifetime.signal.aborted) return;
      reportViewerError(cause);
      const error = byId('view-error');
      error.textContent = 'The 3D floor could not be displayed.';
      error.hidden = false;
    }
  }

  private showTelemetry(status?: string) {
    const data = this.telemetry;
    byId('clock').textContent = data?.sim_ms != null ? (data.sim_ms / 1000).toFixed(1) + ' s' : '—';
    byId('localization').textContent = status ?? (data?.status === 'ready' ? 'Ready'
      : data?.status === 'unavailable' ? 'Unavailable' : 'Reconnecting');
    byId('heat').textContent = data?.hazard?.heat.toFixed(2) ?? '—';
    byId('smoke').textContent = data?.hazard?.smoke.toFixed(2) ?? '—';
  }

  private interpolated(now: number) {
    const pose = this.telemetry?.pose ?? null;
    if (now - this.received > 1000 || !pose) return null;
    return this.from ? blendPose(this.from, pose, Math.max(0, Math.min(1, (now - this.received) / 200))) : pose;
  }

  private render = (now: number) => {
    if (this.telemetry && now - this.received > 1000) {
      this.telemetry = this.from = null;
      this.showTelemetry('Reconnecting');
    }
    view?.draw(this.interpolated(now), this.telemetry?.human_pose ?? null);
    this.animation = requestAnimationFrame(this.render);
  };

  private clearCamera(message: string) {
    this.frameId = '';
    for (const canvas of [rgb, depth]) canvas.clearRect(0, 0, canvas.canvas.width, canvas.canvas.height);
    byId('camera-status').textContent = message;
  }

  syncCamera() {
    window.clearTimeout(this.cameraTimer);
    this.cameraRequest?.abort();
    if (!document.hidden && !this.lifetime.signal.aborted) void this.pollCamera();
  }

  private async pollCamera() {
    const request = new AbortController();
    this.cameraRequest = request;
    try {
      const response = await fetch(this.url + '/rgbd?after=' + encodeURIComponent(this.frameId),
        { signal: AbortSignal.any([request.signal, AbortSignal.timeout(1500)]) });
      if (!response.ok) throw new Error('Preview unavailable');
      const { status, frame }: CameraResponse = await response.json();
      if (request.signal.aborted) return;
      if (status !== 'ready') {
        this.clearCamera(status === 'missing' ? 'Waiting for camera' : 'Camera stale');
      } else if (frame && (!this.telemetry || frame.epoch === this.telemetry.epoch)) {
        drawCamera(frame);
        this.frameId = frame.id;
        byId('camera-status').textContent = (frame.sim_ms / 1000).toFixed(1) + ' s';
      }
    } catch {
      if (!request.signal.aborted) this.clearCamera('Camera unavailable');
    } finally {
      if (!request.signal.aborted && !document.hidden) {
        this.cameraTimer = window.setTimeout(() => void this.pollCamera(), 500);
      }
    }
  }

  close() {
    this.lifetime.abort();
    this.events.close();
    this.syncCamera();
    cancelAnimationFrame(this.animation);
    this.clearCamera('Waiting for camera');
    view?.clear();
  }
}

document.addEventListener('rescuetwin:status', event => {
  const status = (event as CustomEvent<SetupStatus>).detail;
  const id = status.phase === 'running' ? status.run_id : undefined;
  live.hidden = !id;
  setup.hidden = Boolean(id);
  if (run?.id === id) return;
  run?.close();
  run = id ? new LiveRun(id) : undefined;
});
document.addEventListener('visibilitychange', () => run?.syncCamera());
window.addEventListener('pagehide', () => { run?.close(); run = undefined; });
byId('reset-view').addEventListener('click', () => view?.reset());
