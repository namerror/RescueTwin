# Gazebo command-line reference

For everyday use, start with the [visual setup](README.md).

## Manual workspace setup

Use Ubuntu 24.04 with ROS 2 Jazzy, Gazebo Harmonic, RViz, `ros_gz`, `colcon`, and
`uv`. The desktop quickstart opens both viewers. The optional headless launch uses
`xvfb-run` to keep RGB-D rendering available. [Install ROS 2 Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html) ·
[Install uv](https://docs.astral.sh/uv/getting-started/installation/)

After adding the ROS apt source, install any missing simulation and build tools:

```bash
sudo apt install ros-jazzy-ros-gz ros-jazzy-rviz2 python3-colcon-common-extensions xvfb xauth
```

In **terminal 1**, open Bash at the repository root. Build and activate the workspace:

```bash
source /opt/ros/jazzy/setup.bash
uv sync --locked --inexact --python /usr/bin/python3 --extra ros-policy
(cd ros2_sim && /usr/bin/colcon build --packages-select rescuetwin_sim --cmake-args -DPython3_EXECUTABLE=/usr/bin/python3)
source ros2_sim/install/local_setup.bash
```

Set the model path and extract the TurtleBot3 assets if they are missing. This
uses the ROS apt source and keeps the files in the project’s ignored data directory.

```bash
robot="$PWD/data/ros2_sim/robot"
models="$robot/opt/ros/jazzy/share/turtlebot3_gazebo/models"
if [ ! -f "$models/turtlebot3_burger/model.sdf" ]; then
  mkdir -p "$robot"
  (
    cd "$robot" &&
      apt-get download ros-jazzy-turtlebot3-gazebo &&
      dpkg-deb -x ./ros-jazzy-turtlebot3-gazebo_*.deb .
  )
fi
```

## Launch directly with ROS

In **terminal 1**, run:

```bash
ros2 launch rescuetwin_sim bringup.launch.py
```

Bring-up prepares the public two-room floor with the TurtleBot3 Burger on first
launch and reuses it afterward. Gazebo shows the simulation world. RViz shows
the robot’s RGB, depth, and thermal images, with the robot’s axes and a
reference grid in the center. Choose a fresh `run_dir` to add thermal to a world
prepared before the camera became a default.

Leave terminal 1 running. When Uvicorn reports that it is listening on
`127.0.0.1:8091`, the policy example can connect. The launcher prints the path
to `policy-client.json`, which the server writes when it starts. Closing RViz
leaves the simulation running. Ctrl+C in terminal 1 stops the full bring-up.

## Prepare a human search run

After activating the ROS workspace and setting `models` as shown above, prepare
the clear-air public preset in a fresh run directory. The first conversion needs
Blender on `PATH` or an executable set in `BLENDER_BIN`. The bake cache lives in
`.human-cache` next to the generated run directory.

```bash
python3 -c 'from scripts.bringup import prepare_human; prepare_human()'
python3 ros2_sim/src/rescuetwin_sim/scripts/prepare_policy_run.py --model-dir "$models" \
  --output data/ros2_sim/human-search --human-cell 13 9 \
  --human-mesh frontend/public/models/Survivor.glb
ros2 launch rescuetwin_sim bringup.launch.py run_dir:=data/ros2_sim/human-search
```

For a private floor, pass `--floor` to the generator and the matching
`world:=private floor_dir:=...` to bring-up. Choose an open cell with room for
the mesh. The cell uses map column and row coordinates. Omitting the two
`--human-*` arguments prepares an empty floor with the same cameras. To upgrade
a prepared run that used the placeholder mesh, generate a fresh run with these
commands.

## Try both control modes

Open **terminal 2** at the repository root. The example speaks HTTP, so this shell
only needs Python. Run the first command to cross the doorway and confirm it reports
`succeeded`. The second command backs up for two seconds,
then sends an explicit stop.

```bash
python3 ros2_sim/examples/policy_client.py --client data/ros2_sim/policy-demo/policy-client.json pose 3.2 1.5 0
python3 ros2_sim/examples/policy_client.py --client data/ros2_sim/policy-demo/policy-client.json velocity -0.12 0 2
```

For a custom Python policy, import `Client` from `ros2_sim.examples.policy_client`
with the repository on your Python import path, and call
`Client.from_descriptor('data/ros2_sim/policy-demo/policy-client.json')`.
Use `Client.from_descriptor()` for a run started through `./setup.sh --gazebo`.

Pose goals use `x y yaw` in metres and radians in the map frame. Velocity commands
use `linear angular duration` in m/s, rad/s, and seconds. The example prints the
starting pose, local hazard readings, camera status, and command feedback.
The velocity example prints its last motion status before sending the stop.

## Choose a robot and world

Pass overrides to [bringup.launch.py](src/rescuetwin_sim/launch/bringup.launch.py).
Use `--show-args` to list all options. Launch from the repository root, or set `project_root` to the checkout
path if you’re launching from another directory.

| Argument | Default | Purpose |
| --- | --- | --- |
| `robot_model` | `turtlebot3_burger` | Robot profile. The Burger is the supported model. |
| `model_dir` | Extracted TurtleBot3 package under `data/ros2_sim/robot/` | Use a different installation of the Burger assets. |
| `world` | `public` | Pick the two-room floor or use `private` for a prepared scan. |
| `floor_dir` | `data/ros2_sim/first-floor` | Source floor for `world:=private`. |
| `run_dir` | `data/ros2_sim/policy-demo` for public, `data/ros2_sim/public-hazards` for the hazard demo, or `data/ros2_sim/policy-scan` for private | Generated world and policy client descriptor. |
| `hazard_demo` | `false` | Start the public floor with a seeded fire visible through the doorway. |

To run two simulations at once, give each its own `run_dir`, `policy_port`,
`ros_domain_id`, and `gz_partition`.

### Use a private floor

If the scan has already been prepared, launch it directly:

```bash
ros2 launch rescuetwin_sim bringup.launch.py world:=private
```

For a different prepared scan, set `floor_dir` and use a fresh `run_dir`.
In terminal 2, pass `--client` followed by the descriptor path printed by the
launcher and choose a goal on that floor.

New policy runs add missing OBJ normals to a local render copy so Ogre 2 can
display the scan textures. If an existing run shows a white scan, use a fresh
`run_dir` with the same floor and ignition settings. The setup screen prepares
a fresh run each time you launch.

To prepare a new scan, use an [authorized local bundle](../docs/DATA.md) with a
textured OBJ and translation-only registration. Set `bundle` to the bundle path,
and `x`, `y`, and `yaw` to the reviewed spawn in metres and radians. Check that
the collision opening aligns with the visible doorway.

```bash
ros2 run rescuetwin_sim prepare_world.py --bundle "$bundle" \
  --output data/ros2_sim/first-floor --spawn "$x" "$y" "$yaw"
```

Keep the scan, its provenance, and generated worlds in ignored local data directories.

### Run without windows

Install `xvfb` and `xauth` for a machine without a desktop. The visual setup screen
can still be used when Gazebo and RViz windows are disabled:

```bash
LIBGL_ALWAYS_SOFTWARE=1 __EGL_VENDOR_LIBRARY_FILENAMES=/dev/null xvfb-run -a \
  ./setup.sh --gazebo --headless --no-browser
```

For direct ROS launch, pass `headless:=true` to skip both windows. A virtual display
keeps Gazebo’s RGB-D sensor active:

```bash
LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=x11 xvfb-run -a \
  ros2 launch rescuetwin_sim bringup.launch.py headless:=true
```

If Ogre2 crashes in Mesa's EGL initialization under Xvfb, use X11/GLX for that
software-rendered session:

```bash
LIBGL_ALWAYS_SOFTWARE=1 __EGL_VENDOR_LIBRARY_FILENAMES=/dev/null xvfb-run -a \
  ros2 launch rescuetwin_sim bringup.launch.py headless:=true hazard_demo:=true
```

### Run the public fire and smoke demo

```bash
ros2 launch rescuetwin_sim bringup.launch.py hazard_demo:=true
```

The fire starts at grid cell `[13, 6]` and is visible from the starting pose in
Gazebo and in RViz's robot RGB view. Leave the robot stationary to watch flames
spread, smoke rise, and thicker smoke gather overhead and mix down. Pause with
Gazebo's world controls. A simulation clock reset restores the original field.
Particles already on screen can fade for up to 1.2 seconds of render time.
The standard launch remains clear-air.

For custom ignition cells, prepare a fresh run and pass its directory to bring-up.
Repeat `--ignition COL ROW` for multiple sources and use `--seed` to change the
propagation pattern. For a private floor, add `--floor "$floor_dir"` during
preparation and use `world:=private` with the same floor directory in bring-up.
Regenerate older ignition runs into a fresh directory to get the particle assets.

```bash
ros2 run rescuetwin_sim prepare_policy_run.py --model-dir "$models" \
  --output data/ros2_sim/custom-hazard --ignition 13 6 --seed 7
ros2 launch rescuetwin_sim bringup.launch.py run_dir:=data/ros2_sim/custom-hazard
```

## Thermal camera bench

The public fixture places thermal targets behind a doorway. It is independent of the fire particle demo. The smoke region covers 0.5 m along the forward axis between x = 2.55 m and x = 3.05 m. Use `--lwir-transmission-per-m 1` for clear air. For a measured path with length `d` metres and transmittance `T`, pass `T ** (1 / d)`. Use a fresh run directory for each condition.

```bash
ros2 run rescuetwin_sim prepare_policy_run.py --model-dir "$models" \
  --output data/ros2_sim/thermal-person-near --thermal-fixture person
ros2 launch rescuetwin_sim bringup.launch.py run_dir:=data/ros2_sim/thermal-person-near
```

Use `--thermal-view far` for the second position and `--thermal-warm-background` to lower the target's thermal contrast. Targets are `person`, `panel`, `empty`, `occluded`, `saturated`, and `bars` (10, 20, 40, and 80 mm wide). Targets serve as stationary camera fixtures. Supply `--thermal-profile PATH` to use a fitted JSON profile.

The simulator publishes `/rescuetwin/thermal/image` and `/rescuetwin/thermal/camera_info` with frame `thermal_optical`. The run-scoped API adds `thermal` status to `/observations` for enabled runs and serves `GET /thermal/latest` with the same run credentials as the RGB-D endpoint. In a ready frame, decode `image` as row-major little-endian unsigned 16-bit values and multiply by `scale_k` (0.01) for apparent kelvin. The frame includes its capture timestamp, ID, intrinsics, and provenance. Missing and stale responses carry a null frame. The internal geometric depth used for thermal compositing is absent from this response.

Capture from a separate terminal in the repository root:

```bash
mkdir -p data/thermal-bench
.venv/bin/python ros2_sim/examples/thermal_bench.py simulation --thermal \
  --client data/ros2_sim/thermal-person-near/policy-client.json \
  --seconds 30 --output data/thermal-bench/near-clear-sim.npz
```

### Capture and fit the physical camera

Use a Lepton 3.5 on a PureThermal 3 carrier on Ubuntu/ROS 2 Jazzy with FFmpeg. Configure and verify radiometry, high gain, Y16 output, TLinear at 0.01 K per count, and automatic color/gain processing off using the carrier and camera controls. Supply a calibration JSON with the measured row-major `k` matrix and five `d` distortion coefficients, obtained from an infrared-visible calibration target. Confirm the reading on a calibrated high-emissivity reference before fitting. The adapter timestamps frames at host receipt and suppresses identical held frames. Log the camera's shutter correction events during the bench run to distinguish them from transport interruptions. [PureThermal 3 configuration and capture references](https://groupgets.com/products/purethermal-3)

```bash
source /opt/ros/jazzy/setup.bash
.venv/bin/python -m rescuetwin.thermal_usb --device /dev/video2 \
  --calibration data/thermal-bench/calibration.json
```

Use a separate ROS domain from the simulator and the same domain for the hardware adapter and recorder. Record a steady reference capture long enough to observe at least two shutter events. The sample command uses a 305.15 K reference and an illustrative ROI. Replace both with the observed reference and the actual target rectangle.

```bash
.venv/bin/python ros2_sim/examples/thermal_bench.py hardware --seconds 180 \
  --output data/thermal-bench/reference.npz
.venv/bin/python ros2_sim/examples/thermal_bench.py fit \
  --capture data/thermal-bench/reference.npz --reference-k 305.15 \
  --roi 75 40 10 10 --output data/thermal-bench/lepton-profile.json
```

Pass `--edge-roi X Y WIDTH HEIGHT` to fit blur from a vertical high-contrast edge in the same calibration capture. The fit reports candidate timestamp interruptions. Use the shutter log to confirm the estimated timing and set the profile's period and gap to zero if interruptions are unverified. Keep calibration captures and evaluation captures separate.

### Score held-out captures

Match the camera and target geometry on the bench to the simulation. Record target and background temperatures and both visible and LWIR transmittance. Use an approved lab or partner fixture for obscuration measurements. Use the same target at each held-out distance across clear air and two obscuration levels. Also capture a warm background, an empty scene, an occluded target, a saturated target, and the resolution bars. [NIST optical smoke-cell methodology](https://www.nist.gov/publications/bench-scale-test-facility-evaluating-imaging-performance-thermal-imagers-fire-service)

Create a local JSON array of cases. Each case specifies the paired capture files relative to the manifest and target/background rectangles in `[x, y, width, height]` order. The example illustrates a smoke case. Include the clear case and a second measured smoke level in the full manifest.

```json
{
  "id": "far-smoke-medium",
  "target": "person",
  "view": "far",
  "hardware": "far-smoke-medium-usb.npz",
  "simulation": "far-smoke-medium-sim.npz",
  "rois": [[76, 35, 8, 10], [61, 35, 8, 10]],
  "clear_case": "far-clear",
  "visible_transmission_per_m": 0.5,
  "lwir_transmission_per_m": 0.85
}
```

Use `hardware_rois` and `simulation_rois` when the frames require separate rectangles. Add `"expected_resolved": false` to the occluded and empty controls. For each bar ROI, set `feature_mm` and a shared `feature_series` name for the view and obscuration level. This reports the smallest resolved bar for each source. The scores report temporal noise, contrast, clipped pixels, and frame gaps. A feature is resolved when absolute contrast is at least 0.3 K and three times the measured temporal background noise. The held-out gate requires agreement on resolution and a difference of at most 0.10 in contrast retention for each smoke case.

```bash
.venv/bin/python ros2_sim/examples/thermal_bench.py compare data/thermal-bench/matrix.json
```

For a performance pair, prepare the same scene twice, using `--thermal-disabled` for the baseline. Use identical headless launch settings and run `thermal_bench.py simulation` for 30 seconds against each run. Include `--thermal` on the enabled run only and redirect each result to a JSON file. Run `thermal_bench.py performance BASELINE.json ENABLED.json` to check the 90% baseline real-time-factor and 7.2 fresh frames per simulated second targets. The report also includes frame age and the largest frame gap.
