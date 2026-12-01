"""Radiometric frame encoding and the provisional thermal bench model."""

import base64
import math

import numpy as np


WIDTH, HEIGHT = 160, 120
HFOV = math.radians(57)
MOUNT = (.075, 0., .19)
RATE = 8
SCALE_K = .01
MIN_K, MAX_K = 263.15, 413.15
DEFAULT_PROFILE = dict(bias_k=0., noise_k=.05, blur_px=.45, ffc_period_s=0., ffc_gap_s=0.)
AMBIENT_K = 293.15


def intrinsics(width=WIDTH, height=HEIGHT, hfov=HFOV):
    focal = width / (2 * math.tan(hfov / 2))
    return [focal, 0., (width - 1) / 2, 0., focal, (height - 1) / 2, 0., 0., 1.]


def image_array(message, encoding, dtype):
    if message.encoding != encoding:
        raise ValueError(f'Expected {encoding}')
    item = np.dtype(dtype).newbyteorder('>' if message.is_bigendian else '<')
    if message.width <= 0 or message.height <= 0 or message.step < message.width * item.itemsize:
        raise ValueError('Invalid image dimensions or stride')
    return np.ndarray((message.height, message.width), dtype=item, buffer=bytes(message.data),
                      strides=(message.step, item.itemsize))


def frame_payload(counts, capture, frame_id, source, calibration):
    return dict(width=WIDTH, height=HEIGHT, stamp_ns=capture, frame_id=frame_id,
                frame='thermal_optical', intrinsics=list(calibration), source=source,
                scale_k=SCALE_K, quantity='apparent_temperature',
                encoding='uint16_le_base64',
                image=base64.b64encode(counts.astype('<u2').tobytes()).decode('ascii'))


# Relative band-integrated Planck radiance for a flat 8–14 µm response.
TEMPERATURES = np.linspace(200., 650., 4501)
WAVELENGTHS = np.linspace(8e-6, 14e-6, 32)
RADIANCE = (WAVELENGTHS**-5 / np.expm1(
    .01438777 / (TEMPERATURES[:, None] * WAVELENGTHS))).sum(axis=1)


class ThermalModel:
    """Apply an isothermal uniform smoke region to synchronized surface and depth images."""

    def __init__(self, config, seed):
        self.profile = DEFAULT_PROFILE | config.get('profile', {})
        if (self.profile.keys() != DEFAULT_PROFILE.keys()
                or any(type(value) not in (int, float) or not math.isfinite(value)
                       for value in self.profile.values())
                or self.profile['noise_k'] < 0
                or not 0 <= self.profile['blur_px'] <= 3
                or not 0 <= self.profile['ffc_gap_s'] <= self.profile['ffc_period_s']):
            raise ValueError('Invalid thermal bench sensor profile')
        self.transmission = config['transmission_per_m']
        if type(self.transmission) not in (int, float) or not 0 < self.transmission <= 1:
            raise ValueError('Expected LWIR transmittance per metre in (0, 1]')
        self.calibration = intrinsics()
        fx, _, cx, _, fy, cy, *_ = self.calibration
        self.right = np.broadcast_to((np.arange(WIDTH) - cx) / fx, (HEIGHT, WIDTH))
        self.down = np.broadcast_to(((np.arange(HEIGHT) - cy) / fy)[:, None], (HEIGHT, WIDTH))
        rgb_fx, _, rgb_cx, _, rgb_fy, rgb_cy, *_ = intrinsics(320, 240, 1.047)
        self.rgb_x = np.rint(rgb_cx + self.right * rgb_fx).astype(int)
        self.rgb_y = np.rint(rgb_cy + self.down * rgb_fy).astype(int)
        self.ray_length = np.sqrt(1 + self.right**2 + self.down**2)
        self.seed = seed
        sigma = self.profile['blur_px']
        self.radius = math.ceil(3 * sigma)
        offsets = np.arange(-self.radius, self.radius + 1)
        self.kernel = np.exp(-.5 * (offsets / sigma)**2) if sigma else np.ones(1)
        self.kernel /= self.kernel.sum()

    def in_shutter_gap(self, seconds):
        gap, period = self.profile['ffc_gap_s'], self.profile['ffc_period_s']
        return gap > 0 and seconds >= period and seconds % period < gap

    def smoke_distance(self, depth, pose):
        x, y, yaw = pose
        sin_yaw, cos_yaw = math.sin(yaw), math.cos(yaw)
        origins = (x + MOUNT[0] * cos_yaw, y + MOUNT[0] * sin_yaw, MOUNT[2] + .01)
        directions = (cos_yaw + sin_yaw * self.right, sin_yaw - cos_yaw * self.right, -self.down)
        entry = np.zeros_like(depth)
        exit = np.where(np.isfinite(depth) & (depth > 0), depth, 0.)
        # Controlled smoke box through the doorway, in the public world's metric frame.
        for origin, direction, low, high in zip(origins, directions, (2.55, .25, .01), (3.05, 2.75, 2.4)):
            parallel = np.abs(direction) < 1e-9
            safe = np.where(parallel, 1., direction)
            first, last = (low - origin) / safe, (high - origin) / safe
            entry = np.maximum(entry, np.where(parallel, 0. if low <= origin <= high else np.inf,
                                                np.minimum(first, last)))
            exit = np.minimum(exit, np.where(parallel, np.inf, np.maximum(first, last)))
        return np.maximum(0., exit - entry) * self.ray_length

    def render(self, image, depth, pose, capture):
        temperature = image_array(image, 'mono16', 'u2') * SCALE_K
        if temperature.shape != (HEIGHT, WIDTH):
            raise ValueError('Unexpected thermal image size')
        if self.transmission < 1 or self.radius:
            surface = np.interp(temperature, TEMPERATURES, RADIANCE)
        if self.transmission < 1:
            native = image_array(depth, '32FC1', 'f4')
            if native.shape != (240, 320):
                raise ValueError('Unexpected geometric depth size')
            distance = self.smoke_distance(native[self.rgb_y, self.rgb_x], pose)
            transmittance = np.exp(math.log(self.transmission) * distance)
            smoke = np.interp(AMBIENT_K, TEMPERATURES, RADIANCE)
            surface = transmittance * surface + (1. - transmittance) * smoke
        if self.radius:
            padded = np.pad(surface, ((0, 0), (self.radius, self.radius)), mode='edge')
            horizontal = sum(weight * padded[:, offset:offset + WIDTH]
                             for offset, weight in enumerate(self.kernel))
            padded = np.pad(horizontal, ((self.radius, self.radius), (0, 0)), mode='edge')
            surface = sum(weight * padded[offset:offset + HEIGHT, :]
                          for offset, weight in enumerate(self.kernel))
        if self.transmission < 1 or self.radius:
            temperature = np.interp(surface, RADIANCE, TEMPERATURES)
        rng = np.random.default_rng([self.seed % 2**32, capture])
        temperature += self.profile['bias_k'] + rng.normal(0, self.profile['noise_k'], temperature.shape)
        return np.rint(np.clip(temperature, MIN_K, MAX_K) / SCALE_K).astype('<u2')
