import base64
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import numpy as np
import pytest

from rescuetwin.policy_runtime import Runtime
from rescuetwin.thermal import HEIGHT, WIDTH, ThermalModel


def image(value, stamp_ns, thermal=True):
    shape, encoding, dtype = ((HEIGHT, WIDTH), 'mono16', '<u2') if thermal else (
        (240, 320), '32FC1', '<f4')
    pixels = np.full(shape, value, dtype=dtype)
    header = SimpleNamespace(stamp=SimpleNamespace(sec=stamp_ns // 10**9,
                                                   nanosec=stamp_ns % 10**9))
    return SimpleNamespace(
        width=shape[1], height=shape[0], encoding=encoding, step=pixels.strides[0],
        is_bigendian=False, data=pixels.tobytes(), header=header)


def test_thermal_only_attenuates_smoke_in_front_of_the_visible_surface():
    profile = {'noise_k': 0}
    clear = ThermalModel(dict(profile=profile, transmission_per_m=1.), 7)
    smoky = ThermalModel(dict(profile=profile, transmission_per_m=.25), 7)
    pose = (1.55, 1.5, 0.)
    target = image(31315, 0)
    baseline = clear.render(target, None, None, 0)
    np.testing.assert_array_equal(smoky.render(target, image(.8, 0, False), pose, 0), baseline)
    through_smoke = smoky.render(target, image(2., 0, False), pose, 0)
    assert 29315 < through_smoke[60, 80] < baseline[60, 80]
    assert clear.render(image(45315, 0), None, None, 0).max() == 41315
    assert not smoky.smoke_distance(np.ones((HEIGHT, WIDTH)), (1.55, 1.5, np.pi)).any()


def test_thermal_runtime_requires_matching_time_and_drops_stale_and_old_epoch_images(monkeypatch):
    import rescuetwin.policy_runtime as policy_runtime

    wall = [10.]
    monkeypatch.setattr(policy_runtime.time, 'monotonic', lambda: wall[0])
    service = Runtime(dict(
        map=dict(frame='map', origin=[0., 0.], width=20, height=12, resolution=.25, blocked=[]),
        exit_cell=[1, 1], ignitions=[], seed=7,
        thermal_fixture=dict(enabled=True, transmission_per_m=.5, profile={'noise_k': 0})))
    assert service.thermal_status() == 'missing'
    capture = 1_000_000_000
    service.observe_clock(capture)
    service.pose, service.pose_ns = (1.55, 1.5, 0.), capture
    assert service.thermal_camera('image', image(30715, capture)) is None
    assert service.thermal_camera('depth', image(2., capture + 1, False)) is None
    pixels = service.thermal_camera('depth', image(2., capture, False))
    assert service.thermal_status() == 'ready'
    frame = service.thermal_frame
    assert frame['frame_id'] == f'0:{capture}'
    assert frame['scale_k'] == .01 and frame['source'] == 'gazebo_thermal_provisional'
    np.testing.assert_array_equal(np.frombuffer(base64.b64decode(frame['image']), '<u2'), pixels.ravel())
    assert service.thermal_camera('image', image(30715, capture)) is None
    wall[0] += .6
    assert service.thermal_status() == 'stale'
    service.observe_clock(0)
    assert service.thermal_status() == 'missing'
    assert service.thermal_camera('image', image(30715, capture)) is None
    assert not service.thermal_pending


def test_shutter_gap_timing_and_invalid_profile():
    model = ThermalModel(dict(transmission_per_m=1., profile={'ffc_period_s': 30, 'ffc_gap_s': .5}), 7)
    assert not model.in_shutter_gap(0.)
    assert model.in_shutter_gap(30.25)
    assert not model.in_shutter_gap(30.5)
    with pytest.raises(ValueError, match='Invalid thermal bench sensor profile'):
        ThermalModel(dict(transmission_per_m=1., profile={'ffc_gap_s': .5}), 7)


def test_thermal_policy_route_requires_auth_and_hides_stale_payload():
    service = Runtime(dict(
        map=dict(frame='map', origin=[0., 0.], width=20, height=12, resolution=.25, blocked=[]),
        exit_cell=[1, 1], ignitions=[], seed=7,
        thermal_fixture=dict(enabled=True, transmission_per_m=1.)))
    client = TestClient(service.app())
    root = '/policy/v1/runs/' + service.run_id
    headers = {'Authorization': 'Bearer ' + service.token}
    assert client.get(root + '/thermal/latest').status_code == 401
    assert client.get(root + '/thermal/latest', headers=headers).json() == {'status': 'missing', 'frame': None}
    service.observe_clock(1_000_000_000)
    service.thermal_camera('image', image(30715, 1_000_000_000))
    result = client.get(root + '/thermal/latest', headers=headers).json()
    assert result['status'] == 'ready'
    assert set(result['frame']) == {
        'width', 'height', 'stamp_ns', 'frame_id', 'frame', 'intrinsics', 'source',
        'scale_k', 'quantity', 'encoding', 'image',
    }
    observation = client.get(root + '/observations', headers=headers).json()
    assert observation['thermal']['frame_id'] == result['frame']['frame_id']
    service.observe_clock(1_500_000_000)
    assert client.get(root + '/thermal/latest', headers=headers).json() == {'status': 'stale', 'frame': None}


def test_bench_scores_two_levels_and_rejects_a_low_contrast_mismatch(tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'ros2_sim/examples'))
    from thermal_bench import compare, save_capture

    def capture(name, source, contrast):
        frame = np.full((HEIGHT, WIDTH), 30000, dtype='<u2')
        frame[:10, :10] += contrast
        save_capture(tmp_path / name, [frame] * 3, [0, 125_000_000, 250_000_000], source)

    cases = []
    for index, contrast in enumerate((1000, 800, 600, 0)):
        hardware, simulation = f'hardware{index}.npz', f'simulation{index}.npz'
        capture(hardware, 'lepton_usb', contrast)
        capture(simulation, 'gazebo', contrast)
        cases.append(dict(id=str(index), hardware=hardware, simulation=simulation,
                          target='person', view='near', rois=[[0, 0, 10, 10], [10, 0, 10, 10]]))
    for index, trans in enumerate((.8, .6), start=1):
        cases[index].update(clear_case='0', visible_transmission_per_m=trans / 2,
                            lwir_transmission_per_m=trans)
    cases[3].update(target='occluded', expected_resolved=False)
    cases.extend([
        cases[0] | dict(id='far-clear', view='far'),
        cases[1] | dict(id='far-smoke-light', view='far', clear_case='far-clear'),
        cases[2] | dict(id='far-smoke-heavy', view='far', clear_case='far-clear'),
        cases[3] | dict(id='empty', target='empty'),
        cases[0] | dict(id='panel', target='panel'),
        cases[0] | dict(id='saturated', target='saturated'),
        cases[0] | dict(id='warm', warm_background=True),
        cases[0] | dict(id='bar', target='bars', feature_mm=40, feature_series='near-bars'),
    ])
    manifest = tmp_path / 'cases.json'
    manifest.write_text(json.dumps(cases))
    assert compare(SimpleNamespace(manifest=manifest)) == 0
    assert json.loads(capsys.readouterr().out)['held_out_checks_passed']
    capture('mismatch.npz', 'gazebo', 200)
    cases[2]['simulation'] = 'mismatch.npz'
    manifest.write_text(json.dumps(cases))
    assert compare(SimpleNamespace(manifest=manifest)) == 1
    assert not json.loads(capsys.readouterr().out)['cases']['2']['retention_agrees']
