"""ROS interface for both the simulated camera and the USB bench camera."""

from .thermal import HEIGHT, WIDTH


IMAGE_TOPIC = '/rescuetwin/thermal/image'
INFO_TOPIC = '/rescuetwin/thermal/camera_info'
OPTICAL_FRAME = 'thermal_optical'


def thermal_publisher(node, calibration, distortion=()):
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import CameraInfo, Image

    images = node.create_publisher(Image, IMAGE_TOPIC, qos_profile_sensor_data)
    infos = node.create_publisher(CameraInfo, INFO_TOPIC, qos_profile_sensor_data)
    projection = [*calibration[:3], 0., *calibration[3:6], 0., *calibration[6:], 0.]

    def publish(counts, stamp):
        image = Image()
        image.header.stamp = stamp
        image.header.frame_id = OPTICAL_FRAME
        image.width, image.height = WIDTH, HEIGHT
        image.encoding, image.step = 'mono16', WIDTH * 2
        image.is_bigendian = False
        image.data = counts.astype('<u2', copy=False).tobytes()
        info = CameraInfo()
        info.header = image.header
        info.width, info.height = WIDTH, HEIGHT
        info.distortion_model, info.d = 'plumb_bob', list(distortion)
        info.k = list(calibration)
        info.r = [1., 0., 0., 0., 1., 0., 0., 0., 1.]
        info.p = projection
        infos.publish(info)
        images.publish(image)

    return publish
