# Instrument service contract v1 (qumus-lab implementation)

The two module services follow the shared *instrument service contract v1* (the rules written for the
labmate's reactor services, ADR 0001). This page says what the shared contract requires, what this repo
adds, and the actions each module offers. The agent (papaya2003/qumus-agent) should treat each module as
one independent service.

| Module | Base URL |
| --- | --- |
| exfoliation | `http://127.0.0.1:8781/api/` |
| stacking | `http://127.0.0.1:8782/api/` |
| debug page (both, same API) | `http://127.0.0.1:8780/m/<module>/api/` |

## Contract 2 (next to v1)

Contract 2 (papaya2003/lab-contract `spec/contract-2.md`, decision 0008, approved by Jialei) is served
next to the v1 routes by `qumus_lab/service/contract2.py` on both module ports (8781, 8782). The modules of
one qumus-lab process are one **station**:

| Route | Meaning |
|---|---|
| `GET /api/station` | entry: services `exfoliation/`, `stacking/`, `boot_id` |
| `GET /<module>/api/describe` | command specs (units, `deadline_s`, `lease`, `hazard`, ...), `lease.duration_s`, `orphan_timeout_s` |
| `GET /<module>/api/state` | flat state; devices, zones and jobs under `readings` |
| `GET /<module>/api/events?since=&limit=` | events with `kind` |
| `POST`/`DELETE /<module>/api/lease` | take or renew (`renew_only: true`) / release |
| `POST /<module>/api/command` | `{command_id, action, params, deadline_s?}`; 202, duplicate, `id_reused` |
| `GET /<module>/api/commands/<id>` | command record (last 500 of this boot) |
| `GET /<module>/api/jobs/<run_id>` | jobs profile (the same run store as `/api/records`) |
| `POST /<module>/api/stop` | any client, no lease; `{wait_s, heat_off?}` |

Header `X-Lab-Client`; errors `{"error": {code, message, retry}}`. Who is local is decided as for v1: the
module ports never trust loopback, so `local_only` commands answer 403 `local_only` there. `heat` and
`set_initial_temp` are listed as motion with hazard `heat`; jobs as motion with a 48 h deadline. Records and
`put_records` stay on v1 until the contract 2 records profile. Check a running lab (demo only) with
lab-contract's `python -m conformance --demo http://127.0.0.1:8782/`; `tests/test_contract2.py` runs it when
a lab-contract checkout is found (beside this repository or `LAB_CONTRACT`).

## Rules

- **One commander at a time.** A client takes the lease with `POST heartbeat` and keeps it by
  heartbeating at least every `lease_seconds` (3 s). Without the lease, only actions marked
  `any_client` (reads, capture, heat_off) and `stop` are accepted.
- **Lease expiry stops motion.** When the holder stops heartbeating, the service stops every motion
  device of the module. Heaters keep running under their own mandatory timeout, and they are
  switched off after `orphan_timeout_s` (600 s) with no lease holder at all.
- **Stop works for anyone.** `POST stop` needs no lease and is never refused.
- **Unknown outcome locks.** If a command can not tell whether the instrument did what was asked
  (no reply, timeout during motion, a stop that can not be confirmed), the module is `locked` with a
  `fault`, the command is never retried, and every motion/switch/heat command is refused with `409`
  until a person unlocks it on the lab PC. `heat_off` is still accepted while locked [Q]. A heater off
  that can not be confirmed also locks (`fault.code` `heat_off_unconfirmed`).
- **A stop is not lost.** `stop` latches in every motion driver of the module until the next command is
  accepted; a driver refuses to send a motion command while the latch is set. An action interrupted
  this way finishes with `result: stopped`.
- **Client name.** Every POST carries `X-Qumus-Client: <name>` (1 to 128 printable ASCII).
- **JSON only.** POST bodies are JSON objects with `Content-Type: application/json`.

## Endpoints

| Method | Path | Body | Reply |
| --- | --- | --- | --- |
| GET | `describe` | | service, version, `contract: 1`, module, demo, client_header, lease_seconds, on_lease_expiry, zones, devices, commands |
| GET | `state` | | see below |
| GET | `events?since=<seq>` | | `{events: [{seq, ts_unix, level, message, fields}], next}` |
| POST | `heartbeat` | `{}` | takes or keeps the lease; `409` if another client holds it |
| POST | `renew` | `{}` | keeps the lease; `409` if the caller does not hold it |
| POST | `release` | `{}` | gives the lease back (motion is not stopped) |
| POST | `command` | `{"action": "...", ...params, "command_id"?: "..."}` | `202 {command_id, state}` |
| POST | `stop` | `{"wait_s": 0..15, "heat_off"?: bool}` | `{stop: confirmed / pending / unconfirmed, state}` |
| POST | `unlock` | `{}` | local only: clears `locked` and `fault` |
| GET | `images/<image_id>` | | [Q] the JPEG/PNG of a `capture` |

`state`:

```json
{
  "seq": 812, "ts_unix": 1794100000.12, "demo": true, "connected": true,
  "busy": false, "busy_action": null,
  "locked": false, "fault": null,
  "lease": {"holder": "qumus-agent", "remaining_s": 2.4},
  "last_command": {"id": "c-...", "action": "jog", "client": "qumus-agent",
                   "result": "ok", "message": "", "finished_at": 1794099999.8, "output": {}},
  "devices": {"arm_left": {"connected": true, "x_mm": 0.0, "y_mm": 220.0, "z_mm": 95.0, "...": "..."}},
  "zones": {"middle_board": {"holder": "arm_left", "since_unix": 1794100000.0, "inside": ["arm_left"]}}
}
```

`last_command.result` is `ok`, `failed`, `rejected` or `stopped`. A command is accepted (`202`) before it
runs; the agent polls `state` (or `events`) for the result. Checks that can be done without moving
(parameter ranges, caps, unmeasured points, heater limits, lease, busy, locked) run before `202`, so a
refusal comes back at once.

## Errors

An arm may acknowledge motion completion (M400) but fail its final M114 position query. This reports a
readback failure, not `ok`, with an explicit instruction not to repeat the motion. The failed link and
cached XYZ are invalidated. A leading `ok` without XYZ is not accepted as a position reply; query failures
include a bounded received-line summary. Read-only recovery never replays the move or turn.

Rotary setup/turn firmware failures leave the tool frame and physical outcome uncertain, including
XYZ motion queued by module selection. The driver invalidates XYZ and nozzle counters and raises
outcome unknown, retaining the existing service lock behavior. It never restores a module in an error
handler. An acknowledged completion followed only by a missing position query retains the separate
readback-failure behavior above.

| Status | When |
| --- | --- |
| 400 | bad JSON, unknown action, missing or out-of-range parameter, a SafetyGate cap |
| 403 | a `local_only` action or `unlock` on a module port (8781/8782, any address) or from a non-loopback address on the debug page port |
| 404 | no such route or image |
| 409 | no lease, lease held by someone else, busy, locked, unmeasured point in real mode, power supply owned by the other heater, zone held by the other arm or not taken |
| 415 | POST without `Content-Type: application/json` |
| 503 | device not connected |

The brief mentioned `422` for bad parameters; the shared ADR says `400`, and we follow the ADR.

## Actions

Flags: **M** motion (stopped on lease expiry and by `stop`), **A** any client (no lease needed),
**L** local only (the probe, and loopback clients of the debug page 8780 on the lab PC). The module
ports 8781/8782 refuse **L** actions and `unlock` from every address, 127.0.0.1 included: the brain
reaches them through an SSH tunnel, and a tunnelled request arrives from 127.0.0.1, so there the address
proves nothing. Tunnel only 8781/8782, never 8780.

Both modules:

| Action | Params | Flags | What it does |
| --- | --- | --- | --- |
| `read_all` | | A | query every device once |
| `read` | `device` | A | query one device |
| `arm_diagnostics` | `device` | A L | serialized, read-only module (`M888` without P) and controller firmware (`M115`) queries. Rotary firmware (`M2103`) is queried only when this connection observed UART initialization and the current module is ROTARY; otherwise skipped. No initialization, module selection, movement, suction change, reconnect, retry or unlock. Available while locked; retains the lock. |
| `reconnect_arm` | `device, confirmed_stopped: true` | A L | after the operator confirms motors re-enabled, arm stationary and sample secured: close/reopen one arm port and query M114 only. Serialized with other module work; refuses while busy/moving. Available while locked, but never clears the lock, homes, enables motors or retries motion. Reset/untrusted poses fail recovery and leave coordinates unknown. |
| `home_query` | | A | which devices know their position (never homes) |
| `capture` | `camera` | A | one picture, returns `image_id` |
| `go_to_point` | `point` (`<device>.<name>` from points.yaml) | M | move to a named point; real mode needs `source: measured`. Both arms use the configured travel-ring strategy: lift clear of the starting surface, retract to the ring, walk its waypoints, approach the destination and lower vertically. Their XY rings match (about 230 mm radius); left ring Z95, operator-specified right ring Z140. Right-arm ring reach and clearance still require bench verification. |
| `jog` | `device, axis, mm` | M L | small relative move, capped (arm/stage/gantry 0.5 mm, stamp 0.1 mm, focus 0.05 mm) |
| `move_axis` | `device, axis, target` | M L | [Q] one axis to a typed position (mm; focus um), no distance cap for arm, stage, gantry and stamp rail since 2026-11-13 (stamp x/y 1 mm, focus 500 um; axis ranges still apply); stamp z and arm z down keep the jog cap while the arm's `min_z_mm` is unknown |
| `move_xyz` | `device, x, y, z` | M L | [Q] one coordinated arm target in mm, sent as one G-code move; uses the same per-axis caps and minimum Z check as `move_axis`. No automatic lift or detour; named-point travel routes remain on `go_to_point`. |
| `arm_suction` | `device, on` | | arm nozzle suction (v1 M888 P2 + M1000 / M1003) |
| `rotate_nozzle` | `device, deg` | M | arm nozzle rotation (v1 M2101) |
| `set_switch` | `device, on, auto_off_s?` | L | relay on/off; `on` turns itself off after <= 10 s |
| `heat` | `device, target_c, timeout_s, volts?` | | heat with a mandatory timeout; unmeasured heaters in real mode: <= 40 C at <= 6.5 V |
| `heat_off` | `device` | A | heater output and relay off; also accepted while the module is locked |

Zones (both modules; the middle board is shared by the two arms, see [lab-state.md](lab-state.md)):

| Action | Params | Flags | What it does |
| --- | --- | --- | --- |
| `zone_acquire` | `zone, device` | | take the zone for an arm; 409 if the other arm holds it |
| `zone_release` | `zone, device` | | give it back; 409 while the arm is inside (a move to a point outside releases it automatically) |
| `zone_clear` | `zone` | A L | a person checked the bench: no arm is in the zone |

`go_to_point` to a point inside a zone answers 409 unless the arm holds that zone.

Right-board chip/stamp moves within the same area use operator-confirmed local Z30: finish a vertical
adjustment at the starting XY (up or down), traverse at Z30, then descend. Source/target approach heights
remain minimum clearances. Cross-area moves continue to use the Z140 ring; stage/holder approaches are
unchanged. The five stamp-slot XYZ values remain sketches, not measurements.

Exfoliation only: `apply_tape` (M), `peel_tape {speed}` (M, 50 to 500 mm/min), `advance_tape {deg}`
(M, real-mode cap 10 deg before L3), `gantry_power {on}`.

Stacking only: `set_objective {objective: 5|10|20|100}` (M), `focus_by {um}` (M, real-mode cap 50 um
before L3).

L4 actions (single v1 molecule-level sequences; real mode needs measured points, see
[l4-l6.zh.md](l4-l6.zh.md)), all **M**:

- exfoliation: `load_chip`, `load_carrier`, `unload_chip`, `unload_carrier`, `massage`,
  `exfoliate_on_stage`, `prepare_mother_tape`, `exfoliate_chip`, `clear_exfoliation_stage`
- stacking: `place_chip_on_stage`, `store_chip`, `load_stamp`, `initialize_stamp`, `remove_stamp`,
  `recycle_stamp`, `set_initial_temp`, `adjust_touching_point`, `pick_up`, `drop_down`, `scan_chip`,
  `revisit_flake`, `go_to_flake`, `go_to_target`, `check_pickup`, `record_device`; `transfer_heat_off`

L5 jobs (whole flows, `"job": true` in describe; names and parameters of the simulated lab):

| Module | Jobs |
| --- | --- |
| exfoliation | `exfoliate_chips`, `cool_experiment_stages`, `inspect_bench` |
| stacking | `place_chip_on_transfer_stage`, `search_chip`, `revisit_chip`, `stack_device`, `cool_experiment_stages`, `inspect_bench` |

- A job command answers `202 {command_id, run_id, result: {run_id, flow}, state}` at once;
  `last_command.data.run_id` holds the same id. The run row is in `GET records` from that moment.
- One motion job or command at a time per module; more jobs queue (run status `queued`). `stop` and
  lease expiry cancel the running job at its next check and the queued ones.
- `job_status {run_id}` (A) → `{run_id, flow, status, done, result, error, workflow, steps, module}`;
  `job_cancel {run_id}` (A).
- Parameters the lab does not use yet (e.g. `press_depth_mm`) are accepted and listed in the result
  under `ignored`. `stack_device` refuses temperatures other than the v1 ones (90 / 155 / 170 C).
- `cool_experiment_stages` and `inspect_bench` act on the module they are sent to (its own heater /
  desk camera). The simulated lab runs both on stacking only; see open-questions.md.

The exact parameter schemas (JSON Schema per action) are in `GET describe` under `commands`.

## Records (brain <-> lab) [Q]

Same shapes as qumus-simlab `docs/interface.md` and the brain's RunStore:

- `GET /api/records?since=<seq>&limit=<n≤2000>` → `{changes: [{seq, table, key, row}], next, head,
  lab_id}`; tables `sample` (key id), `reservation` (`<kind>:<key>`), `run` (run id), `step`
  (`<run_id>:<seq>`), `event` (lab events whose kind starts with job., step., sample., safety., lab.).
  `row: null` = deleted. Start again from 0 when `lab_id` changes. Both module ports answer the same feed.
- `put_records` (A, accepted while busy): `project` (one `{id, name, state}` or a list), `samples`
  (rows upserted as given), `removed_samples` (ids), `reservations` (rows; `released: true` removes),
  `instructions` (accepted, not stored). The changed rows come back through the feed.
- qumus.db on the lab PC is the lab's own store; the brain keeps its own. No shared files: the same
  calls work on one computer and across an SSH tunnel; only the URL changes.

## Extensions marked [Q]

These are additions beyond the shared contract, kept so that the shared spec can adopt or reject them:

- `stop` accepts `heat_off: true` to also switch the module's heaters off (STOP ALL on the debug page
  uses it).
- `GET images/<image_id>` returns a captured picture, so a client does not need file access.
- `unlock` is a `local_only` endpoint: only a person on the lab PC can clear a lock.
- `heat_off` is accepted while the module is locked (switching heat off must always be possible).
- `describe` adds `module`, and each command adds `motion`, `any_client`, `local_only`,
  `allowed_when_locked`, `description`.
  `describe.zones` is the list of zone names (as the shared contract), and `state.zones` adds each
  zone's holder.
- Each finished command is written to the device table of qumus.db before `last_command` shows it.
- `set_switch` and `jog` are `local_only` probe tools. The agent's switching (vacuum held for minutes)
  and long moves will be separate L3 actions once the bench is measured.
