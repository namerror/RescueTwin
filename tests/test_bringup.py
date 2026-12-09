"""Bringup decisions and process ownership, without network downloads."""
import hashlib
import json
from pathlib import Path
import sys
import pytest
from scripts import bringup as b


def test_dotenv_is_data_and_environment_wins(tmp_path):
    path = tmp_path/'.env'
    path.write_text('export RESCUETWIN_MODEL_ID="scene"\nKEY=from-file # comment\nVALUE=$(touch /tmp/do-not-run)\n')
    env = b.dotenv(path, {'KEY':'exported'})
    assert env['KEY']=='exported' and env['RESCUETWIN_MODEL_ID']=='scene'
    assert env['VALUE']=='$(touch /tmp/do-not-run)'
    path.write_text('not an assignment')
    with pytest.raises(ValueError, match='line 1'): b.dotenv(path,{})


def test_cached_package_requires_hashes_and_safe_paths(tmp_path):
    src=tmp_path/'source-assets'; src.mkdir()
    package=src/'matterpak-test'; package.mkdir(); (package/'mesh.obj').write_text('mesh')
    data={'model':tmp_path.name,'obj':'mesh.obj','extracted':[{'name':'mesh.obj','sha256':hashlib.sha256(b'mesh').hexdigest()}]}
    (src/'matterpak-status.json').write_text(json.dumps(data))
    assert b.cached_obj(tmp_path)==package/'mesh.obj'
    (package/'mesh.obj').write_text('corrupt')
    assert b.cached_obj(tmp_path) is None
    data['extracted'][0]['name']='../../escape.obj'
    (src/'matterpak-status.json').write_text(json.dumps(data))
    assert b.cached_obj(tmp_path) is None


def test_default_launch_uses_an_independent_headless_gazebo_session(tmp_path, monkeypatch):
    from scripts import gazebo_setup

    monkeypatch.setattr(b, 'ROOT', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['bringup', '--no-browser'])
    monkeypatch.delenv('RESCUETWIN_FRONTEND_PORT', raising=False)
    monkeypatch.delenv('RESCUETWIN_DATA', raising=False)
    calls = []
    monkeypatch.setattr(gazebo_setup, 'serve', lambda launch, **kwargs: calls.append((launch, kwargs)))
    b.main()
    (launch, opts), = calls
    assert launch.lightweight and launch.headless
    assert launch.state_dir == tmp_path / 'data/ros2_sim/lightweight'
    assert opts == dict(no_browser=True, install=False, port=0)


def test_first_scene_install_stamps_only_after_success(tmp_path, monkeypatch):
    monkeypatch.setattr(b, 'ROOT', tmp_path)
    monkeypatch.setattr(b, 'fingerprint', lambda: 'test-fingerprint')
    monkeypatch.setattr(b, 'environment_state', lambda *a: {'python': '3.12.3'})
    monkeypatch.setattr(b.shutil, 'which', lambda *a, **k: '/uv')
    monkeypatch.setattr(b.subprocess, 'check_output', lambda *a, **k: 'uv ' + b.UV_VERSION)
    calls = []
    monkeypatch.setattr(b, 'run', lambda args, env: calls.append(args))
    b.bootstrap({})
    assert len(calls) == 1 and '--locked' in calls[0] and calls[0][-2:] == ['--extra', 'scene']
    stamp = tmp_path / 'data/bringup/installed.json'
    assert stamp.is_file()
    stamp.unlink()

    def fail(*_):
        raise RuntimeError('failed install')

    monkeypatch.setattr(b, 'run', fail)
    with pytest.raises(RuntimeError, match='failed install'):
        b.bootstrap({})
    assert not stamp.exists()


def test_scene_failure_preserves_published_bundle(tmp_path,monkeypatch):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    from scripts import prepare_scene
    monkeypatch.setattr(b,'ROOT',tmp_path)
    dest=tmp_path/'data/prepared/m';bundle=dest/'bundle';bundle.mkdir(parents=True)
    manifest=bundle/'scene.json';manifest.write_text('previous bundle')
    kit=tmp_path/'data/costar-hackathon-kit'
    for name in ['commercial-properties.csv','data/commercial-property.jsonl','data/apartment-listing.jsonl','schemas/enums.json']:
        p=kit/name;p.parent.mkdir(parents=True,exist_ok=True);p.touch()
    monkeypatch.setattr(b,'check_bundle',lambda *args:(_ for _ in ()).throw(ValueError('bad')))
    monkeypatch.setattr(b,'cached_obj',lambda *args:tmp_path/'mesh.obj')
    monkeypatch.setattr(prepare_scene,'fetch',lambda *args:(_ for _ in ()).throw(ValueError('fetch failed')))
    with pytest.raises(ValueError,match='fetch failed'): b.prepare('m',{}, annotation={**json.loads((Path(__file__).resolve().parent/'fixtures/reviewed-scene.json').read_text()), 'model':'m'})
    assert manifest.read_text()=='previous bundle'


def test_missing_matterpak_attempts_fetch_and_preserves_bundle(tmp_path,monkeypatch):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    from scripts import scene_assets
    monkeypatch.setattr(b,'ROOT',tmp_path)
    dest=tmp_path/'data/prepared/m';bundle=dest/'bundle';bundle.mkdir(parents=True)
    (bundle/'scene.json').write_text('previous')
    kit=tmp_path/'data/costar-hackathon-kit'
    for name in ['commercial-properties.csv','data/commercial-property.jsonl','data/apartment-listing.jsonl','schemas/enums.json']:
        p=kit/name;p.parent.mkdir(parents=True,exist_ok=True);p.touch()
    monkeypatch.setattr(b,'check_bundle',lambda *args:(_ for _ in ()).throw(ValueError('bad')))
    monkeypatch.setattr(b,'cached_obj',lambda *args:None)
    calls=[]
    def fetch(model, root):
        calls.append(model)
        raise ValueError('No MatterPak download link; check credentials/access')
    monkeypatch.setattr(scene_assets,'fetch_matterpak',fetch)
    with pytest.raises(ValueError,match='credentials/access'):b.prepare('m',{}, annotation={**json.loads((Path(__file__).resolve().parent/'fixtures/reviewed-scene.json').read_text()), 'model':'m'})
    assert calls==['m'] and (bundle/'scene.json').read_text()=='previous'


def human_fixture(tmp_path, monkeypatch):
    import io
    payload = b'glTF-pinned-test-payload'
    monkeypatch.setattr(b, 'ROOT', tmp_path)
    monkeypatch.setattr(b, 'HUMAN_SHA256', hashlib.sha256(payload).hexdigest())
    calls = []
    def fetch(url, **kwargs):
        calls.append(url)
        return io.BytesIO(payload)
    monkeypatch.setattr(b.urllib.request, 'urlopen', fetch)
    return payload, calls


def test_human_download_and_offline_cache(tmp_path, monkeypatch):
    payload, calls = human_fixture(tmp_path, monkeypatch)
    target = b.prepare_human()
    assert target.read_bytes() == payload and calls == [b.HUMAN_URL]
    monkeypatch.setattr(b.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('Cache used network'))
    assert b.prepare_human() == target


def test_human_repairs_corrupt_cache(tmp_path, monkeypatch):
    payload, calls = human_fixture(tmp_path, monkeypatch)
    target = tmp_path/'frontend/public/models/Survivor.glb'
    target.parent.mkdir(parents=True)
    target.write_bytes(b'corrupt')
    assert b.prepare_human().read_bytes() == payload
    assert len(calls) == 1


@pytest.mark.parametrize('failure', ['checksum', 'interrupted', 'oversize'])
def test_human_failed_download_is_atomic(tmp_path, monkeypatch, failure):
    import io
    payload, _ = human_fixture(tmp_path, monkeypatch)
    target = tmp_path/'frontend/public/models/Survivor.glb'
    target.parent.mkdir(parents=True)
    target.write_bytes(b'previous')
    class Interrupted(io.BytesIO):
        def read(self, *args):
            raise OSError('interrupted')
    if failure == 'checksum':
        monkeypatch.setattr(b, 'HUMAN_SHA256', '0'*64)
    elif failure == 'oversize':
        monkeypatch.setattr(b, 'HUMAN_MAX_BYTES', 1)
    else:
        monkeypatch.setattr(b.urllib.request, 'urlopen', lambda *a, **k: Interrupted(payload))
    with pytest.raises(RuntimeError, match='rerun ./setup.sh'):
        b.prepare_human()
    assert target.read_bytes() == b'previous'
    assert not list(target.parent.glob('.survivor-*'))


def test_environment_state_skips_unnamed_distributions(monkeypatch):
    import contextlib
    import importlib.metadata as metadata
    import io
    from types import SimpleNamespace
    distributions = [
        SimpleNamespace(metadata={'Name': 'FastAPI'}, version='1.0'),
        SimpleNamespace(metadata={}, version='0.0'),
        SimpleNamespace(metadata={'Name': None}, version='0.0'),
        SimpleNamespace(metadata={'Name': ''}, version='0.0'),
    ]
    monkeypatch.setattr(metadata, 'distributions', lambda: distributions)
    def probe(args, **kwargs):
        # Execute the actual child-process probe, including its metadata access.
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(args[2], {})
        return output.getvalue()
    monkeypatch.setattr(b.subprocess, 'check_output', probe)
    state = b.environment_state(sys.executable, {})
    assert state == {'python': sys.version.split()[0], 'packages': {'fastapi': '1.0'}}
