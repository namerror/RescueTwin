# Development and runtime reference

## Build and verify

Use Ubuntu 24.04 and the dependencies in the [Gazebo quickstart](../ros2_sim/README.md). Install Node and npm for Three.js development. The lightweight launcher builds the frontend on first use and after source changes. Use `./setup.sh --install` to refresh the frontend dependencies.

```bash
pip install -e '.[test,scene]'
python3 -m pytest -q
cd frontend
npm ci
npm run build
```

For frontend development, launch the lightweight server first with `RESCUETWIN_FRONTEND_PORT=8000 ./setup.sh --no-browser`. In another terminal run `npm run dev` from `frontend/`. Vite forwards the local launcher and viewer requests. Set `RESCUETWIN_VIEW_URL` when the lightweight server uses another port.

Offline tests use synthetic inputs. Set `RESCUETWIN_TEST_BUNDLE` and `RESCUETWIN_TEST_ANNOTATION` only for authorized local checks. Keep generated worlds, logs, and captures in ignored directories.

### Sentry monitoring

Set `RESCUETWIN_SENTRY_PUBLIC_ONLY=1` to limit the launcher to the built-in public floor. Set `SENTRY_DSN` to the backend project key for the launcher and ROS 2 policy gateway and `VITE_SENTRY_DSN` to the frontend project key for the lightweight browser. Put the settings in the ignored root `.env` for `./setup.sh`, or export them for `./setup.sh --gazebo`. The lightweight launcher supplies browser configuration at runtime, so changing a DSN takes effect on restart without a rebuild.

Sentry reports launcher and gateway errors, unexpected simulator exits, browser rendering errors, and a few lifecycle logs. Browser traces cover floor discovery and start/stop requests. The gateway uses FastAPI instrumentation. Trace sampling is 100% in the default `development` environment and 10% otherwise. Use `SENTRY_ENVIRONMENT` to select the environment and `SENTRY_RELEASE` to label the version. The browser can override the release with `VITE_SENTRY_RELEASE`. Camera frames, request bodies, request headers, stack locals, and Session Replay are excluded. Leave public-only mode unset to open private floors with monitoring disabled.

## Local launcher and viewer interfaces

Both setup pages use `GET /api/floors`, `GET /api/status`, `POST /api/launch`, and `POST /api/stop`. The launch request includes floor ID, floor revision, ignition cells, and optional human cell. Placements are integer `[column, row]` pairs. Only open, eligible cells can be edited. The lightweight status adds `run_id` when ready.

The following viewer routes are available on the lightweight launcher under `/api/view/v1/runs/{run_id}`. Stopping the run removes its routes. Browser requests contain only the viewer run identifier.

| Route | Representation |
| --- | --- |
| `GET /scene` | Floor name, metric grid, blocked cells, and optional OBJ registration and asset names. |
| `GET /assets/{name}` | A declared mesh, material, or texture from the active run's prepared scan. |
| `GET /human.glb` | The run’s baked avatar, when a human fixture was placed. |
| `GET /telemetry` | Server-Sent Events with latest sequence, clock epoch, simulation time in milliseconds, localization, nullable robot and operator-only human world poses, and timestamped local heat/smoke. Up to 5 Hz. |
| `GET /rgbd?after={id}` | Status and latest synchronized RGB-D pair, available up to 2 Hz. A duplicate capture can return ready status with no frame. |

The browser preview uses up to 160 × 120 pixels. RGB is base64-packed RGB8. Depth is base64 little-endian unsigned 16-bit millimetres, with zero for an invalid return. Both arrays are row-major and use the same capture timestamp. The browser uses a fixed 0.08–8 m display range. Full-resolution sensor data and camera intrinsics remain available through the [policy and ROS 2 interfaces](ALGORITHM_INTEGRATION.md).

The human pose includes position in metres and a map-frame quaternion in XYZW order. The lightweight launcher reads it from a run-local Gazebo export. The policy API and ROS topic set exclude that pose.

Grid centres are `origin + (cell + 0.5) * resolution`. Map motion uses metres and radians about +Z. The viewer transforms map coordinates to `(x, z, -y)`; private scan registration is applied before that transform. The overview uses a cutaway so wall height in the overview may differ from the camera's view.

## End-to-end checks

Start both launchers on the public floor. In the lightweight mode, send an external pose goal through the doorway and check that the live marker and both camera panels update. Stop and relaunch the lightweight run with a different placement, and verify that the engineer run stays available. Use separate descriptors when sending goals to both. With authorized private scans, check the robot spawn and a doorway against the registered mesh before relying on the view for debugging.
