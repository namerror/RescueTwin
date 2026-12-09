"""Offline checks for the operator assets generated alongside a policy world."""

import hashlib
import json
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

import pytest


MESH_URI = "world/model[@name='scan_floor']/link/visual/geometry/mesh/uri"
BAKED_GLB = struct.pack('<4sIIII', b'glTF', 2, 24, 4, 0x4E4F534A) + b'{}  '


@pytest.fixture
def prepare(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import prepare_policy_run

    monkeypatch.setattr(prepare_policy_run, 'instrument_robot', lambda _, target, **kw: target.mkdir(parents=True))
    return prepare_policy_run.prepare


def test_prepared_ignition_matches_grid_and_has_local_textures(tmp_path, prepare):
    run = tmp_path / 'hazard'
    prepare(run, None, None, [[13, 6]], 17)
    config = json.loads((run / 'policy.json').read_text())
    assert config['hazard_visuals'] == {'version': 1, 'ceiling_m': 2.4}
    assert config['seed'] == 17 and config['ignitions'] == [[13, 6]]
    assert config['thermal_camera'] == {'enabled': True, 'transmission_per_m': 1.}
    world = ET.parse(run / 'world.sdf')
    emitters = world.findall("world/model[@name='rescuetwin_hazard_effects']/link/particle_emitter")
    active = [emitter for emitter in emitters if emitter.findtext('emitting') == 'true']
    assert len(emitters) == 56
    assert {emitter.attrib['name'] for emitter in active} == {'flame_0', 'core_0'}
    assert all(emitter.findtext('pose').split()[:2] == ['3.375', '1.625'] for emitter in active)
    assert all((run / emitter.findtext('material/pbr/metal/albedo_map')).is_file()
               for emitter in emitters)
    assert world.find(MESH_URI) is None
    assert not (run / 'scan_render').exists()


@pytest.fixture
def private_floor(tmp_path, prepare):
    from prepare_policy_run import PUBLIC_SPAWN, public_floor

    floor = tmp_path / 'floor'
    scan = floor / 'scan'
    scan.mkdir(parents=True)
    (scan / 'wall.mtl').write_text('newmtl paint\nmap_Kd wall.png\n')
    (scan / 'wall.png').write_bytes(b'synthetic texture link target')
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    scene = public_floor()
    scene['mesh']['file'] = 'wall.obj'
    scene['assets'] = {name: {} for name in ('wall.obj', 'wall.mtl', 'wall.png')}
    (bundle / 'scene.json').write_text(json.dumps(scene))
    (floor / 'source.json').write_text(json.dumps({'bundle': str(bundle), 'spawn_xy_yaw': PUBLIC_SPAWN}))
    return floor


@pytest.mark.parametrize('ignitions', [[], [[13, 6]]])
def test_private_run_adds_normals_to_local_render_copy(tmp_path, prepare, private_floor, ignitions):
    floor = private_floor
    source = floor / 'scan/wall.obj'
    geometry = ('mtllib wall.mtl\ng panel\nv 0 0 0\nv 0 1 0\nv 0 1 1\nv 0 0 1\n'
                'vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nusemtl paint\n')
    original = (geometry + 'f 1/1 2/2 3/3 4/4\nvn 0 1 0\n'
                'f -1/4 3/3/-1 2/2 # mixed\nvn -1 0 0\n'
                'f 1/1 1/1 1/1\nf 1/1/1 2/2/1 3/3/2\n')
    source.write_text(original)
    run = tmp_path / 'policy'
    prepare(run, None, floor, ignitions, 17)
    world = ET.parse(run / 'world.sdf')
    assert world.findtext(MESH_URI) == 'scan_render/wall.obj'
    assert world.findtext("world/plugin[@name='gz::sim::systems::Sensors']/render_engine") == 'ogre2'
    assert (run / 'scan').resolve() == (floor / 'scan').resolve()
    render = run / 'scan_render'
    assert (render / 'wall.obj').read_text() == (
        'vn 0 1 0\nvn -1 0 0\n' + geometry +
        'vn 1 0 0\nf 1/1/3 2/2/3 3/3/3 4/4/3\n'
        'vn -1 0 0\nf -1/4/4 3/3/1 2/2/4 # mixed\n'
        'vn 0 0 1\nf 1/1/5 1/1/5 1/1/5\nf 1/1/1 2/2/1 3/3/2\n')
    assert all((render / name).resolve() == (floor / 'scan' / name).resolve()
               for name in ('wall.mtl', 'wall.png'))
    assert source.read_text() == original


def test_private_run_reuses_mesh_with_complete_normals(tmp_path, prepare, private_floor):
    original = ('mtllib wall.mtl\nv 0 0 0\nv 0 1 0\nv 0 0 1\nvt 0 0\nvt 1 0\nvt 0 1\n'
                'vn 1 0 0\nusemtl paint\nf 1/1/-1 2/2/-1 3/3/-1\n')
    (private_floor / 'scan/wall.obj').write_text(original)
    run = tmp_path / 'policy'
    prepare(run, None, private_floor, [], 17)
    assert ET.parse(run / 'world.sdf').findtext(MESH_URI) == 'scan/wall.obj'
    assert (run / 'scan/wall.obj').read_text() == original
    assert not (run / 'scan_render').exists()


@pytest.mark.parametrize('use_private', [False, True])
@pytest.mark.parametrize('viewer_human_pose', [False, True])
def test_stationary_human_uses_local_mesh_and_temperature(
    tmp_path, prepare, private_floor, use_private, viewer_human_pose, monkeypatch,
):
    import human_mesh

    source = tmp_path / 'Survivor.glb'
    source.write_bytes(b'synthetic source asset')
    monkeypatch.setattr(human_mesh, 'SOURCE_SHA256', hashlib.sha256(source.read_bytes()).hexdigest())
    monkeypatch.setattr(human_mesh, 'bake', lambda _, target: target.write_bytes(BAKED_GLB))
    floor = private_floor if use_private else None
    expected = (3.375, 2.375)
    if floor:
        scene_path = tmp_path / 'bundle/scene.json'
        scene = json.loads(scene_path.read_text())
        scene['grid']['origin'] = [-.5, -.5]
        scene_path.write_text(json.dumps(scene))
        (floor / 'scan/wall.obj').write_text('v 0 0 0\n')
        expected = (2.875, 1.875)

    run = tmp_path / 'person'
    empty = tmp_path / 'empty'
    prepare(run, None, floor, [], 7, human_cell=[13, 9], human_mesh=source,
            viewer_human_pose=viewer_human_pose)
    prepare(empty, None, floor, [], 7, viewer_human_pose=viewer_human_pose)
    world = ET.parse(run / 'world.sdf')
    empty_world = ET.parse(empty / 'world.sdf')
    human = world.find("world/model[@name='search_human']")
    assert human.findtext('static') == 'true'
    assert tuple(map(float, human.findtext('pose').split())) == (*expected, 0, 0, 0, 0)
    assert human.find('link/collision') is None
    assert float(human.findtext('link/visual/plugin/temperature')) == 305.15
    assert human.findtext('link/visual/geometry/mesh/uri') == 'human/survivor-static.glb'
    assert (run / 'human/survivor-static.glb').read_bytes() == BAKED_GLB
    assert empty_world.find("world/model[@name='search_human']") is None
    exporter = "world/plugin[@name='rescuetwin::ViewerHumanPose']"
    assert empty_world.find(exporter) is None
    assert world.findtext(exporter + '/output') == (
        str(run / 'viewer-human-pose.json') if viewer_human_pose else None)
    camera = 'world/gui/plugin[@filename="MinimalScene"]/camera_pose'
    assert (world.findtext(camera) == empty_world.findtext(camera)) is use_private
    assert world.findtext('world/include/pose') == empty_world.findtext('world/include/pose')
    assert (run / 'policy.json').read_bytes() == (empty / 'policy.json').read_bytes()


def test_wrong_human_asset_does_not_publish_run(tmp_path, prepare):
    mesh = tmp_path / 'other.glb'
    mesh.write_bytes(b'wrong asset')
    run = tmp_path / 'person'
    with pytest.raises(ValueError, match='Survivor.glb'):
        prepare(run, None, None, [], 7, human_cell=[13, 9], human_mesh=mesh)
    assert not run.exists()


def test_cache_reuses_complete_bake_and_rebuilds_truncated_file(tmp_path, prepare, monkeypatch):
    import human_mesh
    from scripts.bringup import HUMAN_SHA256

    assert human_mesh.SOURCE_SHA256 == HUMAN_SHA256
    source = tmp_path / 'Survivor.glb'
    source.write_bytes(b'pinned test source')
    monkeypatch.setattr(human_mesh, 'SOURCE_SHA256', hashlib.sha256(source.read_bytes()).hexdigest())
    calls = []

    def bake(verified, output):
        calls.append(verified.read_bytes())
        output.write_bytes(BAKED_GLB)

    monkeypatch.setattr(human_mesh, 'bake', bake)
    cache_dir = tmp_path / 'cache'
    cached = human_mesh.prepare_human_mesh(source, cache_dir)
    assert human_mesh.prepare_human_mesh(source, cache_dir) == cached
    assert calls == [b'pinned test source']
    cached.write_bytes(BAKED_GLB[:-2])
    assert human_mesh.prepare_human_mesh(source, cache_dir).read_bytes() == BAKED_GLB
    assert len(calls) == 2


@pytest.mark.parametrize('ignitions', [[[0, 0]], [[6, 6]], [[1, 1]], [[13, 6], [13, 6]]])
def test_invalid_ignition_leaves_output_path_unused(tmp_path, prepare, ignitions):
    run = tmp_path / 'invalid'
    with pytest.raises(ValueError, match='[Ii]gnition'):
        prepare(run, None, None, ignitions, 7)
    assert not run.exists()


def test_thermal_fixture_is_public_and_independent_of_camera_enablement(tmp_path, prepare):
    thermal = dict(enabled=True, target='occluded', view='far', warm_background=True,
                   transmission_per_m=.8, profile={})
    enabled, baseline = tmp_path / 'enabled', tmp_path / 'baseline'
    prepare(enabled, None, None, [], 7, thermal=thermal)
    prepare(baseline, None, None, [], 7, thermal=thermal | {'enabled': False})
    assert (baseline / 'world.sdf').read_bytes() == (enabled / 'world.sdf').read_bytes()
    world = ET.parse(enabled / 'world.sdf')
    assert float(world.findtext("world/model/link/visual[@name='screen']/plugin/temperature")) == 307.15
    assert world.findtext('world/include/pose').split()[:2] == ['.85', '1.5']
    config = json.loads((enabled / 'policy.json').read_text())
    assert 'hazard_visuals' not in config and config['thermal_fixture'] == thermal
    with pytest.raises(ValueError, match='without fire particles'):
        prepare(tmp_path / 'mixed', None, None, [[13, 6]], 7, thermal=thermal)


def test_default_fire_run_instruments_both_cameras(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    from prepare_policy_run import prepare

    model = tmp_path / 'models/turtlebot3_burger'
    model.mkdir(parents=True)
    (model / 'model.config').write_text('<model/>')
    (model / 'model.sdf').write_text('''
    <sdf version="1.8"><model name="turtlebot3_burger">
      <link name="base_link"/><link name="base_scan"/>
      <plugin name="gz::sim::systems::DiffDrive"><topic>/cmd_vel</topic></plugin>
    </model></sdf>''')
    for disabled in (False, True):
        run = tmp_path / f'disabled-{disabled}'
        prepare(run, model.parent, None, [[13, 6]], 7, thermal_disabled=disabled)
        sensors = ET.parse(run / 'models/turtlebot3_burger/model.sdf').findall('model/link/sensor')
        assert [sensor.get('type') for sensor in sensors] == (
            ['rgbd_camera'] if disabled else ['rgbd_camera', 'thermal'])
        config = json.loads((run / 'policy.json').read_text())
        assert config['thermal_camera']['enabled'] is not disabled
        assert 'thermal_fixture' not in config
