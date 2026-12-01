"""Publish FLIR Lepton 3.5 / PureThermal 3 radiometric frames on a bench ROS graph."""

import argparse
import json
from pathlib import Path
import subprocess

import numpy as np

from .thermal import HEIGHT, WIDTH
from .thermal_ros import thermal_publisher


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', required=True, help='Explicit V4L2 camera path, such as /dev/video2')
    parser.add_argument('--calibration', required=True, type=Path, help='ROS camera calibration JSON with k and d arrays')
    args = parser.parse_args()
    calibration = json.loads(args.calibration.read_text())
    if len(calibration['k']) != 9 or len(calibration['d']) != 5:
        parser.error('Expected a 3×3 intrinsic matrix and five plumb-bob coefficients')

    import rclpy

    rclpy.init()
    node = rclpy.create_node('rescuetwin_thermal_usb')
    publish = thermal_publisher(node, calibration['k'], calibration['d'])
    # PureThermal must already be configured for radiometric Y16, high gain and 0.01 K TLinear.
    command = ['ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'video4linux2',
               '-input_format', 'gray16le', '-video_size', f'{WIDTH}x{HEIGHT}',
               '-i', args.device, '-map', '0:v:0', '-c:v', 'copy', '-f', 'rawvideo', 'pipe:1']
    previous = None
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE) as camera:
            try:
                while rclpy.ok():
                    frame = camera.stdout.read(WIDTH * HEIGHT * 2)
                    stamp = node.get_clock().now().to_msg()
                    if len(frame) != WIDTH * HEIGHT * 2:
                        raise RuntimeError('Thermal stream ended. Verify the device and radiometric Y16 output.')
                    if frame == previous:
                        continue  # Suppress held USB frames without advancing the capture stamp.
                    previous = frame
                    counts = np.frombuffer(frame, dtype='<u2').reshape(HEIGHT, WIDTH)
                    if not 20000 <= np.median(counts) <= 60000:
                        raise RuntimeError('Unexpected thermal counts. Verify 0.01 K TLinear and AGC off.')
                    publish(counts, stamp)
            finally:
                if camera.poll() is None:
                    camera.terminate()
                    try:
                        camera.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        camera.kill()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
