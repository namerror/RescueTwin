"""The local browser receives only a run-scoped projection of policy data."""

import base64
import json
import struct
from threading import Thread, current_thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from scripts import gazebo_setup as setup
from scripts import web_view


def frame():
    return dict(frame_id='test-frame', stamp_ns=100_000_000, source='gazebo_geometric_rgbd',
                width=320, height=240,
                rgb=base64.b64encode(bytes([9, 8, 7]) * 320 * 240).decode(),
                depth=base64.b64encode(struct.pack('<4f', 1.25, 8., float('inf'), -1.) * 80 * 240).decode())


def test_preview_preserves_pair_and_invalid_depth():
    result = web_view.preview(frame(), 2)
    assert (result['width'], result['height'], result['sim_ms'], result['id']) == (160, 120, 100, '2:test-frame')
    assert base64.b64decode(result['rgb'])[:6] == bytes([9, 8, 7, 9, 8, 7])
    assert struct.unpack_from('<4H', base64.b64decode(result['depth_mm'])) == (1250, 0, 1250, 0)


@pytest.mark.parametrize('public_only', [False, True])
def test_browser_monitoring_config_and_public_floor_gate(tmp_path, monkeypatch, public_only):
    monkeypatch.setenv('RESCUETWIN_SENTRY_PUBLIC_ONLY', '1' if public_only else '0')
    monkeypatch.delenv('SENTRY_DSN', raising=False)
    monkeypatch.setenv('VITE_SENTRY_DSN', 'https://public-key@ingest.example.test/123')
    bundle = tmp_path / 'prepared' / 'private-model' / 'bundle'
    bundle.mkdir(parents=True)
    (bundle / 'scene.json').write_text(json.dumps(setup.public_floor()))
    launcher = setup.Launcher(tmp_path / 'ros', tmp_path / 'prepared', lightweight=True)
    launcher.start_monitoring()
    catalog = launcher.catalog()
    assert len(catalog['floors']) == (1 if public_only else 2)
    assert bool(launcher.browser_monitoring) == public_only
    assert launcher.browser_ingest == ('https://ingest.example.test' if public_only else None)
    if public_only:
        with pytest.raises(setup.SetupError, match='Choose a floor'):
            launcher.start({'floor': 'private-model'})


@pytest.fixture
def live(tmp_path):
    launcher = setup.Launcher(tmp_path / 'ros', tmp_path / 'prepared', True, lightweight=True)
    floor = setup.Floor('public', 'Two rooms', setup.public_floor(), setup.PUBLIC_SPAWN)
    run_dir = launcher.state_dir / 'runs' / 'abcd'
    run_dir.mkdir(parents=True)
    token = 'synthetic-secret'
    (run_dir / 'policy-client.json').write_text(json.dumps(dict(
        url='http://127.0.0.1:8091/policy/v1/runs/abc123', token=token)))
    view = web_view.WebView(run_dir, 8091, floor)
    launcher.session = setup.Session(run_dir, phase='running', worker=current_thread(), view=view)
    return launcher, view


def test_samples_drop_private_fields_and_clear_across_clock_reset(live, monkeypatch):
    _, view = live
    obs = dict(stamp_ns=100_000_000, localization_status='ready', pose=dict(x=1., y=2., yaw=.3),
               hazard=dict(heat=.1, smoke=.2, stamp_ns=90_000_000),
               truth=['not browser data'], token='synthetic-secret')
    requests = []

    def upstream(route):
        requests.append(route)
        return obs if route == '/observations' else dict(status='ready', frame=frame())

    monkeypatch.setattr(view, 'request', upstream)
    view.sample()
    assert view.snapshot() == dict(run_id='abcd', sequence=1, epoch=0, status='ready', sim_ms=100,
                                   pose=obs['pose'], hazard=dict(heat=.1, smoke=.2, sim_ms=90), human_pose=None)
    preview = view.camera('')['frame']
    assert view.camera(preview['id']) == dict(status='ready', frame=None)
    assert requests.count('/frames/latest') == 1

    obs.update(stamp_ns=0, localization_status='unavailable')
    view.sample()
    assert view.snapshot()['epoch'] == 1 and view.snapshot()['pose'] is None
    assert view.camera(preview['id'])['frame']['epoch'] == 1

    def disconnected(_):
        raise TimeoutError

    monkeypatch.setattr(view, 'request', disconnected)
    view.sample()
    assert view.snapshot()['status'] == 'disconnected'
    assert view.camera('')['status'] == 'stale'


def test_viewer_human_pose_updates_and_clears_without_policy_data(live, monkeypatch):
    _, view = live
    pose = dict(x=3.375, y=2.375, z=0.0, rotation=[0, 0, 0, 1])
    monkeypatch.setattr(view, 'request', lambda endpoint: dict(
        stamp_ns=100_000_000, localization_status='unavailable', pose=None, hazard=None,
        human_pose={'x': -1}))
    view.human_pose_file.write_text(json.dumps(pose))
    view.sample()
    assert view.snapshot()['human_pose'] is None

    view.scene['has_human'] = True
    view.sample()
    assert view.snapshot()['human_pose'] == pose
    pose.update(x=2.9, y=1.5, z=.2, rotation=[0, 0, .7071, .7071])
    view.human_pose_file.write_text(json.dumps(pose))
    view.sample()
    assert view.snapshot()['human_pose'] == pose
    assert view.snapshot()['pose'] is None

    view.human_pose_file.write_text('null')
    view.sample()
    assert view.snapshot()['human_pose'] is None

    view.human_pose_file.write_text(json.dumps(pose))
    monkeypatch.setattr(web_view.time, 'time', lambda: view.human_pose_file.stat().st_mtime + 2)
    view.sample()
    assert view.snapshot()['human_pose'] is None


def test_viewer_routes_are_scoped_to_lightweight_run(live, tmp_path, monkeypatch):
    launcher, view = live
    engineer = setup.Launcher(launcher.ros_data, launcher.bundle_root)
    assert not engineer.live_session(view.id)
    assert engineer.client_path != launcher.client_path
    assert engineer.settings_path != launcher.settings_path
    monkeypatch.setattr(view, 'request', lambda _: dict(stamp_ns=0, localization_status='unavailable',
                                                       pose=None, hazard=None))
    view.sample()
    frontend = tmp_path / 'frontend'
    frontend.mkdir()
    (frontend / 'index.html').write_text('Viewer')
    with setup.ThreadingHTTPServer(('127.0.0.1', 0), setup.make_handler(launcher, frontend)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        run = url + '/api/view/v1/runs/abcd'
        try:
            with urlopen(run + '/scene', timeout=2) as result:
                scene = json.load(result)
            assert scene['name'] == 'Two rooms' and scene['mesh'] is None
            with urlopen(run + '/telemetry', timeout=2) as result:
                packet = json.loads(result.readline().removeprefix(b'data: '))
                assert packet['run_id'] == 'abcd' and packet['pose'] is None
                assert 'token' not in packet and 'synthetic-secret' not in json.dumps(packet)
            with pytest.raises(HTTPError) as wrong_run:
                urlopen(run.replace('abcd', 'abc0') + '/scene', timeout=2)
            assert wrong_run.value.code == 404
            launcher.stop()
            with pytest.raises(HTTPError) as stopped:
                urlopen(run + '/scene', timeout=2)
            assert stopped.value.code == 404
        finally:
            server.shutdown()
            thread.join(2)


def test_only_declared_run_assets_resolve(live, tmp_path):
    _, view = live
    view.scan = tmp_path / 'scan'
    view.scan.mkdir()
    asset = view.scan / 'wall.obj'
    asset.touch()
    outside = tmp_path / 'outside.obj'
    outside.touch()
    (view.scan / 'link.obj').symlink_to(outside)
    view.assets = {'wall.obj', 'link.obj', '../outside.obj'}
    assert view.asset('wall.obj') == asset
    assert view.asset('link.obj') is None
    assert view.asset('../outside.obj') is None
    assert view.asset('undocumented.obj') is None
