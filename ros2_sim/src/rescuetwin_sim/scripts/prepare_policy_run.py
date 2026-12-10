#!/usr/bin/env python3
"""Create a Gazebo policy run from the public test floor or a prepared local floor."""
from argparse import ArgumentParser
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import tempfile
import xml.etree.ElementTree as ET

from prepare_world import build_world, element, validate_floor, write_mesh_with_normals
from hazard_particles import add_emitters, write_assets
from human_mesh import HUMAN_HALF_EXTENTS_M, prepare_human_mesh


PUBLIC_SPAWN = (1.55, 1.5, 0.)
DEMO_IGNITION = (13, 6)
HUMAN_SEARCH_CELL = (13, 9)
HUMAN_MESH_URI = 'human/survivor-static.glb'
HUMAN_TEMPERATURE_K = 305.15
THERMAL_TARGETS = ('person', 'panel', 'empty', 'occluded', 'saturated', 'bars')


def public_floor():
    width, height = 20, 12
    blocked = [[x, y] for y in range(height) for x in range(width)
               if x in (0, width - 1) or y in (0, height - 1)
               or (x == 9 and y not in (5, 6))]
    return dict(name='Public two-room floor', schema='rescuetwin.scene/1', checks={'passed': True},
                 frame={'units': 'm', 'up': '+z'},
                 mesh=dict(format='obj', textured=True, validation={'passed': True},
                           file='unused.obj', transform=[[1, 0, 0, 0], [0, 1, 0, 0],
                                                         [0, 0, 1, 0], [0, 0, 0, 1]]),
                 grid=dict(width=width, height=height, origin=[0., 0.], resolution=.25),
                 blocked={'wall': blocked}, exits=[{'cell': [1, 1]}])


def synthetic():
    scene = public_floor()
    world = build_world(scene, PUBLIC_SPAWN)
    structure = world.find('world/model/link')
    structure.remove(structure.find('visual'))
    for collision in structure.findall('collision'):
        name = collision.attrib['name']
        visual = element(structure, 'visual', name=f'visual_{name}')
        visual.extend(deepcopy(list(collision)))
        material = element(visual, 'material')
        rgb = (.30, .36, .41) if name == 'floor' else (.64, .77, .72)
        element(material, 'ambient', (*rgb, 1))
        element(material, 'diffuse', (*rgb, 1))
        if name != 'floor':
            # Extend rendered walls above the camera while keeping the same planar footprint.
            pose = visual.find('pose').text.split()
            size = visual.find('geometry/box/size').text.split()
            pose[2], size[2] = '1.2', '2.4'
            visual.find('pose').text = ' '.join(pose)
            visual.find('geometry/box/size').text = ' '.join(size)
    return scene, world


def add_thermal_sensor(link):
    sensor = element(link, 'sensor', name='policy_thermal', type='thermal')
    element(sensor, 'pose', (.075, 0, .19, 0, 0, 0))
    element(sensor, 'topic', '/rescuetwin/thermal')
    element(sensor, 'always_on', 'true')
    element(sensor, 'update_rate', '8')
    camera = element(sensor, 'camera')
    element(camera, 'horizontal_fov', (math.radians(57),))
    image = element(camera, 'image')
    element(image, 'width', '160')
    element(image, 'height', '120')
    element(image, 'format', 'L16')
    clip = element(camera, 'clip')
    element(clip, 'near', '.08')
    element(clip, 'far', '8')
    plugin = element(sensor, 'plugin', filename='gz-sim-thermal-sensor-system',
                     name='gz::sim::systems::ThermalSensor')
    element(plugin, 'resolution', '.01')


def add_thermal_fixture(world, target, warm_background):
    background = 307.15 if warm_background else 293.15
    atmosphere = element(world, 'atmosphere', type='adiabatic')
    element(atmosphere, 'temperature', '293.15')
    element(atmosphere, 'temperature_gradient', '0')
    model = element(world, 'model', name='bench_targets')
    element(model, 'static', 'true')
    link = element(model, 'link', name='targets')

    def surface(name, position, size, kelvin):
        visual = element(link, 'visual', name=name)
        element(visual, 'pose', (*position, 0, 0, 0))
        element(element(element(visual, 'geometry'), 'box'), 'size', size)
        element(element(visual, 'material'), 'diffuse', (.35, .38, .39, 1))
        plugin = element(visual, 'plugin', filename='gz-sim-thermal-system',
                         name='gz::sim::systems::Thermal')
        element(plugin, 'temperature', (kelvin,))

    surface('background', (4.1, 1.5, .7), (.04, 1.2, 1.4), background)
    if target in ('person', 'occluded'):
        surface('torso', (3.45, 1.5, .38), (.16, .32, .44), 305.15)
        surface('head', (3.45, 1.5, .69), (.14, .16, .18), 308.15)
        for index, y in enumerate((1.42, 1.58)):
            surface(f'leg_{index}', (3.45, y, .08), (.13, .12, .16), 303.15)
        if target == 'occluded':
            surface('screen', (2.5, 1.5, .7), (.04, .48, 1.4), background)
    elif target in ('panel', 'saturated'):
        kelvin = 453.15 if target == 'saturated' else 343.15
        surface('panel', (3.45, 1.5, .35), (.06, .28, .30), kelvin)
    elif target == 'bars':
        for index, (y, width) in enumerate(((1.32, .01), (1.40, .02), (1.50, .04), (1.65, .08))):
            surface(f'bar_{index}', (3.45, y, .34), (.03, width, .30), 305.15)


def instrument_robot(models, target, thermal=False):
    target.mkdir(parents=True)
    source = models / 'turtlebot3_burger/model.sdf'
    tree = ET.parse(source)
    model = tree.find('model')
    link = model.find("link[@name='base_link']")
    scan = model.find("link[@name='base_scan']")
    for sensor in scan.findall('sensor'):
        scan.remove(sensor)
    drive = model.find("plugin[@name='gz::sim::systems::DiffDrive']")
    drive.find('topic').text = '/rescuetwin/guarded_velocity'
    element(drive, 'min_linear_acceleration', '-0.5')
    element(drive, 'max_angular_acceleration', '3.0')
    element(drive, 'min_angular_acceleration', '-3.0')
    localization = element(model, 'plugin', filename='gz-sim-odometry-publisher-system',
                           name='gz::sim::systems::OdometryPublisher')
    element(localization, 'odom_frame', 'map')
    element(localization, 'odom_topic', '/rescuetwin/internal_pose')
    element(localization, 'odom_publish_frequency', '30')
    sensor = element(link, 'sensor', name='policy_rgbd', type='rgbd_camera')
    element(sensor, 'pose', (.075, 0, .19, 0, 0, 0))
    element(sensor, 'topic', '/rescuetwin/rgbd')
    element(sensor, 'always_on', 'true')
    element(sensor, 'update_rate', '8')
    camera = element(sensor, 'camera')
    element(camera, 'horizontal_fov', '1.047')
    image = element(camera, 'image')
    element(image, 'width', '320')
    element(image, 'height', '240')
    clip = element(camera, 'clip')
    element(clip, 'near', '.08')
    element(clip, 'far', '8')
    if thermal:
        add_thermal_sensor(link)
    tree.write(target / 'model.sdf')
    (target / 'model.config').write_bytes((source.parent / 'model.config').read_bytes())


def validate_ignitions(scene, blocked, spawn_cell, ignitions):
    grid = scene['grid']
    exits = {tuple(exit['cell']) for exit in scene['exits']}
    if not isinstance(ignitions, list) or len(ignitions) > 20:
        raise ValueError('Use at most 20 ignition cells')
    used = set()
    for point in ignitions:
        if (not isinstance(point, (tuple, list)) or len(point) != 2
                or any(type(value) is not int for value in point)):
            raise ValueError('Ignitions need integer column and row coordinates')
        x, y = point
        cell = (x, y)
        if not (0 <= x < grid['width'] and 0 <= y < grid['height']) or cell in blocked:
            raise ValueError(f'Ignition {cell} must be on a free map cell')
        if cell == spawn_cell or cell in exits:
            raise ValueError(f'Ignition {cell} must keep the robot spawn and egress clear')
        if cell in used:
            raise ValueError(f'Duplicate ignition {cell}')
        used.add(cell)


def validate_human_cell(scene, blocked, spawn_cell, cell):
    if cell is None:
        return
    if (not isinstance(cell, (tuple, list)) or len(cell) != 2
            or any(type(value) is not int for value in cell)):
        raise ValueError('Human placement needs integer column and row coordinates')

    grid = scene['grid']
    if not all(0 <= index < grid[axis] for index, axis in zip(cell, ('width', 'height'))):
        raise ValueError('Choose a human placement on the floor map')
    # Grid coordinates are relative to the origin and the mesh faces along -Y.
    footprint = []
    for index, radius in zip(cell, HUMAN_HALF_EXTENTS_M):
        radius_cells = radius / grid['resolution']
        footprint.append(range(math.floor(index + .5 - radius_cells),
                               math.ceil(index + .5 + radius_cells)))
    reserved = {spawn_cell} | {tuple(exit['cell']) for exit in scene['exits']}
    for x in footprint[0]:
        for y in footprint[1]:
            if not (0 <= x < grid['width'] and 0 <= y < grid['height']) or (x, y) in blocked:
                raise ValueError('Choose an open area where the human fits without overlapping walls')
            if (x, y) in reserved:
                raise ValueError('Keep the robot spawn and exits clear of the human')


def add_human(world, grid, cell, *, public_floor_view):
    center = tuple(origin + (index + .5) * grid['resolution']
                   for origin, index in zip(grid['origin'], cell))
    model = element(world, 'model', name='search_human')
    element(model, 'static', 'true')
    element(model, 'pose', (*center, 0, 0, 0, 0))
    link = element(model, 'link', name='body')
    visual = element(link, 'visual', name='human_mesh')
    # The baked GLB is grounded and centered in metres. Rotate from Y-up to Z-up.
    element(visual, 'pose', (0, 0, 0, math.pi / 2, 0, 0))
    mesh = element(element(visual, 'geometry'), 'mesh')
    element(mesh, 'uri', HUMAN_MESH_URI)
    plugin = element(visual, 'plugin', filename='gz-sim-thermal-system',
                     name='gz::sim::systems::Thermal')
    element(plugin, 'temperature', (HUMAN_TEMPERATURE_K,))
    if public_floor_view:
        # Look from within the same room. The robot cameras retain their own mounts.
        x, y = center
        direction = 1 if y >= 1.5 else -1
        camera_pose = (x, y - direction * 1.2, 1.35, 0,
                       math.atan2(.49, 1.2), direction * math.pi / 2)
        world.find('gui/plugin[@filename="MinimalScene"]/camera_pose').text = ' '.join(map(str, camera_pose))


def prepare(output, models, floor, ignitions, seed, *, thermal=None, thermal_disabled=False,
            human_cell=None, human_mesh=None, viewer_human_pose=False):
    if output.exists():
        raise ValueError('choose a fresh output directory')
    if thermal and (floor is not None or ignitions):
        raise ValueError('The thermal bench uses the public floor and geometric RGB-D without fire particles')
    if thermal and human_cell is not None:
        raise ValueError('The thermal bench uses only its controlled targets')
    if (human_cell is None) != (human_mesh is None):
        raise ValueError('Provide both the human cell and the prototype’s Survivor.glb mesh')
    if floor is None:
        scene, tree = synthetic()
        spawn = PUBLIC_SPAWN
        if thermal and thermal['view'] == 'far':
            spawn = (.85, 1.5, 0.)
            tree.find('world/include/pose').text = '.85 1.5 .01 0 0 0'
    else:
        provenance = json.loads((floor / 'source.json').read_text())
        bundle = Path(provenance['bundle'])
        scene = json.loads((bundle / 'scene.json').read_text())
        # Generate map and physics from the same input rather than relying on a stale SDF.
        spawn = provenance['spawn_xy_yaw']
        tree = build_world(scene, spawn)
    world = tree.find('world')
    sensor_system = element(world, 'plugin', filename='gz-sim-sensors-system',
                            name='gz::sim::systems::Sensors')
    element(sensor_system, 'render_engine', 'ogre2')
    grid = scene['grid']
    _, blocked, spawn_cell = validate_floor(scene, spawn)
    validate_ignitions(scene, blocked, spawn_cell, ignitions)
    validate_human_cell(scene, blocked, spawn_cell, human_cell)
    if human_cell is not None:
        add_human(world, grid, human_cell, public_floor_view=floor is None)
        if viewer_human_pose:
            plugin = element(world, 'plugin', filename='libviewer_human_pose.so',
                             name='rescuetwin::ViewerHumanPose')
            element(plugin, 'output', str(output.resolve() / 'viewer-human-pose.json'))
    config = dict(
        map=dict(width=grid['width'], height=grid['height'], resolution=grid['resolution'],
                 origin=grid['origin'], blocked=sorted(blocked), frame='map'),
        exit_cell=scene['exits'][0]['cell'], spawn_cell=spawn_cell, seed=seed, ignitions=ignitions)
    if thermal:
        add_thermal_fixture(world, thermal['target'], thermal['warm_background'])
        config['thermal_fixture'] = thermal
    else:
        config['thermal_camera'] = dict(enabled=not thermal_disabled, transmission_per_m=1.)
    if ignitions:
        add_emitters(world, grid, ignitions)
        height = scene['mesh'].get('wall_height')
        ceiling = height if isinstance(height, (int, float)) and 1.5 <= height <= 6 else 2.4
        config['hazard_visuals'] = dict(version=1, ceiling_m=ceiling)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / 'run'
        robot_dir = staged / 'models/turtlebot3_burger'
        thermal_enabled = thermal['enabled'] if thermal else not thermal_disabled
        instrument_robot(models, robot_dir, thermal=thermal_enabled)
        if human_cell is not None:
            target = staged / HUMAN_MESH_URI
            target.parent.mkdir()
            cached = prepare_human_mesh(human_mesh, output.parent / '.human-cache')
            shutil.copyfile(cached, target)
        if floor is not None:
            source_scan = (floor / 'scan').resolve()
            (staged / 'scan').symlink_to(source_scan, target_is_directory=True)
            mesh_file = scene['mesh']['file']
            render_scan = staged / 'scan_render'
            if write_mesh_with_normals(source_scan / mesh_file, render_scan / mesh_file):
                for name in scene['assets']:
                    if name != mesh_file:
                        (render_scan / name).symlink_to(source_scan / name)
                world.find("model[@name='scan_floor']/link/visual/geometry/mesh/uri").text = (
                    f'scan_render/{mesh_file}')
        if ignitions:
            write_assets(staged / 'hazard_textures')
        ET.indent(tree)
        tree.write(staged / 'world.sdf')
        (staged / 'policy.json').write_text(json.dumps(config))
        staged.rename(output)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--model-dir', required=True, type=Path)
    parser.add_argument('--floor', type=Path, help='Prepared local floor. Omit for the synthetic fixture.')
    parser.add_argument('--ignition', nargs=2, type=int, action='append', default=[])
    parser.add_argument('--human-cell', nargs=2, type=int, metavar=('COL', 'ROW'),
                        help='Place a stationary person on this floor cell.')
    parser.add_argument('--human-mesh', type=Path, help='Path to the prototype’s pinned Survivor.glb.')
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--thermal-fixture', choices=THERMAL_TARGETS)
    parser.add_argument('--thermal-view', choices=('near', 'far'), default='near')
    parser.add_argument('--thermal-warm-background', action='store_true')
    parser.add_argument('--thermal-disabled', action='store_true', help='Prepare the run without thermal rendering.')
    parser.add_argument('--lwir-transmission-per-m', type=float, default=1.)
    parser.add_argument('--thermal-profile', type=Path, help='JSON calibration output from the thermal bench.')
    args = parser.parse_args()
    thermal = None
    if args.thermal_fixture:
        if not 0 < args.lwir_transmission_per_m <= 1:
            parser.error('--lwir-transmission-per-m must be in (0, 1]')
        profile = json.loads(args.thermal_profile.read_text()) if args.thermal_profile else {}
        thermal = dict(target=args.thermal_fixture, view=args.thermal_view,
                       warm_background=args.thermal_warm_background, enabled=not args.thermal_disabled,
                       transmission_per_m=args.lwir_transmission_per_m, profile=profile)
    elif (args.thermal_view != 'near' or args.thermal_warm_background
          or args.lwir_transmission_per_m != 1. or args.thermal_profile):
        parser.error('Thermal options require --thermal-fixture')
    try:
        prepare(args.output, args.model_dir, args.floor, args.ignition, args.seed,
                thermal=thermal, thermal_disabled=args.thermal_disabled,
                human_cell=args.human_cell, human_mesh=args.human_mesh)
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
