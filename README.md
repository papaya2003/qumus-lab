# qumus-lab

**Qumus v2.2 · stage 2 · real-lab station drivers.** Driven by [qumus-agent](https://github.com/papaya2003/qumus-agent) (the brain) through [lab-contract](https://github.com/papaya2003/lab-contract); the simulated counterpart is [qumus-simlab](https://github.com/papaya2003/qumus-simlab).

Software for the Qumus lab PC (Windows, Sanfeng Wu lab): drivers for every instrument of the
**exfoliation** module (left side of the bench) and the **stacking** module (right side), a SafetyGate
that checks every command, and one HTTP service per module that speaks the shared
*instrument service contract v1* (the same rules as the labmate's reactor services). The Qumus agent
(papaya2003/qumus-agent) will be the only commander and talks to these services through that
contract. This repo also runs on its own, without any AI: a debug page and L1-L2 probe scripts.

Rewritten from scratch. From Qumus v1 only the bytes sent to each instrument and the measured numbers
were taken (each value cites its v1 file and line); the structure is new. Nothing was copied from
qumus-v2. Raw lab data, GDS, model weights and vendor DLLs are excluded from git.

| Module | Service | Devices |
| --- | --- | --- |
| exfoliation | `127.0.0.1:8781` | left arm, exfoliation vacuum, fan, exfoliation heater, tape reels, tape gantry, left desk camera |
| stacking | `127.0.0.1:8782` | right arm, sample stage (x, y, rail), stage vacuum, turret, focus, microscope camera, stamp holder (Kinesis x/y/z, goniometer, rail), stamp vacuum, transfer heater, right desk camera |
| debug page | `127.0.0.1:8780` | both modules |

## Try it without hardware (any PC)

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"          # Windows: .venv\Scripts\pip install -e ".[dev]"
.venv/bin/python -m qumus_lab.launcher --demo
# open http://127.0.0.1:8780/  (tick "Take control" to move, switch or heat simulated devices)
.venv/bin/python -m qumus_lab.probe.cli --demo l1
.venv/bin/python -m pytest -q
```

`--demo` runs the *same drivers* against byte-level instrument emulators, so the demo exercises the
code that will talk to the real instruments.

## On the lab PC (Windows, Python 3.13)

1. `scripts\setup.bat` (creates `.venv`, installs the lab extras: OpenCV, numpy, pythonnet).
2. Check `config\devices.yaml` (COM ports, Kinesis serials, Dracal exe path, Uvcham SDK folder).
   Then `scripts\check.bat`: self-check of Python, packages, config, vendor paths, the COM ports
   Windows sees, and a demo start of both services (opens no instrument port). Fix every FAIL line.
3. **L1, read only** (opens ports and queries; nothing moves, nothing is switched or heated):

   ```bat
   scripts\probe.bat ports          :: COM ports Windows sees vs devices.yaml (opens nothing)
   scripts\probe.bat read arm_left  :: one device
   scripts\probe.bat l1             :: every device of both modules, report in runs\real-lab\probe\
   ```

4. **L2, one actuator at a time** (asks Enter before each step; exfoliation module first, then stacking,
   each in the same order: cameras, switches, motion, heater last. Every move is followed by its move back.
   Both arms' Z tests: +10 mm then -10 mm,
   configured by each arm's `probe_z_jog_max_mm` in `config/limits.yaml`; ensure 10 mm clearance.
   Tape gantry X: -10 mm first then +10 mm back (`probe.gantry_x_first_sign`). Tape gantry Z: +5 mm first
   then -5 mm back (`probe.gantry_z_l2_mm`, `probe.gantry_z_first_sign`): observe whether Z+ is up or down.
   Other arm axes/stage caps: 0.5 mm. Stamp Z: -5 mm then +5 mm (other stamp axes: 0.1 mm).
   Focus: -5 mm then +5 mm, with operator-confirmed clearance; expected travel time about 30 s each way.
   Switches turn themselves off after <= 10 s, first heats <= 40 C;
   exfoliation test: 40 C at 20 V, transfer test: 40 C at 15 V (per-heater `probe_max_volts`),
   with a mandatory timeout):

   ```bat
   scripts\probe.bat switch exfoliation_vacuum on
   scripts\probe.bat jog arm_left z 0.5
   scripts\probe.bat heat exfoliation_heater 40 --timeout 300 --volts 20
   scripts\probe.bat l2             :: guided walk through both modules
   ```

   During L2, `s` skips the current device and its remaining steps. After a command, answer `y` if
   the physical action was correct, `n` if there is a problem and the device is stationary/safe,
   or `q` to quit. An `n`, connection failure, query failure, or refused command is recorded;
   the remaining tests for that device (including its return move) are skipped and other devices
   continue with confirmation. Unknown outcomes, timeouts, stop requests, and safety locks still
   stop the walk. Each run prints a summary and saves a separate `*-l2-report.json` under
   `runs/real-lab/probe/`. Software success alone does not mean the physical test passed.
   Interactive Windows L2 opens each saved camera image in the default image viewer. It tests both desk
   cameras and the microscope camera; focus moves include before/after microscope images. Return to the
   terminal to answer the observation prompt. A heater test succeeds only after reaching its target;
   a timeout below the target is a failed test, even if starting the heat command succeeded.

   Ctrl+C at any time = stop every axis and switch heaters off. Every step is logged to
   `runs\real-lab\probe\<date>-probe.jsonl`.

5. Debug page: `scripts\start-lab.bat` (real) or `scripts\start-demo.bat`, then
   http://127.0.0.1:8780/. STOP ALL is the red button at the bottom and needs no control.

Real motion to a named point (`go_to_point`) stays refused until that point is measured on the bench
(`source: measured` in `config/points.yaml`, test level L3). v1 coordinates are only starting guesses.

After using an arm's physical motor-release button and moving it by hand, re-enable the motors and wait
until it is stationary, with the sample secured. Click **Resume after hand move** on that arm's dashboard
card and confirm. This reopens only its serial connection and reads the controller's current XYZ; it
clears old typed targets and the selected named destination. It sends no motor-enable, home, suction or
movement command, and does not retry an earlier command. Existing fault locks remain: after inspecting
the instrument, use **Unlock** separately. Recovery failures or a detected controller reset leave the
pose unknown and require a bench check; this is not automatic calibration or physical-position verification.
The ordinary read button does not reopen a disconnected arm port. If a final position query fails after
M400 acknowledged completion, the action reports a readback failure instead of success: do not repeat the
move/turn. Inspect the instrument and use the read-only recovery button. Query errors include a bounded
summary of received lines (or "no bytes") to distinguish an empty response from an unexpected format.

For rotary-module communication faults, local-only `arm_diagnostics {device}` reads the current
tool module (`M888` without parameters) and controller firmware (`M115`). It queries rotary firmware
(`M2103`) only if this connection observed rotary initialization and the current module is still
ROTARY; otherwise it reports the query as skipped. Saved module selection alone does not prove the
rotary UART was initialized after a reset. Diagnostics never initializes, selects a module, turns the
nozzle, changes suction, reconnects or clears a fault lock. Rotary setup/turn failures invalidate the
cached pose and nozzle counters and lock the module as outcome unknown. Do not automatically restore
the pump module: module selection can itself move XYZ. Readback does not verify the pump tool frame.

## Remote work

- **Watch** from another computer on the university network or VPN: the launcher also serves a
  view-only page on port 8790 (three live camera pictures and the readings; GET only, no command,
  stop, lease or unlock route; needs the access key). The link with the key is printed at start and
  saved in `runs\real-lab\viewer-url.txt`. `--viewer-host 127.0.0.1` or `--no-viewer` keeps it local.
- **Control** only on the lab PC itself (e.g. through AnyDesk): the debug page and the module services stay on
  127.0.0.1. The debug page also shows the live camera pictures.
- **Update** with `scripts\update.bat`: git pull main, self-check, restart the running services in the
  same mode. It refuses (exit code 2) while a module is busy, locked, heating, has a switch on, or
  someone holds control, and leaves the services alone if the pull or the self-check fails.

- **No admin rights needed**: the venv lives in the repo, loopback traffic is not filtered by the Windows
  firewall. Only reaching port 8790 from another computer needs an inbound firewall rule (admin); without
  it, watch the cameras on the debug page through the remote desktop session.

Chinese guide: [docs/remote.zh.md](docs/remote.zh.md).

## Layout

```
config/            devices.yaml (ports), points.yaml (coordinates), limits.yaml (gate limits)
qumus_lab/
  transport/       real serial (pyserial, lazy) and fake serial ports
  drivers/         one file per instrument kind, generic operations only
  safety/gate.py   SafetyGate
  modules/         actions per module (compose driver operations + named points)
  service/         contract v1 core and HTTP layer
  probe/cli.py     L1-L2 probe
  selfcheck.py     lab PC self-check (scripts\check.bat)
  state/           qumus.db tables (device / sample / event / zone); scripts\state.bat to look
  safety/zones.py  middle-board occupancy lock
  sim/             instrument emulators and the simulated world for --demo
  web/             debug page
  launcher.py      starts both services + debug page in one process
scripts/           Windows .bat wrappers
tests/             byte-for-byte v1 comparison, contract behaviour, probe, config cites
docs/              architecture, contract, v1 mapping, open questions, debug page design
```

**Lab PC step by step (Chinese): [docs/l1-l2-guide.zh.md](docs/l1-l2-guide.zh.md).**

Docs: [architecture](docs/architecture.md), [contract](docs/contract.md),
[v1 mapping and hazards](docs/v1-mapping.md), [open questions](docs/open-questions.md),
[debug page design](docs/debug-page-design.md), [lab state and middle-board lock](docs/lab-state.md).
L3 measurement sheet (Chinese): [docs/l3-measurements.zh.md](docs/l3-measurements.zh.md).
L3 measuring plan for the bench, 2026-12-04 (Chinese, one page, opens offline in a browser; per point the value in use now
and a box for this reading): [docs/l3-plan.html](docs/l3-plan.html). Readings stay in that browser; "复制填好的读数" copies them.
