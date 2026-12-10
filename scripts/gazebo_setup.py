"""Local setup screen and process supervisor for the Gazebo policy simulator."""

from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import re
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread
import time
import traceback
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import Request, urlopen
import uuid
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
ROS_PACKAGE = ROOT / 'ros2_sim/src/rescuetwin_sim'
ROS_SETUP = Path('/opt/ros/jazzy/setup.bash')
sys.path.insert(0, str(ROS_PACKAGE / 'scripts'))
from human_mesh import HumanMeshError
from prepare_policy_run import (
    DEMO_IGNITION, HUMAN_SEARCH_CELL, PUBLIC_SPAWN, prepare, public_floor,
    validate_human_cell, validate_ignitions,
)
from prepare_world import prepare as prepare_scan, validate_floor

if __package__:
    from .web_view import OBSERVATION_INTERVAL, WebView
else:
    from web_view import OBSERVATION_INTERVAL, WebView


class SetupError(RuntimeError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass
class Floor:
    id: str
    name: str
    scene: dict
    spawn: tuple
    bundle: Path | None = None
    reviewed: Path | None = None
    revision: str = 'public'

    def __post_init__(self):
        _, self.blocked, self.spawn_cell = validate_floor(self.scene, self.spawn)

    def public(self, saved):
        grid = self.scene['grid']
        ignitions = []
        human_cell = None
        if isinstance(saved, dict) and saved.get('revision') == self.revision:
            ignitions = saved.get('ignitions', [])
            try:
                validate_ignitions(self.scene, self.blocked, self.spawn_cell, ignitions)
            except ValueError:
                ignitions = []
            human_cell = saved.get('human_cell')
            try:
                validate_human_cell(self.scene, self.blocked, self.spawn_cell, human_cell)
            except ValueError:
                human_cell = None
        return dict(id=self.id, name=self.name, revision=self.revision, public=self.bundle is None,
                    grid={key: grid[key] for key in ('width', 'height', 'resolution', 'origin')},
                    blocked=sorted(self.blocked), spawn=self.spawn_cell, yaw=self.spawn[2],
                    exits=[exit['cell'] for exit in self.scene['exits']], ignitions=ignitions,
                    human_cell=human_cell, preset=[DEMO_IGNITION] if self.bundle is None else None,
                    human_preset=HUMAN_SEARCH_CELL if self.bundle is None else None)


def private_floor(bundle, reviewed=None, spawn=None):
    manifest = (bundle / 'scene.json').read_bytes()
    scene = json.loads(manifest)
    if spawn is None:
        grid = scene['grid']
        cell = scene.get('robot_start') or scene['exits'][0]['cell']
        center = tuple(origin + (i + .5) * grid['resolution'] for origin, i in zip(grid['origin'], cell))
        spawn = (*center, 0.)
    spawn = tuple(spawn)
    revision = digest(manifest + json.dumps(spawn).encode())
    identity = digest(os.fsencode(reviewed or bundle))[:24]
    return Floor(identity, scene.get('name') or 'Private floor', scene, spawn, bundle, reviewed, revision)


def discover_floors(ros_data, bundles, *, public_only=False):
    scene = public_floor()
    public = Floor('public', scene['name'], scene, PUBLIC_SPAWN, revision=digest(json.dumps(scene).encode()))
    floors = {'public': public}
    if public_only:
        return floors
    reviewed_bundles = set()
    reviewed_poses = set()
    for manifest in sorted(ros_data.glob('*/source.json')):
        if not (manifest.parent / 'scan').is_dir():
            continue
        try:
            source = json.loads(manifest.read_text())
            bundle = Path(source['bundle']).resolve()
            floor = private_floor(bundle, manifest.parent, source['spawn_xy_yaw'])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
        key = (bundle, floor.spawn)
        if key in reviewed_poses:
            continue
        reviewed_poses.add(key)
        reviewed_bundles.add(bundle)
        floors[floor.id] = floor
    for manifest in sorted(bundles.glob('*/bundle/scene.json')):
        bundle = manifest.parent.resolve()
        if bundle in reviewed_bundles:
            continue
        try:
            floor = private_floor(bundle)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
        floors[floor.id] = floor
    names = [floor.name for floor in floors.values()]
    for floor in floors.values():
        if names.count(floor.name) > 1 and floor.reviewed:
            floor.name = f'{floor.name} · {floor.reviewed.name}'
    return floors


def load_settings(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def source_environment(path, env):
    # Pass the path as a positional argument. ROS setup prints no environment to the terminal.
    result = subprocess.check_output(
        ['bash', '-c', 'source "$1" >/dev/null && env -0', 'gazebo-setup', str(path)], env=env)
    return dict(os.fsdecode(item).split('=', 1) for item in result.split(b'\0') if item)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def stop_process(process):
    if process.poll() is not None:
        return
    for sig, timeout in ((signal.SIGINT, 8), (signal.SIGTERM, 3)):
        try:
            os.killpg(process.pid, sig)
            process.wait(timeout=timeout)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue
    os.killpg(process.pid, signal.SIGKILL)
    process.wait()


@dataclass
class Session:
    run_dir: Path
    cancel: Event = field(default_factory=Event)
    phase: str = 'starting'
    message: str = 'Checking Gazebo setup…'
    worker: Thread | None = None
    view: WebView | None = None


class Launcher:
    def __init__(self, ros_data, bundle_root, headless=False, *, lightweight=False, selected_model=None):
        self.ros_data = ros_data
        self.bundle_root = bundle_root
        self.lightweight = lightweight
        self.selected_model = selected_model
        self.state_dir = ros_data / ('lightweight' if lightweight else 'launcher')
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.client_path = self.state_dir / 'policy-client.json'
        self.settings_path = self.state_dir / 'last-setup.json'
        self.settings = load_settings(self.settings_path)
        self.floors = {}
        self.lock = Lock()
        self.session = None
        self.headless = headless
        self.public_only = os.environ.get('RESCUETWIN_SENTRY_PUBLIC_ONLY') == '1'
        self.sentry = None
        self.browser_monitoring = {}
        self.browser_ingest = None

    def start_monitoring(self):
        if not self.public_only:
            return
        if os.environ.get('SENTRY_DSN'):
            import sentry_sdk
            from rescuetwin.monitoring import initialize
            initialize('lightweight-launcher' if self.lightweight else 'engineer-launcher')
            self.sentry = sentry_sdk
            self.monitoring_log('RescueTwin launcher started')
        if self.lightweight and (dsn := os.environ.get('VITE_SENTRY_DSN')):
            url = urlsplit(dsn)
            if url.scheme != 'https' or not re.fullmatch(r'[a-zA-Z0-9.-]+', url.hostname or ''):
                raise SetupError('VITE_SENTRY_DSN must use an HTTPS Sentry ingest host.')
            self.browser_ingest = f'https://{url.hostname}' + (f':{url.port}' if url.port else '')
            self.browser_monitoring = dict(
                dsn=dsn, environment=os.environ.get('SENTRY_ENVIRONMENT', 'development'),
                release=os.environ.get('VITE_SENTRY_RELEASE') or os.environ.get('SENTRY_RELEASE'),
            )

    def monitoring_log(self, message):
        if self.sentry:
            from sentry_sdk.logger import info
            info(message)

    @contextmanager
    def request_span(self, name, headers):
        if not self.sentry:
            yield
            return
        with self.sentry.isolation_scope():
            self.sentry.continue_trace({key: headers[key] for key in ('sentry-trace', 'baggage')
                                        if key in headers})
            with self.sentry.start_span(name=name, attributes={'sentry.op': 'http.server'}):
                try:
                    yield
                except ConnectionError:
                    raise
                except Exception:
                    self.sentry.capture_exception()
                    raise

    def catalog(self):
        floors = discover_floors(self.ros_data, self.bundle_root, public_only=self.public_only)
        with self.lock:
            self.floors = floors
            preferred = next((floor.id for floor in floors.values()
                              if floor.bundle and floor.bundle.parent.name == self.selected_model), None)
            selected = self.settings.get('_selected')
            return {'floors': [floor.public(self.settings.get(floor.id, {})) for floor in floors.values()],
                    'selected': preferred or (selected if selected in floors else 'public')}

    def status(self):
        with self.lock:
            session = self.session
            if session is None:
                return dict(phase='idle', message='')
            state = dict(phase=session.phase, message=session.message)
            if session.phase == 'running':
                state['client'] = str(self.client_path)
                if session.view is not None:
                    state['run_id'] = session.view.id
            return state

    def live_session(self, run_id):
        with self.lock:
            session = self.session
            if (self.lightweight and session and session.phase == 'running' and not session.cancel.is_set()
                    and session.view and session.view.id == run_id):
                return session
        return None

    def set_status(self, session, phase, message):
        with self.lock:
            session.phase, session.message = phase, message

    def publish_client(self, session):
        with self.lock:
            if session.cancel.is_set():
                return
            descriptor = session.run_dir / 'policy-client.json'
            self.client_path.symlink_to(descriptor.relative_to(self.state_dir))
            session.phase, session.message = 'running', 'Gazebo, RGB-D, and thermal are ready.'
            example = shlex.quote(str(ROOT / 'ros2_sim/examples/policy_client.py'))
            descriptor_arg = f' --client {shlex.quote(str(self.client_path))}' if self.lightweight else ''
            print(f'Policy client file: {self.client_path}\n'
                  f'Try in a second terminal: python3 {example}{descriptor_arg} velocity 0.10 0 2', flush=True)

    def clear_client(self):
        if self.client_path.is_symlink():
            self.client_path.unlink(missing_ok=True)

    def start(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get('floor'), str):
            raise SetupError('Choose a floor before launching.')
        with self.lock:
            if self.session and self.session.worker.is_alive():
                raise SetupError('Stop the current run before starting another.')
            floor = self.floors.get(payload['floor'])
            if floor is None:
                raise SetupError('Choose a floor before launching.')
            if payload.get('revision') != floor.revision:
                raise SetupError('This floor changed. Reload the setup screen and choose placements again.')
            ignitions = payload.get('ignitions')
            human_cell = payload.get('human_cell')
            validate_ignitions(floor.scene, floor.blocked, floor.spawn_cell, ignitions)
            validate_human_cell(floor.scene, floor.blocked, floor.spawn_cell, human_cell)
            saved = self.settings | {'_selected': floor.id,
                                     floor.id: dict(revision=floor.revision, ignitions=ignitions,
                                                    human_cell=human_cell)}
            with tempfile.NamedTemporaryFile(mode='w', dir=self.state_dir, delete=False) as pending:
                json.dump(saved, pending)
            Path(pending.name).replace(self.settings_path)
            self.settings = saved
            session = Session(self.state_dir / 'runs' / uuid.uuid4().hex)
            session.worker = Thread(target=self.run, args=(session, floor, ignitions, human_cell), daemon=True)
            self.session = session
            session.worker.start()

    def stop(self):
        with self.lock:
            session = self.session
            if session and session.worker.is_alive():
                session.cancel.set()
                session.phase, session.message = 'stopping', 'Stopping Gazebo…'
                self.clear_client()
            return session

    def run_command(self, session, arguments, output, env, error, cwd=ROOT):
        with subprocess.Popen(arguments, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT,
                              start_new_session=True) as child:
            while child.poll() is None:
                if session.cancel.wait(.1):
                    stop_process(child)
                    raise InterruptedError
            if child.returncode:
                raise SetupError(error)

    def ensure_tools(self, session, output):
        if not ROS_SETUP.is_file():
            raise SetupError('Install ROS 2 Jazzy and the system packages in the Gazebo quickstart.')
        virtual_display = self.lightweight and shutil.which('xvfb-run') and shutil.which('xauth')
        if not (os.environ.get('DISPLAY') or (not self.headless and os.environ.get('WAYLAND_DISPLAY'))
                or virtual_display):
            raise SetupError('Start from a desktop with XWayland or install xvfb and xauth for headless rendering.')
        env = source_environment(ROS_SETUP, os.environ.copy())
        uv, colcon = (shutil.which(name, path=env.get('PATH')) for name in ('uv', 'colcon'))
        if not all((uv, colcon, shutil.which('gz', path=env.get('PATH')))):
            raise SetupError('Install uv and the system packages in the one-time Gazebo quickstart.')
        env.setdefault('ROS_LOG_DIR', str(self.state_dir / 'ros-logs'))
        lock_hash = digest((ROOT / 'uv.lock').read_bytes() + (ROOT / 'pyproject.toml').read_bytes())
        package_hash = digest(b''.join(
            str(p.relative_to(ROS_PACKAGE)).encode() + p.read_bytes()
            for p in sorted(ROS_PACKAGE.rglob('*')) if p.is_file() and '__pycache__' not in p.parts))
        venv = self.state_dir / 'venv'
        python = venv / 'bin/python'
        install = self.state_dir / 'install'
        ros_overlay = install / 'local_setup.bash'
        stamp = self.state_dir / 'dependencies.json'
        installed = load_settings(stamp)
        if installed.get('python') != lock_hash or not python.is_file():
            self.set_status(session, 'starting', 'Preparing the Gazebo Python environment…')
            self.run_command(session, [uv, 'sync', '--locked', '--python', '/usr/bin/python3',
                                       '--extra', 'ros-policy'], output,
                             {**env, 'UV_PROJECT_ENVIRONMENT': str(venv)},
                             'Python setup failed. Check the local setup log and retry.')
        if installed.get('ros') != package_hash or not ros_overlay.is_file():
            self.set_status(session, 'starting', 'Building the RescueTwin ROS package…')
            self.run_command(session, [colcon, '--log-base', str(self.state_dir / 'colcon-log'),
                                       'build', '--base-paths', str(ROS_PACKAGE),
                                       '--build-base', str(self.state_dir / 'build'),
                                       '--install-base', str(install), '--packages-select', 'rescuetwin_sim',
                                       '--cmake-args', '-DPython3_EXECUTABLE=/usr/bin/python3'],
                             output, env, 'ROS build failed. Check the local setup log and retry.')
        stamp.write_text(json.dumps({'python': lock_hash, 'ros': package_hash}))
        models_path = 'opt/ros/jazzy/share/turtlebot3_gazebo/models'
        models = [Path('/') / models_path, self.ros_data / 'robot' / models_path,
                  self.state_dir / 'robot' / models_path]
        for path in models:
            if (path / 'turtlebot3_burger/model.sdf').is_file() and (
                    path / 'turtlebot3_burger/model.config').is_file() and (path / 'turtlebot3_common/meshes').is_dir():
                return python, path, source_environment(ros_overlay, env)
        self.set_status(session, 'starting', 'Preparing TurtleBot3 assets…')
        with tempfile.TemporaryDirectory(dir=self.state_dir) as stage:
            self.run_command(session, ['apt-get', 'download', 'ros-jazzy-turtlebot3-gazebo'],
                             output, env, 'TurtleBot3 download failed. Check the ROS apt setup and retry.', cwd=stage)
            package, = Path(stage).glob('ros-jazzy-turtlebot3-gazebo_*.deb')
            self.run_command(session, ['dpkg-deb', '-x', package, self.state_dir / 'robot'],
                             output, env, 'TurtleBot3 extraction failed. Check the local setup log and retry.')
        return python, models[-1], source_environment(ros_overlay, env)

    def prepare_floor(self, floor):
        if floor.bundle is None:
            return None
        if floor.reviewed:
            source = json.loads((floor.reviewed / 'source.json').read_text())
            if Path(source['bundle']).resolve() != floor.bundle:
                raise SetupError('This floor changed. Reload the setup screen and choose placements again.')
            current = private_floor(floor.bundle, floor.reviewed, source['spawn_xy_yaw'])
        else:
            current = private_floor(floor.bundle)
        if current.revision != floor.revision:
            raise SetupError('This floor changed. Reload the setup screen and choose placements again.')
        if floor.reviewed:
            return floor.reviewed
        output = self.state_dir / 'floors' / floor.revision
        if not (output / 'source.json').is_file():
            prepare_scan(floor.bundle, output, floor.spawn)
        return output

    def run(self, session, floor, ignitions, human_cell):
        log_dir = self.state_dir / 'logs'
        log_dir.mkdir(exist_ok=True)
        log = log_dir / (session.run_dir.name + '.log')
        process = None
        phase, message = 'idle', 'Gazebo stopped.'
        try:
            with log.open('w') as output:
                python, models, env = self.ensure_tools(session, output)
                env.pop('VITE_SENTRY_DSN', None)
                if not self.public_only:
                    env.pop('SENTRY_DSN', None)
                if session.cancel.is_set():
                    return
                self.set_status(session, 'starting', 'Preparing the selected floor…')
                private = self.prepare_floor(floor)
                human_mesh = None
                if human_cell is not None:
                    self.set_status(session, 'starting', 'Preparing the human mesh…')
                    self.run_command(session, [sys.executable, '-c',
                                               'from scripts.bringup import prepare_human; prepare_human()'],
                                     output, env, 'The pinned Survivor.glb could not be prepared.')
                    human_mesh = ROOT / 'frontend/public/models/Survivor.glb'
                prepare(session.run_dir, models, private, ignitions, 7,
                        human_cell=human_cell, human_mesh=human_mesh, viewer_human_pose=self.lightweight)
                if session.cancel.is_set():
                    return
                self.set_status(session, 'starting', 'Starting Gazebo and the robot cameras…')
                port = free_port()
                command = ['ros2', 'launch', 'rescuetwin_sim', 'bringup.launch.py',
                           f'run_dir:={session.run_dir}', f'model_dir:={models}',
                           f'policy_python:={python}', f'policy_port:={port}',
                           f'ros_domain_id:={80 + secrets.randbelow(20) if self.lightweight else 100 + secrets.randbelow(100)}',
                           f'gz_partition:=rescuetwin_{session.run_dir.name}']
                if private:
                    command.extend(['world:=private', f'floor_dir:={private}'])
                if self.headless:
                    command.append('headless:=true')
                if self.lightweight and not env.get('DISPLAY'):
                    command = ['xvfb-run', '-a', *command]
                process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=output,
                                           stderr=subprocess.STDOUT, start_new_session=True)
                deadline = time.monotonic() + 60
                ready = False
                interval = OBSERVATION_INTERVAL if self.lightweight else .25
                next_tick = time.monotonic() + interval
                while not session.cancel.wait(max(0., next_tick - time.monotonic())):
                    next_tick = time.monotonic() + interval
                    if process.poll() is not None:
                        raise SetupError('Gazebo closed.' if ready else 'Gazebo could not start.')
                    if not ready:
                        ready = policy_ready(session.run_dir, port)
                        if ready:
                            if self.lightweight:
                                session.view = WebView(session.run_dir, port, floor)
                                session.view.sample()
                            self.publish_client(session)
                            self.monitoring_log('RescueTwin simulator ready')
                        elif time.monotonic() > deadline:
                            raise SetupError('Localization, RGB-D, or thermal did not become ready.')
                    elif session.view is not None:
                        session.view.sample()
        except InterruptedError:
            pass
        except SetupError as error:
            phase, message = 'error', str(error)
            if self.sentry and not session.cancel.is_set():
                with self.sentry.new_scope() as scope:
                    if process is not None and process.returncode is not None:
                        scope.set_tag('simulator.exit_code', str(process.returncode))
                    self.sentry.capture_exception(error)
        except HumanMeshError as error:
            phase, message = 'error', str(error)
            if self.sentry and not session.cancel.is_set():
                self.sentry.capture_exception(error)
            with log.open('a') as output:
                traceback.print_exc(file=output)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
            phase, message = 'error', 'Setup failed. Check the selected floor, its assets, and the local log.'
            if self.sentry and not session.cancel.is_set():
                self.sentry.capture_exception()
            with log.open('a') as output:
                traceback.print_exc(file=output)
        finally:
            with self.lock:
                if session.phase == 'running':
                    session.phase, session.message = 'stopping', 'Stopping Gazebo…'
                self.clear_client()
            try:
                if process is not None:
                    stop_process(process)
            finally:
                with self.lock:
                    if session.cancel.is_set():
                        phase, message = 'idle', 'Gazebo stopped.'
                    elif phase == 'error':
                        message += f' Local log: {log}'
                    session.phase, session.message = phase, message


def policy_ready(run, port):
    try:
        client = json.loads((run / 'policy-client.json').read_text())
        url = f'http://127.0.0.1:{port}/policy/v1/runs/'
        if not client['url'].startswith(url):
            return False
        req = Request(client['url'] + '/observations', headers={'Authorization': 'Bearer ' + client['token']})
        with urlopen(req, timeout=.5) as response:
            obs = json.load(response)
        return (obs['localization_status'] == 'ready' and obs['rgbd']['status'] == 'ready'
                and obs['thermal']['status'] == 'ready')
    except (OSError, ValueError, KeyError):
        return False


def make_handler(launcher, frontend=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, data, content_type='application/json', status=200):
            if content_type == 'application/json':
                data = json.dumps(data).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy',
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def file(self, path, *, browser_ingest=None):
            content_type = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
            with path.open('rb') as source:
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(os.fstat(source.fileno()).st_size))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                policy = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
                if browser_ingest:
                    policy += f"; connect-src 'self' {browser_ingest}"
                self.send_header('Content-Security-Policy', policy)
                self.end_headers()
                shutil.copyfileobj(source, self.wfile)

        def stream(self, session):
            self.connection.settimeout(1.)
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            previous = None
            try:
                while launcher.live_session(session.view.id) is session:
                    snapshot = session.view.snapshot()
                    sequence = snapshot['sequence'] if snapshot else -1
                    if sequence != previous:
                        self.wfile.write(f'data: {json.dumps(snapshot)}\n\n'.encode())
                        self.wfile.flush()
                        previous = sequence
                    if session.cancel.wait(OBSERVATION_INTERVAL):
                        break
            except OSError:
                pass

        def viewer(self, path, query):
            match = re.fullmatch(r'/api/view/v1/runs/([a-f0-9]+)/(.+)', path)
            session = launcher.live_session(match[1]) if match else None
            if session:
                view, route = session.view, match[2]
                if route == 'scene':
                    return self.respond(view.scene)
                if route == 'human.glb' and view.scene['has_human']:
                    return self.file(view.human_mesh)
                if route == 'telemetry':
                    return self.stream(session)
                if route == 'rgbd':
                    result = view.camera(parse_qs(query).get('after', [''])[0])
                    if launcher.live_session(view.id) is session:
                        return self.respond(result)
                if route.startswith('assets/'):
                    asset = view.asset(unquote(route.removeprefix('assets/')))
                    if asset:
                        return self.file(asset)
            self.respond({'error': 'Viewer resource unavailable.'}, status=404)

        def allowed(self):
            return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

        def do_GET(self):
            if not self.allowed():
                self.respond({'error': 'Use the local setup URL.'}, status=403)
            elif frontend is not None and self.path.startswith('/api/view/'):
                url = urlsplit(self.path)
                self.viewer(url.path, url.query)
            elif frontend is not None and self.path == '/':
                self.file(frontend / 'index.html', browser_ingest=launcher.browser_ingest)
            elif frontend is not None and re.fullmatch(r'/assets/[\w.-]+', self.path):
                asset = frontend / self.path.removeprefix('/')
                if asset.is_file() and asset.resolve().parent == (frontend / 'assets').resolve():
                    self.file(asset)
                else:
                    self.respond({'error': 'Page not found.'}, status=404)
            elif self.path == '/':
                self.respond(Path(__file__).with_name('gazebo_setup.html').read_bytes(), 'text/html; charset=utf-8')
            elif frontend is None and self.path == '/setup.js':
                self.respond(Path(__file__).with_name('gazebo_setup.js').read_bytes(), 'text/javascript; charset=utf-8')
            elif self.path == '/api/floors':
                with launcher.request_span('GET /api/floors', self.headers):
                    self.respond(launcher.catalog())
            elif self.path == '/api/status':
                self.respond(launcher.status())
            elif frontend is not None and self.path == '/api/monitoring':
                self.respond(launcher.browser_monitoring)
            else:
                self.respond({'error': 'Page not found.'}, status=404)

        def do_POST(self):
            if (not self.allowed() or self.headers.get('Origin') != f'http://127.0.0.1:{self.server.server_port}'
                    or self.headers.get_content_type() != 'application/json'):
                self.respond({'error': 'Use the local setup screen.'}, status=403)
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 16_384:
                    raise SetupError('Invalid setup request.')
                payload = json.loads(self.rfile.read(length))
                if self.path not in ('/api/launch', '/api/stop'):
                    self.respond({'error': 'Page not found.'}, status=404)
                    return
                with launcher.request_span(f'POST {self.path}', self.headers):
                    try:
                        if self.path == '/api/launch':
                            launcher.start(payload)
                        else:
                            launcher.stop()
                    except (ValueError, SetupError) as error:
                        self.respond({'error': str(error)}, status=400)
                        return
            except (ValueError, SetupError) as error:
                self.respond({'error': str(error)}, status=400)
                return
            self.respond(launcher.status())

    return Handler


def prepare_frontend(state_dir, force=False):
    frontend = ROOT / 'frontend'
    stamp = state_dir / 'frontend.json'
    manifest = frontend / 'package-lock.json'
    sources = sorted((frontend / 'src').rglob('*'))
    inputs = [manifest, frontend / 'package.json', frontend / 'index.html', frontend / 'vite.config.ts',
              frontend / 'tsconfig.json', ROOT / 'scripts/gazebo_setup.js', *sources]
    lock = digest(manifest.read_bytes())
    fingerprint = digest(b''.join(path.read_bytes() for path in inputs if path.is_file()))
    output = frontend / 'dist'
    installed = load_settings(stamp)
    npm = shutil.which('npm')
    if not npm:
        raise SetupError('Install Node and npm to build the lightweight viewer.')
    local_lock = frontend / 'node_modules/.package-lock.json'
    if (force or installed.get('lock') != lock or not local_lock.is_file()
            or installed.get('modules') != digest(local_lock.read_bytes())):
        subprocess.run([npm, 'ci', '--no-audit', '--no-fund'], cwd=frontend, check=True)
    if force or installed.get('build') != fingerprint or not (output / 'index.html').is_file():
        subprocess.run([npm, 'run', 'build'], cwd=frontend, check=True)
    stamp.write_text(json.dumps(dict(lock=lock, build=fingerprint, modules=digest(local_lock.read_bytes()))))
    return output


def serve(launcher, *, no_browser=False, install=False, port=0):
    with (launcher.state_dir / 'setup.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError('This launcher is already open. Use its browser tab or stop it first.') from None
        launcher.clear_client()
        frontend = prepare_frontend(launcher.state_dir, install) if launcher.lightweight else None
        launcher.start_monitoring()
        with ThreadingHTTPServer(('127.0.0.1', port), make_handler(launcher, frontend)) as server:
            url = f'http://127.0.0.1:{server.server_port}'
            label = 'RescueTwin viewer' if launcher.lightweight else 'Gazebo setup'
            print(f'{label} is open at {url}. Press Ctrl+C to stop.', flush=True)
            if not no_browser:
                Thread(target=webbrowser.open, args=(url,), daemon=True).start()

            def terminate(*_):
                raise KeyboardInterrupt

            previous = signal.signal(signal.SIGTERM, terminate)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                signal.signal(signal.SIGTERM, previous)
                session = launcher.stop()
                if session and session.worker:
                    session.worker.join()
                if launcher.sentry:
                    launcher.sentry.flush(timeout=2)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--headless', action='store_true', help='Launch without Gazebo and RViz windows')
    parser.add_argument('--no-browser', action='store_true', help='Print the setup URL without opening it')
    args = parser.parse_args()
    if __package__:
        from .bringup import ensure_monitoring_python
    else:
        from bringup import ensure_monitoring_python
    ensure_monitoring_python()
    ros_data = ROOT / 'data/ros2_sim'
    bundle_root = Path(os.environ.get('RESCUETWIN_DATA', ROOT / 'data/prepared'))
    try:
        serve(Launcher(ros_data, bundle_root, args.headless), no_browser=args.no_browser)
    except (SetupError, OSError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
