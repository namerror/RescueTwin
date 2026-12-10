# Architecture

Gazebo owns robot motion, simulation time, and camera rendering. ROS 2 bridges data between the simulation, the policy gateway, and native developer tools. The browser is an optional viewer for a separately launched run.

```mermaid
flowchart LR
    S[Public floor or prepared private scan] --> G[Gazebo world]
    G --> R[ROS 2 bridges]
    R --> P[Policy gateway]
    P --> R
    R --> N[RViz and ROS 2 tools]
    A[External policy] <--> P
    P --> W[Read-only web adapter]
    S --> W
    W --> B[Three.js and RGB-D preview]
```

## Launchers and lifecycle

The two launchers reuse floor discovery, validated placements, run preparation, and ROS bringup. They have independent local settings, processes, run directories, client descriptors, loopback ports, ROS domains, and Gazebo partitions. The engineer launcher presents its existing setup page and native tools. The lightweight launcher serves Three.js and starts Gazebo without its desktop windows. A run outlives browser tabs and stops when its launcher exits or receives a stop request.

World preparation freezes the floor, robot spawn, optional stationary human, ignition cells, and hazard seed. The built-in floor needs no sponsor inputs. Private floors come from validated metre-scale Z-up OBJ bundles with reviewed exits. Source assets and provenance stay local.

## Motion and sensor data

An external policy reads observations and sends guarded commands through its run-specific policy gateway. The runtime checks the motion lease, current localization, and predicted collision. Pose goals use A* over the clearance grid and differential-drive execution. Gazebo supplies map-relative pose and synchronized RGB and depth through ROS 2. Hazard dynamics advance on simulation time and provide analytic local heat and smoke at the robot.

The lightweight launcher reads that same gateway on the server side. It serves static geometry once per run, fans out pose and local telemetry at up to 5 Hz, and returns latest paired camera previews at up to 2 Hz while requested. A slow or closed browser has no effect on the robot or its sensor publishers. Browser coordinates map `(x, y, z)` to Three.js `(x, z, -y)`. The renderer interpolates short pose updates and clears stale or reset poses.

## Knowledge boundaries

World placements appear in operator setup. Policies receive the scene map and robot observations, including sensor status and local hazard samples. In lightweight runs with a human fixture, a Gazebo system samples its world pose into a local run file and the launcher includes that pose in the operator view. Robot policies can observe the fixture through their camera streams. The pose is absent from ROS topics and the policy API. Search, person detection, and escort require a mission policy beyond the current motion gateway. The [robot constitution](ROBOT_CONSTITUTION.md) specifies the requirements for that work.
