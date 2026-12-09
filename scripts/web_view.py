"""Read-only projection of one launched Gazebo run for the local Three.js app."""

import base64
import json
import math
import os
from pathlib import Path
import re
import struct
from threading import Lock
import time
from urllib.request import Request, urlopen


OBSERVATION_INTERVAL = .2
CAMERA_INTERVAL = .5


def policy_descriptor(run_dir, port):
    client = json.loads((run_dir / 'policy-client.json').read_text())
    url = client['url']
    if not re.fullmatch(rf'http://127\.0\.0\.1:{port}/policy/v1/runs/[a-f0-9]+', url):
        raise ValueError('Unexpected policy endpoint')
    return url, client['token']


def preview(frame, epoch):
    width, height = frame['width'], frame['height']
    if not (0 < width <= 320 and 0 < height <= 240):
        raise ValueError('Unexpected RGB-D dimensions')
    rgb = base64.b64decode(frame['rgb'], validate=True)
    depth = base64.b64decode(frame['depth'], validate=True)
    if len(rgb) != width * height * 3 or len(depth) != width * height * 4:
        raise ValueError('Incomplete RGB-D pair')

    out_width, out_height = min(width, 160), min(height, 120)
    color = bytearray()
    ranges = bytearray()
    columns = [x * width // out_width for x in range(out_width)]
    for y in range(out_height):
        row = (y * height // out_height) * width
        for x in columns:
            start = row + x
            color.extend(rgb[start * 3:start * 3 + 3])
            metres, = struct.unpack_from('<f', depth, start * 4)
            mm = min(65535, max(1, round(metres * 1000))) if math.isfinite(metres) and metres > 0 else 0
            ranges.extend(struct.pack('<H', mm))
    return dict(id=f"{epoch}:{frame['frame_id']}", epoch=epoch, width=out_width, height=out_height,
                sim_ms=frame['stamp_ns'] // 1_000_000, source=frame['source'],
                rgb=base64.b64encode(color).decode(), depth_mm=base64.b64encode(ranges).decode())


class WebView:
    def __init__(self, run_dir, port, floor):
        self.id = run_dir.name
        self.url, self.token = policy_descriptor(run_dir, port)
        self.scene = dict(name=floor.name, grid={
            key: floor.scene['grid'][key] for key in ('width', 'height', 'origin', 'resolution')
        }, blocked=sorted(floor.blocked), mesh=None)
        self.assets = set()
        self.scan = (run_dir / 'scan').resolve()
        self.human_pose_file = run_dir / 'viewer-human-pose.json'
        self.human_mesh = run_dir / 'human' / 'survivor-static.glb'
        self.scene['has_human'] = self.human_mesh.is_file()
        if floor.bundle is not None:
            mesh = floor.scene['mesh']
            self.scene['mesh'] = {key: mesh[key] for key in ('file', 'materials', 'transform')}
            self.assets = set(floor.scene['assets'])
        self.lock = Lock()
        self.camera_lock = Lock()
        self.epoch = self.sequence = 0
        self.clock = None
        self.latest = None
        self.latest_at = 0.
        self.next_frame = 0.
        self.frame_result = dict(status='missing', frame=None)

    def asset(self, name):
        if name not in self.assets or name != Path(name).name:
            return None
        target = (self.scan / name).resolve()
        return target if target.parent == self.scan and target.is_file() else None

    def request(self, endpoint):
        request = Request(self.url + endpoint, headers={'Authorization': 'Bearer ' + self.token})
        with urlopen(request, timeout=.45) as response:
            return json.load(response)

    def human_pose(self):
        if not self.scene['has_human']:
            return None
        try:
            with self.human_pose_file.open() as source:
                if time.time() - os.fstat(source.fileno()).st_mtime > 1.:
                    return None
                value = json.load(source)
            xyz = {key: float(value[key]) for key in ('x', 'y', 'z')}
            rotation = [float(component) for component in value['rotation']]
            if len(rotation) == 4 and all(math.isfinite(n) for n in (*xyz.values(), *rotation)):
                return dict(**xyz, rotation=rotation)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def sample(self):
        try:
            obs = self.request('/observations')
            clock = obs['stamp_ns']
            pose = obs['pose'] if obs['localization_status'] == 'ready' else None
            hazard = obs['hazard'] if pose is not None else None
            pose = {key: pose[key] for key in ('x', 'y', 'yaw')} if pose is not None else None
            if hazard is not None:
                hazard = dict(heat=hazard['heat'], smoke=hazard['smoke'],
                              sim_ms=hazard['stamp_ns'] // 1_000_000)
            status = 'ready' if pose is not None else 'unavailable'
        except (OSError, ValueError, KeyError, TypeError):
            clock = pose = hazard = None
            status = 'disconnected'
        human_pose = self.human_pose()
        with self.lock:
            if clock is not None:
                if self.clock is not None and clock < self.clock:
                    self.epoch += 1
                self.clock = clock
            self.sequence += 1
            self.latest = dict(run_id=self.id, sequence=self.sequence, epoch=self.epoch, status=status,
                               sim_ms=clock // 1_000_000 if clock is not None else None,
                               pose=pose, hazard=hazard, human_pose=human_pose)
            self.latest_at = time.monotonic()

    def snapshot(self):
        with self.lock:
            return self.latest if time.monotonic() - self.latest_at < 1. else None

    def camera(self, after):
        with self.camera_lock:
            snapshot = self.snapshot()
            if snapshot is None or snapshot['status'] == 'disconnected':
                return dict(status='stale', frame=None)
            epoch = snapshot['epoch']
            if time.monotonic() >= self.next_frame or self.frame_result.get('epoch') != epoch:
                self.next_frame = time.monotonic() + CAMERA_INTERVAL
                try:
                    response = self.request('/frames/latest')
                    status, frame = response['status'], response['frame']
                    cached = self.frame_result['frame']
                    if status != 'ready' or frame is None:
                        result = None
                    elif cached and cached['id'] == f"{epoch}:{frame['frame_id']}":
                        result = cached
                    else:
                        result = preview(frame, epoch)
                except (OSError, ValueError, KeyError, TypeError, struct.error):
                    status, result = 'stale', None
                self.frame_result = dict(status=status, frame=result, epoch=epoch)
            snapshot = self.snapshot()
            if snapshot is None or snapshot['epoch'] != epoch or snapshot['status'] == 'disconnected':
                return dict(status='stale', frame=None)
            frame = self.frame_result['frame']
            if frame is not None and frame['id'] == after:
                return dict(status='ready', frame=None)
            return self.frame_result
