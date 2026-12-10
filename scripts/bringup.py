"""One-time bootstrap and foreground service supervisor. Standard library only."""
from __future__ import annotations
import argparse
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

try:
    from . import scene_sharing as sharing
except ImportError:
    import scene_sharing as sharing

ROOT = Path(__file__).resolve().parents[1]
UV_VERSION = '0.11.25'
EXTRAS = ['scene']


# Microsoft Rocketbox Male_Adult_04, web conversion; see public/models/ATTRIBUTION.md.
HUMAN_REVISION = 'fc1398c2f8ba600c3676a5277684ed4f3e2731d7'
HUMAN_URL = f'https://raw.githubusercontent.com/927tanmay/react-ai-voice-avatar/{HUMAN_REVISION}/assets/avatars/aarav.glb'
HUMAN_SHA256 = 'ebe6b1596256f314d1356cfc2f42d28203b5bf1864d0bf139845cb9d13ee6500'
HUMAN_MAX_BYTES = 16 * 1024 * 1024


def prepare_human():
    """Fetch the pinned, self-contained GLB atomically; warm starts work offline."""
    target = ROOT/'frontend/public/models/Survivor.glb'
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == HUMAN_SHA256:
        print('Using verified cached survivor mesh.', flush=True)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    print('Fetching realistic survivor mesh from GitHub.', flush=True)
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.survivor-', suffix='.tmp', delete=False) as output:
            pending = Path(output.name)
            digest = hashlib.sha256()
            size = 0
            with urllib.request.urlopen(HUMAN_URL, timeout=60) as response:
                while chunk := response.read(65536):
                    size += len(chunk)
                    if size > HUMAN_MAX_BYTES:
                        raise ValueError('Survivor mesh exceeds download size limit')
                    digest.update(chunk)
                    output.write(chunk)
        if digest.hexdigest() != HUMAN_SHA256:
            raise ValueError('Survivor mesh checksum mismatch')
        pending.replace(target)
        return target
    except (OSError, ValueError) as exc:
        raise RuntimeError('Survivor mesh preparation failed. Check GitHub access and rerun ./setup.sh; '
                           'an offline machine needs the pinned Survivor.glb described in frontend/public/models/ATTRIBUTION.md.') from exc
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def dotenv(path, inherited):
    env = {}
    if path.exists():
        for number, line in enumerate(path.read_text().splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'): continue
            if line.startswith('export '): line = line[7:].lstrip()
            key, sep, value = line.partition('=')
            if not sep or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', key.strip()):
                raise ValueError(f'Invalid .env assignment at line {number}')
            value = value.strip()
            if value.startswith(('"', "'")):
                if len(value) < 2 or value[-1] != value[0]:
                    raise ValueError(f'Invalid .env quoting at line {number}')
                value = value[1:-1]
            else: value = value.split(' #', 1)[0].rstrip()
            env[key.strip()] = value
    env.update(inherited)
    return env


def run(args, env, cwd=ROOT):
    result = subprocess.run([str(a) for a in args], cwd=cwd, env=env)
    if result.returncode: raise RuntimeError(f'{Path(str(args[0])).name} command failed (exit {result.returncode})')


def fingerprint():
    h = hashlib.sha256()
    for name in ['uv.lock', 'pyproject.toml', '.python-version', 'scripts/bringup.py']:
        h.update((ROOT/name).read_bytes())
    h.update((UV_VERSION+','.join(EXTRAS)).encode())
    return h.hexdigest()


def environment_state(python, env):
    code = "import sys,json,importlib.metadata as m; print(json.dumps({'python':sys.version.split()[0], 'packages':{name.lower():d.version for d in m.distributions() if (name := d.metadata.get('Name'))}}))"
    return json.loads(subprocess.check_output([str(python), '-c', code], env=env, text=True))


def bootstrap(env, force=False):
    state = ROOT/'data/bringup'; state.mkdir(parents=True, exist_ok=True)
    stamp = state/'installed.json'
    python = ROOT/'.venv/bin/python'
    expected = fingerprint()
    if stamp.exists() and not force:
        try: installed = json.loads(stamp.read_text())
        except ValueError: raise ValueError('Installation marker is damaged. Run ./setup.sh --install.') from None
        if (installed.get('fingerprint') == expected and python.is_file()
                and installed.get('python_environment') == environment_state(python, env)):
            return python
    uv = shutil.which('uv', path=env.get('PATH'))
    if uv and subprocess.check_output([uv, '--version'], text=True).split()[1] != UV_VERSION: uv = None
    if not uv:
        base = ROOT/'.bootstrap-venv'
        run([sys.executable, '-m', 'venv', base], env)
        run([base/'bin/python', '-m', 'pip', 'install', f'uv=={UV_VERSION}'], env)
        uv = str(base/'bin/uv')
    print('Installing locked dependencies (first use or --install).', flush=True)
    run([uv, 'sync', '--locked', '--inexact', '--python', '3.12.3', *[x for extra in EXTRAS for x in ('--extra', extra)]], env)
    pending = stamp.with_suffix('.next')
    pending.write_text(json.dumps({'fingerprint':expected, 'python_environment':environment_state(python, env)}))
    pending.replace(stamp)
    return python


def check_bundle(bundle, model):
    from rescuetwin.scenes import load_bundle
    scene = load_bundle(bundle)
    mesh = scene.meta.get('mesh') or {}
    if scene.source != 'sponsor-source' or scene.meta['frame']['model'] != model or not mesh.get('textured') or not mesh.get('validation', {}).get('passed'):
        raise ValueError('Bundle must be a validated textured source scene for the requested model')
    assets = scene.meta.get('assets') or {}
    if mesh['file'] not in assets or not mesh.get('materials') or any(n not in assets for n in mesh['materials']):
        raise ValueError('Bundle mesh/material asset declarations are incomplete')
    for name, info in assets.items():
        path = (bundle/name).resolve()
        if Path(name).name != name or not path.is_relative_to(bundle.resolve()) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != info['sha256']:
            raise ValueError('Bundle asset missing or hash mismatch; rebuilding required')
    return scene.id


def cached_obj(root):
    status = root/'source-assets/matterpak-status.json'
    if not status.exists(): return None
    try:
        data = json.loads(status.read_text())
        if data.get('model') != root.name: return None
        for directory in sorted((root/'source-assets').glob('matterpak-*')):
            if not directory.is_dir(): continue
            if all((directory/item['name']).resolve().is_relative_to(directory.resolve()) and (directory/item['name']).is_file() and hashlib.sha256((directory/item['name']).read_bytes()).hexdigest() == item['sha256'] for item in data['extracted']):
                obj = (directory/data['obj']).resolve()
                if obj.is_relative_to(directory.resolve()) and obj.is_file(): return obj
    except (ValueError, KeyError, OSError): pass
    return None


def prepare(model, env, annotation=None):
    if __package__:
        from .prepare_scene import fetch, build
        from .scene_assets import fetch_matterpak, import_package
    else:
        from prepare_scene import fetch, build
        from scene_assets import fetch_matterpak, import_package
    root = ROOT/'data/prepared'; dest = root/model; bundle = dest/'bundle'
    recipe = annotation
    if recipe is None:
        try: recipe = sharing.local_annotation(ROOT, model)
        except (ValueError, OSError): pass
    try:
        sid = check_bundle(bundle, model)
        manifest = json.loads((bundle/'scene.json').read_text())
        if recipe is not None and manifest.get('annotation_sha256') != sharing.digest(recipe):
            raise ValueError('Annotation changed or cache recipe unknown; rebuilding required')
        print(f'Using validated cached textured scene {model}.', flush=True)
        return sid
    except (ValueError, KeyError, OSError): pass
    if recipe is None:
        raise ValueError(f'{model}: reviewed annotations are required')
    sharing.annotation(recipe, model)
    kit = ROOT/'data/costar-hackathon-kit'
    if recipe.get('residential_listing_id'):
        required = ['residential-listings.csv', 'data/residential-listings.jsonl',
                    'data/residential-listing-features.jsonl', 'schemas/enums.json']
    else:
        required = ['commercial-properties.csv', 'data/commercial-property.jsonl',
                    'data/apartment-listing.jsonl', 'schemas/enums.json']
    if any(not (kit/p).is_file() for p in required):
        raise ValueError('Place the sponsor CoStar kit at data/costar-hackathon-kit before preparing this scene.')
    obj = cached_obj(dest)
    if obj is None:
        print(f'Fetching MatterPak for {model} (credentials required).', flush=True)
        fetch_matterpak(model, root)
        obj = cached_obj(dest)
        if obj is None: raise ValueError('Downloaded MatterPak failed cache validation')
    # Build/import away from the live bundle. Failed reconciliation cannot replace it.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp); work = stage/model; work.mkdir()
        source = dest/'source'
        if source.exists(): shutil.copytree(source, work/'source')
        complete = False
        try:
            data = json.loads((work/'source/source.json').read_text())
            plans = data['assets']['floorplans']
            complete = all((work/'source'/p['file']).is_file() for p in plans) and bool(plans)
        except (OSError, KeyError, ValueError): pass
        if not complete: fetch(model, stage, None)
        recipe_file = work/'annotation.json'
        sharing.write_json(recipe_file, recipe)
        build(model, stage, recipe_file, kit)
        import_package(model, obj, stage, annotation_path=recipe_file)
        manifest = json.loads((work/'bundle/scene.json').read_text())
        manifest['annotation_sha256'] = sharing.digest(recipe)
        manifest['annotation'] = recipe
        sharing.write_json(work/'bundle/scene.json', manifest)
        sid = check_bundle(work/'bundle', model)
        bundle.mkdir(parents=True, exist_ok=True)
        # Hash-named source assets never overwrite files used by the previous manifest.
        manifest = json.loads((work/'bundle/scene.json').read_text())
        for name in manifest['assets']:
            target = bundle/name
            if target.exists() and target.read_bytes() == (work/'bundle'/name).read_bytes(): continue
            pending = bundle/(name+'.next'); shutil.copyfile(work/'bundle'/name, pending); pending.replace(target)
        shutil.copyfile(work/'bundle/scene.before-source.json', bundle/'scene.before-source.json')
        for name in ['source-mesh-validation.json']:
            shutil.copyfile(work/name, dest/name)
        shutil.copytree(work/'source', source, dirs_exist_ok=True)
        pending = bundle/'scene.json.next'; shutil.copyfile(work/'bundle/scene.json', pending); pending.replace(bundle/'scene.json')
        return sid


def import_scenes(manifest, env):
    sharing.validate(manifest)
    ready, failed = {}, []
    for entry in manifest['scenes']:
        model = entry['model']
        try:
            ready[model] = prepare(model, env, annotation=entry['annotation'])
            print(f'{model}: ready', flush=True)
        except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError, SystemExit) as exc:
            # Upstream download/build helpers historically use SystemExit for errors.
            failed.append(model)
            print(f'{model}: preparation failed ({type(exc).__name__}); check source access, kit and annotations, then retry.', file=sys.stderr)
    print(f"Scene import: {len(ready)} ready, {len(failed)} failed.", flush=True)
    if failed:
        raise ValueError('Scene import incomplete; services not started. Retry the same manifest. Failed: '+', '.join(failed))
    return ready[manifest['default_model']]


def port(value):
    number = int(value)
    if not 1 <= number <= 65535: raise ValueError('Ports must be between 1 and 65535')
    return number


def ensure_monitoring_python():
    if (os.environ.get('RESCUETWIN_SENTRY_PUBLIC_ONLY') == '1' and os.environ.get('SENTRY_DSN')
            and find_spec('sentry_sdk') is None):
        python = bootstrap(os.environ)
        os.execve(python, [str(python), *sys.argv], os.environ)


def main():
    parser = argparse.ArgumentParser(
        description='Open the lightweight Gazebo viewer or prepare local scene bundles.',
        epilog='Use ./setup.sh --gazebo for the Gazebo and RViz developer workflow.')
    parser.add_argument('--install', action='store_true', help='Reinstall viewer build dependencies')
    parser.add_argument('--no-browser', action='store_true', help='Print the local URL without opening it')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--export-scenes', type=Path, metavar='MANIFEST', help='Export prepared scene annotations')
    mode.add_argument('--import-scenes', type=Path, metavar='MANIFEST', help='Prepare shared scenes, then open the viewer')
    parser.add_argument('--runtime', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.chdir(ROOT)
    env = dotenv(ROOT / '.env', os.environ)
    os.environ.update(env)
    model = env.get('RESCUETWIN_MODEL_ID', '')
    if args.export_scenes:
        manifest = sharing.export(ROOT, args.export_scenes.resolve(), model)
        print(f"Exported {len(manifest['scenes'])} scenes to {args.export_scenes}.", flush=True)
        return
    if args.import_scenes:
        manifest = sharing.validate(json.loads(args.import_scenes.read_text()))
        if not args.runtime:
            python = bootstrap(env, args.install)
            os.execve(python, [str(python), str(Path(__file__).resolve()), *sys.argv[1:], '--runtime'], env)
        sys.path.insert(0, str(ROOT))
        import_scenes(manifest, env)
        model = manifest['default_model']

    if __package__:
        from .gazebo_setup import Launcher, serve
    else:
        from gazebo_setup import Launcher, serve
    ros_data = ROOT / 'data/ros2_sim'
    bundles = ROOT / 'data/prepared' if args.import_scenes else Path(env.get('RESCUETWIN_DATA', ROOT / 'data/prepared'))
    ensure_monitoring_python()
    launcher = Launcher(ros_data, bundles, headless=True, lightweight=True, selected_model=model)
    if launcher.settings.get('_selected') and not args.import_scenes:
        launcher.selected_model = None
    port_value = env.get('RESCUETWIN_FRONTEND_PORT')
    serve(launcher, no_browser=args.no_browser, install=args.install,
          port=port(port_value) if port_value else 0)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f'Bringup failed: {exc}', file=sys.stderr)
        sys.exit(1)
