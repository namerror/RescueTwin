"""Bake the prototype's pinned survivor into a static Gazebo mesh."""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


# Microsoft Rocketbox Male_Adult_04. See frontend/public/models/ATTRIBUTION.md.
SOURCE_SHA256 = 'ebe6b1596256f314d1356cfc2f42d28203b5bf1864d0bf139845cb9d13ee6500'
BAKE_VERSION = 2
HUMAN_HEIGHT_M = 1.72
HUMAN_HALF_EXTENTS_M = (.31, .17)


class HumanMeshError(ValueError):
    pass


def valid_glb(path):
    try:
        with path.open('rb') as model:
            header = model.read(12)
            size = os.fstat(model.fileno()).st_size
            return size > 20 and header == struct.pack('<4sII', b'glTF', 2, size)
    except FileNotFoundError:
        return False


def bake(source, output):
    blender = shutil.which(os.environ.get('BLENDER_BIN', 'blender'))
    if blender is None:
        raise HumanMeshError('Install Blender or set BLENDER_BIN to prepare the prototype human mesh.')
    try:
        subprocess.run(
            [blender, '--background', '--factory-startup', '-noaudio', '--python-exit-code', '1',
             '--python', str(Path(__file__).resolve()), '--', str(source.resolve()), str(output.resolve())],
            check=True, capture_output=True, text=True, timeout=120,
        )
    except subprocess.CalledProcessError as error:
        error.add_note('\n'.join(filter(None, (error.stdout, error.stderr))))
        raise HumanMeshError('Blender could not bake the prototype human mesh. '
                             'Check the Blender output in the local log.') from error
    except subprocess.TimeoutExpired as error:
        raise HumanMeshError('Blender timed out while baking the prototype human mesh.') from error


def prepare_human_mesh(source, cache_dir):
    try:
        source_bytes = source.read_bytes()
    except OSError as error:
        raise HumanMeshError('Supply the prototype’s checksum-verified Survivor.glb.') from error
    if hashlib.sha256(source_bytes).hexdigest() != SOURCE_SHA256:
        raise HumanMeshError('The source mesh must be the prototype’s checksum-verified Survivor.glb.')

    cache = cache_dir / f'survivor-v{BAKE_VERSION}-{SOURCE_SHA256}.glb'
    if valid_glb(cache):
        return cache
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache_dir) as tmp:
        verified_source = Path(tmp) / 'Survivor.glb'
        verified_source.write_bytes(source_bytes)
        baked = Path(tmp) / 'survivor-static.glb'
        bake(verified_source, baked)
        if not valid_glb(baked):
            raise HumanMeshError('Blender did not produce a complete static survivor GLB.')
        baked.replace(cache)
    return cache


def convert_in_blender(source, output):
    import bpy
    from mathutils import Matrix, Vector

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=source)
    # The source GLB defaults to fully metallic. Skin, clothing, and hair are dielectric.
    for material in bpy.data.materials:
        if material.node_tree:
            for node in material.node_tree.nodes:
                if node.type == 'BSDF_PRINCIPLED':
                    node.inputs['Metallic'].default_value = 0

    depsgraph = bpy.context.evaluated_depsgraph_get()
    meshes = []
    for obj in bpy.context.scene.objects:
        if obj.type == 'MESH':
            evaluated = obj.evaluated_get(depsgraph)
            mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True,
                                                  depsgraph=depsgraph)
            mesh.transform(evaluated.matrix_world)
            meshes.append(mesh)

    points = [vertex.co.copy() for mesh in meshes for vertex in mesh.vertices]
    if not points:
        raise ValueError('The prototype survivor has no mesh vertices.')
    low = Vector(min(point[axis] for point in points) for axis in range(3))
    high = Vector(max(point[axis] for point in points) for axis in range(3))
    scale = HUMAN_HEIGHT_M / (high.z - low.z)
    if any((high[axis] - low[axis]) * scale / 2 > radius
           for axis, radius in enumerate(HUMAN_HALF_EXTENTS_M)):
        raise ValueError('The baked survivor exceeds the Gazebo placement footprint.')

    ground = Vector(((low.x + high.x) / 2, (low.y + high.y) / 2, low.z))
    normalize = Matrix.Scale(scale, 4) @ Matrix.Translation(-ground)
    bpy.ops.object.select_all(action='DESELECT')
    for mesh in meshes:
        mesh.transform(normalize)
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(filepath=output, export_format='GLB', use_selection=True,
                              export_yup=True, export_animations=False)


if __name__ == '__main__':
    convert_in_blender(*sys.argv[sys.argv.index('--') + 1:])
