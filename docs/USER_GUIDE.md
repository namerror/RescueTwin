# Using RescueTwin

## Lightweight browser mode

1. Run `./setup.sh`. If the browser does not open, use the localhost address printed in the terminal.
2. Select the **Public two-room floor** or a compatible prepared private scan.
3. Choose **Human search** or **Fire demo** on the public floor. Use **Clear air** to clear existing ignitions. To edit placements, choose **Human** or **Ignition** and select a floor cell. Selecting a placed item again removes it. The map supports arrow keys and Space.
4. Select **Start simulation**. When the robot is ready, run an external policy against the policy client file shown by the launcher. For a public-floor doorway test:

   ```bash
   python3 ros2_sim/examples/policy_client.py \
     --client data/ros2_sim/lightweight/policy-client.json pose 3.2 1.5 0 --require-rgbd
   ```

5. Orbit or zoom the floor view to inspect robot motion and the simulated human. The human's position and orientation in this operator view update from Gazebo. The camera panels show Gazebo's matched RGB and depth captures. Local heat and smoke are normalized simulation readings.
6. Select **Stop simulation** to edit placements or select another floor. Closing the tab leaves the run active. Ctrl+C in the launcher terminal stops it.

## Robotics developer mode

Run `./setup.sh --gazebo` for the independent setup page and native Gazebo and RViz windows. Use the [Gazebo quickstart](../ros2_sim/README.md) for its public scenarios and the [algorithm guide](ALGORITHM_INTEGRATION.md) for policy commands, ROS topics, and sensor frames. The example client defaults to the engineer launcher’s active descriptor. Pass `--client` explicitly to choose the lightweight run.

Both modes use the same simulator. Each run has its own robot, scenario, and policy lease. The stationary human, fire, smoke, and camera views are simulated.
