# Run RescueTwin with Gazebo

## Pick a floor and launch

From the repository root, run:

```bash
./setup.sh --gazebo
```

1. Choose the **Public two-room floor** or one of your prepared private scans.
2. Choose **Human search** on the public floor to place one person in the second room and clear all ignitions. With **Place → Human** selected, select an open cell to place or move the person, or select the same cell to remove them. This also works on prepared private floors. With **Place → Ignition** selected, select cells to edit ignition points. **Fire demo** places the public ignition preset, and **Clear air** clears ignitions.
3. Select **Launch Gazebo**. On the public floor, Gazebo’s operator view starts facing the human when one is placed. RViz shows the robot’s RGB, depth, and thermal views, where the person appears when the camera has line of sight.

Use **Stop** in the setup screen to return to the map and edit placements. RescueTwin remembers the last launched setup for each floor. The screen shows the policy client file when the camera is ready. Closing the browser leaves the simulation running. Ctrl+C in the launcher terminal stops both. If a browser window does not open, use the local URL printed in the terminal.

## Inspect the human search preset

After launching **Human search**, use the existing pose command to drive through the doorway and turn toward the person.

```bash
python3 ros2_sim/examples/policy_client.py pose 3.375 1.375 1.571
```

The divider hides the person from the robot at spawn. At the goal, the low-mounted camera frames the person’s legs in RGB, with a nearer depth return and a warm silhouette in thermal. The person stays in place and has no collision body. Stop, remove the person, and repeat the pose command for an empty-room comparison. The [command-line reference](ADVANCED.md#prepare-a-human-search-run) also shows how to prepare this run from a script.

## Send a velocity command

On the public two-room floor, choose **Clear air** before launching. When the setup screen reports that the robot is ready, open a second terminal at the repository root and run:

```bash
python3 ros2_sim/examples/policy_client.py velocity 0.10 0 2
```

The arguments are linear velocity in m/s, angular velocity in rad/s, and duration in seconds. The example finds the active run, sends its bearer token automatically, and requests a stop when it finishes. The launcher terminal also prints a command you can paste from any directory.

## One-time system setup

Use Ubuntu 24.04 with [ROS 2 Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html) and [uv](https://docs.astral.sh/uv/getting-started/installation/). After adding the ROS apt source, install:

```bash
sudo apt install ros-jazzy-ros-gz ros-jazzy-rviz2 python3-colcon-common-extensions
```

The first launch builds the ROS package, sets up its Python environment, and downloads TurtleBot3 assets if needed. The public floor is included. For a private scan, follow the [private data setup](../docs/DATA.md) once. The picker lists compatible, validated local OBJ bundles and previously prepared Gazebo floors. Materials and scan registration follow the [Gazebo bundle requirements](ADVANCED.md#use-a-private-floor).

Human runs use the prototype’s textured Rocketbox adult. Install Blender for the first human run, or set `BLENDER_BIN` to an existing installation. The launcher retrieves the pinned `Survivor.glb` if needed and caches the baked standing mesh in local Gazebo run data. Subsequent runs reuse the cache. [Asset attribution](../frontend/public/models/ATTRIBUTION.md#survivorglb-active-survivor-model)

See the [Gazebo command-line reference](ADVANCED.md) for headless setup, custom paths, and scripted runs.

## Use your own policy

Start with `Client.from_descriptor()` in the [Python example](examples/policy_client.py).
It reads `data/ros2_sim/launcher/policy-client.json`, the stable path shown in the
setup screen, and attaches the bearer token to requests. Pass a descriptor path
to `Client.from_descriptor(path)` or use `--client PATH` on the command line to
select a specific run. Keep the descriptor local. The API is intended for a
trusted developer on the same machine.

| Route relative to the run URL | Method | What to send or read |
| --- | --- | --- |
| `/map` | GET | Static map origin, size, resolution, and blocked `[column, row]` cells. |
| `/observations` | GET | Observation sequence, simulation timestamp in nanoseconds, pose, twist, local heat and smoke, and camera status. |
| `/frames/latest` | GET | A synchronized RGB-D frame when `ready`. A `missing` or `stale` response carries no frame. |
| `/thermal/latest` | GET | A 160 × 120 provisional thermal frame when `ready`, encoded as unsigned 16-bit values at 0.01 K per count. |
| `/lease` | POST | Send `{}` to acquire the one-second motion lease or `{"lease_id":"…"}` to renew it. |
| `/commands` | POST | Send a unique `command_id`, `lease_id`, recent `observation_seq`, and a command type from the list below. |
| `/commands/{command_id}` | GET | Command status, reason, and requested and applied velocity as `[m/s, rad/s]`. |

- `navigate_to_pose` takes `x`, `y`, and `yaw`. Renew the lease while waiting for completion.
- `velocity` takes `linear_mps` (up to ±0.15 m/s) and `angular_radps` (up to ±1 rad/s).
  Send a fresh command at about 10 Hz. Each command expires after 250 ms.
- `stop` takes no motion fields. A new command supersedes the current one. Switching
  control modes inserts one zero-motion tick. HTTP 409 indicates a conflict such as
  an expired lease or stale observation sequence.

Frames include the capture timestamp, camera intrinsics, and fixed mount. RGB is
base64-encoded packed RGB8. Depth is base64-encoded little-endian float32 in metres,
with zero for invalid pixels. Both arrays are row-major. The camera renders flame
and smoke particles in ignition runs and reports `gazebo_particle_rgbd` as frame
provenance. Particles can scatter some depth returns. The local probes report
normalized floor heat and lower-layer smoke. Gazebo advances the hazard field
from its clock in 0.2-second steps. Existing clear-air runs and newly generated
clear-air or hazard runs use the renderer selected in their prepared world.
The API exposes observations and static map data. Evaluator state stays on the
operator side.

The thermal view uses a fixed grayscale display range of 5–45 °C. The human mesh
has a uniform apparent surface temperature of 32 °C as a simulation assumption.
Unannotated surfaces are near ambient and appear mostly uniform. The fire demo's particles
still affect RGB-D. Thermal smoke attenuation and explicit heated targets are
available in the [controlled thermal bench](ADVANCED.md#thermal-camera-bench).
