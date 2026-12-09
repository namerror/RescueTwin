# RescueTwin

RescueTwin runs a mobile robot in a local ROS 2 Jazzy and Gazebo simulation of a single floor. Start on the built-in public two-room floor, or prepare a validated private Matterport scan. The simulator supports controlled fire and smoke, a stationary human fixture, synchronized RGB-D, optional thermal sensing, and guarded robot motion.

## Quickstart

Install the system dependencies in the [Gazebo quickstart](ros2_sim/README.md#one-time-system-setup). The browser viewer additionally uses Node and npm. Install `xvfb` and `xauth` if the machine has no X display.

```bash
./setup.sh            # Three.js viewer with Gazebo running in the background
./setup.sh --gazebo   # Developer setup with Gazebo and RViz
```

Choose a floor, optionally place a human or ignition points, then start the simulation. To move the robot, run the provided client in another terminal. Pass the policy client file printed by the lightweight launcher.

```bash
python3 ros2_sim/examples/policy_client.py \
  --client data/ros2_sim/lightweight/policy-client.json pose 3.2 1.5 0 --require-rgbd
```

The lightweight viewer shows the robot on the floor, local hazard readings, and downsampled Gazebo RGB-D. The developer mode keeps the native tools and sensor streams. Both use the same simulator and support external policies through the same control API.

- [Using RescueTwin](docs/USER_GUIDE.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Private data and scene preparation](docs/DATA.md)
- [Developer reference](docs/DEVELOPMENT.md)
- [Integrate a policy or ROS 2 node](docs/ALGORITHM_INTEGRATION.md)

The public floor and human are simulation fixtures. Keep authorized sponsor scans and scene manifests in local ignored directories.
