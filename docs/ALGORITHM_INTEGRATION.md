# Integrate an algorithm with RescueTwin

Run your algorithm as a separate process alongside the local Gazebo policy runner.
Keep standalone scripts in your own project and ROS 2 packages in your own
`colcon` workspace. First-party examples live in [`ros2_sim/examples/`](../ros2_sim/examples/).
The [Python example](../ros2_sim/examples/policy_client.py) uses the standard library.
For other languages, use the same HTTP and JSON contract. ROS 2 nodes can subscribe
to the sensor topics below and send motion requests over HTTP.

Use the policy API and the documented ROS topics as your robot's inputs. Scenario
placements, complete hazard fields, and evaluator state are operator data. The
Gazebo drive topic `/rescuetwin/guarded_velocity`, `/rescuetwin/internal_pose`, and
the native thermal stream are internal. Send motion requests through the policy
gateway so its lease, collision checks, and stop behavior apply.

## Try the public two-room floor

Install the [Gazebo prerequisites](../ros2_sim/README.md#one-time-system-setup) and
follow the [manual workspace setup](../ros2_sim/ADVANCED.md#manual-workspace-setup)
once. From the repository root, launch a clear-air run in a dedicated ROS domain.
Keep the terminal open and wait for the policy gateway to report that it is listening.

```bash
source /opt/ros/jazzy/setup.bash
source ros2_sim/install/local_setup.bash
ros2 launch rescuetwin_sim bringup.launch.py ros_domain_id:=71 \
  run_dir:=data/ros2_sim/algorithm-demo
```

For a machine without a desktop, use the [headless launch settings](../ros2_sim/ADVANCED.md#run-without-windows)
with the same `ros_domain_id` and `run_dir` arguments.

In a second terminal, run the RGB subscriber in the same ROS domain. It prints
the capture timestamp, optical frame, image dimensions, and encoding about once
a second while frames arrive.

```bash
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=71
/usr/bin/python3 ros2_sim/examples/ros_rgb_subscriber.py
```

From a third terminal, ask the robot to cross the doorway. `--require-rgbd` waits
up to 10 seconds for a ready synchronized RGB-D frame before acquiring the motion
lease. The client prints the frame timestamp and dimensions. Look for `succeeded`
and `goal_reached` in the final command feedback.

```bash
python3 ros2_sim/examples/policy_client.py \
  --client data/ros2_sim/algorithm-demo/policy-client.json \
  pose 3.2 1.5 0 --require-rgbd
```

If the lease is busy, stop the other controller and retry. If the client reports a
missing or stale frame, check that Gazebo is running and unpaused. If only the ROS
subscriber is quiet, check that its `ROS_DOMAIN_ID` matches the launch argument.
Use Ctrl+C to stop the subscriber and the simulation in their respective terminals.

## Run-scoped HTTP API

The gateway binds to localhost and writes a `policy-client.json` descriptor for
each run. Its `url` is the base URL ending in `/policy/v1/runs/{run_id}`. Send
`Authorization: Bearer <token>` on every request and `Content-Type: application/json`
for POST bodies. Keep the descriptor local. For `./setup.sh --gazebo`, the active
copy is `data/ros2_sim/launcher/policy-client.json`. The Python example finds it automatically. For the lightweight viewer, pass
`--client data/ros2_sim/lightweight/policy-client.json` to select its independent run.
For direct ROS launch, pass `--client` or call
`Client.from_descriptor(path)` using the path printed by the launcher.
To reuse the example client in a Python script, put the checkout on your Python
import path and import `Client` from `ros2_sim.examples.policy_client`.

| Method and path after the run URL | Data |
| --- | --- |
| `GET /map` | Static grid `width` and `height` in cells, XY `origin` and `resolution` in metres, and `blocked` cells as `[column, row]` pairs. |
| `GET /observations` | `rescuetwin.policy.observation/1` envelope with `observation_seq`, simulation `stamp_ns`, `map` pose, twist, local hazard samples, and sensor status. |
| `GET /frames/latest` | Latest synchronized RGB, depth, and camera intrinsics. |
| `GET /thermal/latest` | Latest thermal frame when the optional camera is available. |
| `POST /lease` | Send `{}` to acquire or `{"lease_id":"…"}` to renew. Returns `lease_id` and `expires_in_s`. |
| `POST /commands` | Send `type`, a unique `command_id`, your `lease_id`, a recent `observation_seq`, and any fields required by the command. |
| `GET /commands/{command_id}` | Command feedback with `status`, `reason`, and requested and applied velocity as `[m/s, rad/s]`. Requested velocity can be null. |

The map uses Z-up, with positions in metres and yaw in radians about +Z.
Cell centres are `origin + (cell + 0.5) * resolution`. Observation pose and twist
are null while localization is unavailable. Hazard samples report timestamped,
normalized floor heat and lower-layer smoke at the robot. An unavailable sample
is null. Use each sensor's capture timestamp to assess synchronization and age.

Both frame routes return `{status, frame}`. `frame` is null when status is
`missing` or `stale`. Observation sensor summaries can still carry metadata for
the last frame, so check `status` before using it. Optional thermal status is
omitted from observations when thermal is disabled. Ready frame payloads include
dimensions, capture `stamp_ns`, frame ID, intrinsics, and provenance.

- **RGB-D** uses `camera_optical`. `rgb` is base64 packed RGB8, and `depth` is
  base64 little-endian float32 in metres. Arrays are row-major and zero denotes
  invalid depth in the HTTP payload. Frames include the fixed camera mount.
  Ignition runs report `gazebo_particle_rgbd` as provenance. Rendered smoke and
  flame particles can scatter some depth returns.
- **Thermal** uses `thermal_optical`. `image` is base64 row-major little-endian
  unsigned 16-bit values. Multiply by `scale_k` (currently `0.01`) for simulated
  apparent kelvin. The current profile is 160 × 120.

### Commands and feedback

| `type` | Fields and behavior |
| --- | --- |
| `navigate_to_pose` | Send `x`, `y`, and `yaw` in the map frame. The simulator plans with A* and follows the path. Renew the lease and poll feedback until the command completes or stops. |
| `velocity` | Send `linear_mps` within ±0.15 and `angular_radps` within ±1. Read a recent observation and submit a fresh command ID at about 10 Hz. Each velocity command expires after 250 ms. |
| `stop` | Send the common fields with a valid lease. A stale observation sequence is accepted for this command. |

One controller can hold the lease at a time. Renew it before its one-second
wall-clock expiry. A new accepted motion command supersedes the previous one.
Switching between pose and velocity commands inserts a zero-motion tick. An
expired lease or stale localization stops motion. Use feedback to distinguish
`accepted` and `active` from terminal outcomes such as `succeeded`, `blocked`,
`rejected`, `expired`, `cancelled`, or `stopped`. A collision prediction can stop
the robot and report `predicted_collision`.

| HTTP status | Meaning |
| --- | --- |
| `401` | Missing or invalid bearer token. Check the active descriptor. |
| `404` | Run, command, or route unavailable. Check the run URL and command ID. |
| `409` | Lease unavailable or expired, observation too old, or command conflict. Check the response detail before retrying. |
| `422` | Invalid request fields, type, or range. Check the response detail. |

## ROS 2 topic reference

Use the same ROS domain as the launch. The visual launcher chooses a domain per
run. Use the explicit `ros_domain_id` launch argument above when starting a
simulation for external ROS nodes. Use simulation time for ROS nodes that compare
stamps against their clock. The sensor-data QoS profile uses best-effort
reliability and volatile durability. For topic inspection, run
`ros2 topic info -v TOPIC` with the same domain to see the live publisher QoS.

| Topic | ROS 2 type | Frame and subscriber QoS |
| --- | --- | --- |
| `/clock` | `rosgraph_msgs/msg/Clock` | Gazebo simulation time. Use clock QoS or sensor-data QoS for a direct subscriber. |
| `/odom` | `nav_msgs/msg/Odometry` | `odom` → `base_footprint`. Use sensor-data QoS for a direct subscriber. |
| `/tf` | `tf2_msgs/msg/TFMessage` | Dynamic odometry transform. Use the standard TF2 listener. |
| `/tf_static` | `tf2_msgs/msg/TFMessage` | `base_footprint` → `camera_optical` and, with thermal enabled, `camera_optical` → `thermal_optical`. Use the standard TF2 listener with transient-local durability. |
| `/rescuetwin/rgbd/image` | `sensor_msgs/msg/Image` | `camera_optical`, RGB. Use sensor-data QoS. |
| `/rescuetwin/rgbd/depth_image` | `sensor_msgs/msg/Image` | `camera_optical`, `32FC1` in metres. Use sensor-data QoS. |
| `/rescuetwin/rgbd/camera_info` | `sensor_msgs/msg/CameraInfo` | `camera_optical` intrinsics. Use sensor-data QoS. |
| `/rescuetwin/thermal/image` | `sensor_msgs/msg/Image` | Optional `thermal_optical`, `mono16` at 0.01 K per count. Use sensor-data QoS. |
| `/rescuetwin/thermal/camera_info` | `sensor_msgs/msg/CameraInfo` | Optional `thermal_optical` intrinsics. Use sensor-data QoS. |

Use `/odom` for pose relative to the odometry origin and twist in the robot
frame. Use the HTTP observation pose for world-aligned navigation goals. The
runner does not publish a `map` → `odom` transform. When consuming ROS camera
messages directly, use their header stamps and `Image.encoding` and synchronize
inputs in your own node. The HTTP gateway matches RGB, depth, and intrinsics by
capture timestamp and reports freshness explicitly.
