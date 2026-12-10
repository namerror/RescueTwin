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

Follow the [algorithm integration guide](../docs/ALGORITHM_INTEGRATION.md) for a
public-floor walkthrough, the HTTP and ROS 2 references, and instructions for
running your own controller. The Python example automatically uses the active
policy client file shown in the setup screen.

The thermal view uses a fixed grayscale display range of 5–45 °C. The human mesh
has a uniform apparent surface temperature of 32 °C as a simulation assumption.
Unannotated surfaces are near ambient and appear mostly uniform. The fire demo's particles
still affect RGB-D. Thermal smoke attenuation and explicit heated targets are
available in the [controlled thermal bench](ADVANCED.md#thermal-camera-bench).
