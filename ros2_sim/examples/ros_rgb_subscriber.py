#!/usr/bin/env python3
"""Log metadata from the RescueTwin Gazebo robot's ROS 2 RGB camera."""
import time

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image


def main():
    rclpy.init()
    node = rclpy.create_node('rescuetwin_rgb_example')
    last_log = float('-inf')

    def on_image(image):
        nonlocal last_log
        now = time.monotonic()
        if now - last_log < 1:
            return
        last_log = now
        stamp = image.header.stamp
        node.get_logger().info(
            f'{stamp.sec}.{stamp.nanosec:09d} s  {image.header.frame_id}  '
            f'{image.width} × {image.height}  {image.encoding}'
        )

    node.create_subscription(Image, '/rescuetwin/rgbd/image', on_image, qos_profile_sensor_data)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
