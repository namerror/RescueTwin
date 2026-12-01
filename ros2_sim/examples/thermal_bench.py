"""Capture thermal frames and compare held-out camera measurements."""

import argparse
import base64
import json
import math
from pathlib import Path
import time

import numpy as np

from policy_client import Client
from rescuetwin.thermal import HEIGHT, MAX_K, MIN_K, SCALE_K, WIDTH, image_array


def save_capture(path, images, stamps, source):
    if not images:
        raise ValueError('No fresh thermal frames received')
    with path.open('xb') as output:
        np.savez_compressed(output, frames=np.stack(images), stamp_ns=stamps, source=source)


def simulation(args):
    client = Client.from_descriptor(args.client)
    images, stamps, ages = [], [], []
    first_clock = last_clock = None
    last_id = None
    start = time.monotonic()
    now = start
    while now - start < args.seconds:
        observation = client.request('/observations')
        clock = observation['stamp_ns']
        if clock is not None:
            if first_clock is None:
                first_clock, start = clock, time.monotonic()
            if last_clock is not None and clock < last_clock:
                raise ValueError('Simulator clock reset during capture')
            last_clock = clock
        if args.thermal:
            result = client.request('/thermal/latest')
            if result['status'] == 'ready' and result['frame']['frame_id'] != last_id:
                frame = result['frame']
                last_id = frame['frame_id']
                stamps.append(frame['stamp_ns'])
                if clock is not None:
                    ages.append(max(0, clock - frame['stamp_ns']) / 1e6)
                if args.output:
                    images.append(np.frombuffer(base64.b64decode(frame['image']), dtype='<u2')
                                  .reshape(HEIGHT, WIDTH))
        time.sleep(.025)
        now = time.monotonic()
    elapsed = (last_clock - first_clock) / 1e9 if last_clock is not None else 0.
    if elapsed <= 0:
        raise ValueError('Simulation time did not advance')
    if args.output:
        save_capture(args.output, images, stamps, 'gazebo')
    fresh = sum(first_clock < stamp <= last_clock for stamp in stamps)
    print(json.dumps(dict(real_time_factor=elapsed / (now - start),
                          fresh_hz_sim=fresh / elapsed if args.thermal else None,
                          frame_age_p95_ms=float(np.percentile(ages, 95)) if ages else None,
                          max_frame_gap_s=float(np.diff(stamps).max() / 1e9) if len(stamps) > 1 else None),
                     indent=2))


def hardware(args):
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image
    from rescuetwin.thermal_ros import IMAGE_TOPIC

    images, stamps = [], []

    def frame(message):
        stamp = message.header.stamp.sec * 10**9 + message.header.stamp.nanosec
        image = image_array(message, 'mono16', 'u2')
        if image.shape == (HEIGHT, WIDTH) and (not stamps or stamp > stamps[-1]):
            images.append(image.copy())
            stamps.append(stamp)

    rclpy.init()
    node = rclpy.create_node('rescuetwin_thermal_bench')
    try:
        node.create_subscription(Image, IMAGE_TOPIC, frame, qos_profile_sensor_data)
        until = time.monotonic() + args.seconds
        while rclpy.ok() and time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=.1)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
    save_capture(args.output, images, stamps, 'lepton_usb')


def load_capture(path, source):
    with np.load(path) as capture:
        frames, stamps = capture['frames'], capture['stamp_ns']
        if (str(capture['source']) != source or len(frames) < 3
                or frames.shape[1:] != (HEIGHT, WIDTH) or frames.dtype.kind != 'u'
                or frames.dtype.itemsize != 2 or stamps.shape != (len(frames),)
                or np.any(np.diff(stamps) <= 0)):
            raise ValueError(f'Invalid {source} capture at {path}')
    return frames * SCALE_K, np.diff(stamps) / 1e9


def region(frames, bounds):
    x, y, width, height = bounds
    if not (0 <= x < x + width <= WIDTH and 0 <= y < y + height <= HEIGHT):
        raise ValueError('ROI must be inside the camera image')
    return frames[:, y:y + height, x:x + width]


def fit(args):
    frames, gaps = load_capture(args.capture, 'lepton_usb')
    target = region(frames, args.roi)
    cadence = np.median(gaps)
    interruptions = gaps >= max(.25, 2.5 * cadence)
    markers = np.cumsum(gaps)[interruptions]
    period = float(np.median(np.diff(markers))) if len(markers) >= 2 else 0.
    gap = min(period, float(np.median(gaps[interruptions]) - cadence)) if period else 0.
    result = dict(bias_k=float(np.median(target)) - args.reference_k,
                  noise_k=float(np.median(np.std(target, axis=0))),
                  ffc_period_s=period, ffc_gap_s=gap)
    if args.edge_roi:
        edge = np.median(region(frames, args.edge_roi), axis=(0, 1))
        if edge.size < 6 or abs(edge[-1] - edge[0]) < 1:
            raise ValueError('The optical calibration ROI must straddle a vertical edge of at least 1 K')
        normalized = np.maximum.accumulate((edge - edge[0]) / (edge[-1] - edge[0]))
        left, right = np.interp([.1, .9], normalized, np.arange(edge.size))
        # Remove the width of an ideal sampled edge before fitting a Gaussian.
        blur = math.sqrt(max(0., (right - left)**2 - .8**2)) / 2.563
        if blur > 3:
            raise ValueError('Optical calibration produced an out-of-range blur. Check the edge ROI.')
        result['blur_px'] = blur
    with args.output.open('x') as output:
        json.dump(result, output, indent=2)
    print(json.dumps(dict(profile=result, candidate_interruptions=int(interruptions.sum())), indent=2))


def metrics(frames, gaps, target_roi, background_roi):
    target = region(frames, target_roi)
    background = region(frames, background_roi)
    noise = float(np.median(np.std(background, axis=0)))
    contrast = float(abs(np.median(target) - np.median(background)))
    return dict(contrast_k=contrast, temporal_noise_k=noise, resolved=contrast >= max(.3, 3 * noise),
                saturated_fraction=float(np.mean((target >= MAX_K - .01) | (target <= MIN_K + .01))),
                max_gap_s=float(gaps.max()), median_frame_rate_hz=float(1 / np.median(gaps)),
                gap_count=int(np.count_nonzero(gaps >= max(.25, 2.5 * np.median(gaps)))))


def compare(args):
    cases = json.loads(args.manifest.read_text())
    directory = args.manifest.parent
    indexed = {case['id']: case for case in cases}
    if len(indexed) != len(cases):
        raise ValueError('Duplicate bench case ID')
    results = {}
    for case in cases:
        pair = {}
        for source, key in [('lepton_usb', 'hardware'), ('gazebo', 'simulation')]:
            frames, gaps = load_capture(directory / case[key], source)
            target_roi, background_roi = case.get(f'{key}_rois', case.get('rois'))
            pair[key] = metrics(frames, gaps, target_roi, background_roi)
        results[case['id']] = dict(**pair, resolved_agrees=pair['hardware']['resolved'] ==
                                  pair['simulation']['resolved'])
        if 'expected_resolved' in case:
            results[case['id']]['matches_control'] = all(
                pair[key]['resolved'] == case['expected_resolved'] for key in ('hardware', 'simulation'))
    retention_checks = []
    smoke_levels = {'near': set(), 'far': set()}
    feature_series = {}
    for case in cases:
        result = results[case['id']]
        if 'feature_mm' in case:
            series = feature_series.setdefault(case['feature_series'], {'hardware': [], 'simulation': []})
            for key in series:
                if result[key]['resolved']:
                    series[key].append(case['feature_mm'])
        if 'clear_case' in case:
            clear_id = case['clear_case']
            reference = indexed[clear_id]
            if 'clear_case' in reference or any(
                    case.get(key) != reference.get(key) for key in ('target', 'view', 'warm_background')):
                raise ValueError('The clear-air reference must match the target, view, and background')
            clear = results[clear_id]
            visible, lwir = case['visible_transmission_per_m'], case['lwir_transmission_per_m']
            if not (0 < visible <= 1 and 0 < lwir < 1):
                raise ValueError('Smoke cases require measured visible and LWIR transmittances per metre')
            if case['target'] == 'person':
                smoke_levels[case['view']].add(lwir)
            if not all(clear[key]['resolved'] for key in ('hardware', 'simulation')):
                raise ValueError('Contrast retention needs a resolved clear-air reference')
            retention = {key: result[key]['contrast_k'] / clear[key]['contrast_k']
                         for key in ('hardware', 'simulation')}
            result['contrast_retention'] = retention
            result['retention_agrees'] = abs(retention['hardware'] - retention['simulation']) <= .10
            retention_checks.append(result['retention_agrees'])
    smallest_feature = {name: {key: min(widths, default=None) for key, widths in series.items()}
                        for name, series in feature_series.items()}
    controls = {case['target'] for case in cases if case.get('expected_resolved') is False}
    targets = {case['target'] for case in cases}
    covered = (all(len(levels) >= 2 for levels in smoke_levels.values())
               and {'empty', 'occluded'} <= controls and {'panel', 'saturated'} <= targets
               and any(case.get('warm_background') for case in cases) and bool(smallest_feature))
    passed = covered and all(retention_checks) and all(
        result['resolved_agrees'] and result.get('matches_control', True) for result in results.values())
    print(json.dumps(dict(held_out_checks_passed=passed, coverage_complete=covered, cases=results,
                          minimum_resolved_feature_mm=smallest_feature), indent=2))
    return 0 if passed else 1


def performance(args):
    baseline = json.loads(args.baseline.read_text())
    enabled = json.loads(args.enabled.read_text())
    retained = enabled['real_time_factor'] / baseline['real_time_factor']
    passed = retained >= .90 and enabled['fresh_hz_sim'] >= 7.2
    print(json.dumps(dict(performance_passed=passed, retained_real_time_factor=retained,
                          baseline=baseline, enabled=enabled), indent=2))
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    sim = commands.add_parser('simulation')
    sim.add_argument('--client', type=Path, required=True)
    sim.add_argument('--thermal', action='store_true')
    sim.add_argument('--output', type=Path)
    sim.add_argument('--seconds', type=float, default=30.)
    sim.set_defaults(run=simulation)
    usb = commands.add_parser('hardware')
    usb.add_argument('--output', type=Path, required=True)
    usb.add_argument('--seconds', type=float, default=30.)
    usb.set_defaults(run=hardware)
    calibration = commands.add_parser('fit')
    calibration.add_argument('--capture', type=Path, required=True)
    calibration.add_argument('--reference-k', type=float, required=True)
    calibration.add_argument('--roi', nargs=4, type=int, required=True)
    calibration.add_argument('--edge-roi', nargs=4, type=int)
    calibration.add_argument('--output', type=Path, required=True)
    calibration.set_defaults(run=fit)
    report = commands.add_parser('compare')
    report.add_argument('manifest', type=Path)
    report.set_defaults(run=compare)
    speed = commands.add_parser('performance')
    speed.add_argument('baseline', type=Path)
    speed.add_argument('enabled', type=Path)
    speed.set_defaults(run=performance)
    args = parser.parse_args()
    if hasattr(args, 'seconds') and (not math.isfinite(args.seconds) or args.seconds <= 0):
        parser.error('--seconds must be finite and positive')
    if args.run is simulation and args.output and not args.thermal:
        parser.error('--output requires --thermal')
    return args.run(args)


if __name__ == '__main__':
    raise SystemExit(main())
