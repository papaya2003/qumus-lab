# Open questions (only the lab PC or Jialei can answer)

Each item says what the code does now, so nothing waits on the answer. Check them during L1-L2 and
update `config/` (and this page) with what the bench shows.

Current bench status and operator-requested settings: [2026-11-08 handoff](handoff-2026-11-08.md).
The tested motions have operator feedback, but this is not complete calibration of all devices/axes.

## Before L1 (ports and identities)

1. **COM ports.** `devices.yaml` uses the v1 numbers (arm left COM7, arm right COM23, supply COM8,
   relays COM4/13/14/15/17/18, reels COM3, gantry COM22, stage COM9, rail COM19, turret COM10,
   focus COM11). Windows may have renumbered them. `probe ports` lists what Windows sees next to the
   config without opening anything.
2. **Kinesis x/y serials.** We use `common/hardware/defaults.py` (x 26007081, y 26007120). A second
   copy in v1 (`agents/processing_agent/workflows/__init__.py`) swaps them. A 0.05 mm jog on each axis
   at L2 will show which is which.
3. **Cameras.** Desk cameras are OpenCV index 0 (left) and 2 (right) as in v1; the microscope camera
   is Uvcham index 0. If OpenCV also sees the microscope camera, the indexes shift. L1 `capture`
   shows which picture comes from which camera.
4. **Thermometer serials.** Exfoliation heater E30559, transfer heater E30753, read through the Dracal
   exe at the path in `devices.yaml`.

## L1 (read only)

5. **Arm on connect.** Opening the port may reset the arm (DTR). We send only `M114`; if the board
   printed a boot banner or reports X0 Y0 Z0, the pose is marked `pose_trusted: false`. v1 never homed
   the arms; we do not home either. Does the arm need homing after power-on?
6. **Relay replies.** We wait up to 0.5 s (`reply_timeout_s`) for a reply to `AT+CH1=1/0` and count anything with `OK`, the
   channel word or the asked state as confirmed. No reply = unknown outcome = module locked. If the
   relays never answer, set `expect_reply: false` per relay (then the switch is "sent, not confirmed").
7. **TP3005P.** v1 writes a literal `/n` (slash n), not a newline, after each command; we copy it
   byte for byte. Does the supply accept it, and does `VOUT1?` answer? (The reading is used only as
   a check.)
8. **Turret.** v1 sent `cRDC<n>\r` and never read the `oRDC` reply; we record it if it comes but do not
   require it (`expect_reply: false`).
9. **Focus position.** TMCL has a position query (GAP), but v1 never used it; our focus position is a
   software estimate from zero at connect, as in v1. Worth adding GAP after L2.

## L2 (one actuator at a time)

10. **Arms have no stop command.** v1 has none. Stopping a moving arm returns `unconfirmed` and locks
    the module. Does the firmware support `M410` or a quick-stop? If yes, add `stop_gcode` in config.
11. **Arm workspace.** `min_z_mm` is unknown for both arms, so real `go_to_point` stays refused (also
    because no point is measured). Measure the safe Z and the slot points at L3.
12. **Stage x/y range.** v1 had no x/y limits for the KZ-100 stage; the rail is 0 to 120 mm. Measure
    the x/y travel before any move larger than the 0.5 mm jog.
13. **Reels.** Degrees per mm of tape are not known; `advance_tape` is capped at 10 deg in real mode.
14. **Gantry.** `M410` (quick stop) is untested on this Marlin. v1's gantry homing sequence is not
    ported; `apply_tape` / `peel_tape` use the v1 relative arcs and need a known start point.
    Real jogs still fail physically after restoring v1 motor-enable/pacing and fixing reply consumption.
    Compare current front-panel/v1 behavior and actual serial exchanges before calling this resolved.
15. **Stamp vacuum** is `safe_state_on`: stop and STOP ALL leave it on so a held stamp does not drop.
    Correct?

## Heaters

16. **First heats.** v1 boosts at 27 V until the target. At low targets (30 to 40 C) that overshoots,
    so in real mode an unmeasured heater runs `until` at <= 40 C with a timeout. At the operator's
    request, the exfoliation heater now permits 15 V; the transfer heater remains capped at 6.5 V.
    The exfoliation test at 15 V reached 38.12 C before its 300 s timeout, not the 40 C target.
    Its curve and warm-up performance remain uncalibrated.
17. **Transfer heater** has only one v1 hold point (155 C at 16.0 V). Other targets have no hold
    voltage until measured.
18. **Crash while heating.** If the PC or Python dies while the supply is on, nothing in software can
    switch it off until the next start (at connect, a supply that is on with no heater driving it is
    switched off). A hardware timer or thermal fuse on the supply line is still recommended. Closing the
    console window or `taskkill` is a crash in this sense; only Ctrl+C runs safe_state.
19. **Orphan timeout** is 600 s: a heater keeps its own timeout while the agent reconnects, but with no
    lease holder for 10 minutes it is switched off. Is 10 minutes right?

## Software and repo

Found in the 11-08 safety self-review and not changed (see `tests/test_fault_injection.py` for what was):
- `focus_by` sends the TMCL move and returns at once, so a lease expiry during a long focus move does not
  stop it. The operator-requested cap is now 5000 um (5 mm), so do not rely on the old 50 um cap to
  keep this short. Interactive L2 waits the estimated travel time before its after image, but this
  does not implement closed-loop service-level completion. That still needs the GAP query (item 9).

20. **Both modules in one process** (shared supply on COM8, Windows COM ports are exclusive). Each
    module still has its own port, lease and lock. OK, or should the supply move to its own service?
21. **`set_switch`, `jog` and `move_axis` are local only** (probe and debug page on the lab PC), with switches
    turning off after <= 10 s. The agent will need L3 actions that hold vacuum for minutes; they come
    after the bench is measured.
22. **Middle-board lock** covers the slot points S1-S14 of both arms (`config/points.yaml` `zones:`).
    Are there other places both arms reach (the hand-over route, the stage edges)? Restart
    reconciliation of `qumus.db` and the camera freshness limit (10 min proposed) are still open.
23. **Default branch.** The branch was pushed before `main` existed, so GitHub may show it as the
    default. Set the default branch to `main` in the repo settings.
24. **Fonts.** The debug page loads Barlow from Google Fonts; offline it falls back to Segoe UI.
25. **Bad parameters** return `400` (shared ADR) rather than `422` (the brief).

## L4-L6 (11-10, demo only)

- **Rotary-module internal communication (2026-12-04).** The controller can report internal UART
  timeouts and a front-module command failure during nozzle setup/rotation. A normal XYZ query does
  not verify the rotary link or restore the pump tool frame. The driver now treats rotary firmware
  errors as outcome unknown, invalidates cached coordinates/counters and retains a fault lock.
  Local read-only diagnostics report the selected module and controller firmware; rotary firmware
  is queried only after initialization was observed in the same connection. The manufacturer source
  initializes the UART in module selection/M2100, not M2103, so a saved ROTARY setting is insufficient
  to justify that query after reconnecting. Physical cause and controlled recovery remain open;
  fake-serial tests cannot establish cable integrity, power or servo health.

- **Arm completion readback (2026-12-04).** Event history showed a right-arm 15-degree nozzle turn
  reported `ok`, followed by a disconnected arm with `M114 gave no position`; subsequent Read commands
  were refused without querying the port. The completion helper had swallowed the final read failure.
  It now reports the readback failure and warns not to repeat the motion. A parser regression also
  reproduces an early `ok` arriving before XYZ: the reader now waits for position data, without retrying
  the query. Errors include bounded raw reply lines. This synthetic case does not establish the cause
  of the bench's missing reply; distinguishing USB/firmware silence from reply framing remains open.

- **Right-board stamp transfers (2026-12-04).** The operator reported that stamp 5 to stamp 4 requested
  (216.5, 35, 150), which firmware refused. The operator confirmed Z30 clears the stamps and fixtures.
  All five stamp approaches now use Z30, like the chip slots. A same-board move first settles vertically
  at this local height even from a high start, avoiding the old planner's preservation of Z150 during XY.
  Cross-area travel keeps the Z140 ring. Stamp loading uses the ring and turns at park before approaching
  the holder, rather than moving directly from the lowered board approach to the legacy stamp-via point.
  Fake-serial regression first reproduced the rejection on the old configuration; the new physical
  path still requires bench verification. No slot XYZ was newly marked measured.

- **Hand adjustment and serial recovery (2026-12-04).** The operator reported a WriteFile/Windows error 22
  after using the arm's physical motor-release button, dragging it, and re-enabling the motors. Reopening
  the backend connection restored the right arm's position query (4.58, 229.55, 136.51); no motion was
  retried. This does not establish whether the button resets USB. The dashboard now provides an
  operator-confirmed, read-only per-arm reconnection action, with existing fault locks retained.
  Fake-serial tests cover stale handles, failed recovery and no motion replay. Verification of the
  physical-button workflow with this new action remains open, including coordinate/reference agreement
  after a reset; never assume that M114 alone proves the physical reference is unchanged.

- **Right-arm stage clearance (2026-12-04).** The operator reported that a `stage_chip` to `right_chip_*`
  named move hit the stage without visible damage and confirmed the arm was stationary. Z140 is above
  the stage; the operator requested Z150 (10 mm more), with the vertical lift completed before XY.
  This was first implemented as a Z150 clearance plane. The operator then requested the left arm's
  ring strategy with the same ~230 mm XY radius and explicitly selected right-arm ring Z140
  (Z130 placement point + 10 mm). Right `park` is now (0, 230, 140), and four additional ring points
  share the left ring's XY coordinates, all `source: operator`, not `measured`. Physical verification
  of right-arm reach and every ring transition remains open; no successful demo run proves clearance.

- Image direction and optical centre (stage +x moves the picture which way? which pixel is the axis?).
  `ops/stacking.py IMAGE_SIGN`, L3 row `microscope_camera.centre`.
- Did v1's 10x use 0.365 um/px (code) or 5x/2? The port assumes 5x/2 = 0.365.
- `cool_experiment_stages` / `inspect_bench`: the sim lab runs them on stacking for both stages; here each
  module handles its own heater / desk camera. Brain thread to decide (send to both, or move them).
- Job controls beyond `job_cancel` / `job_status` (retry, resume, reverify, review_waiting) are not built.
- The flake detector is a placeholder; Edward's replaces it (docs/vision.md).
- Drop target is "mm from the chip centre": corner detection and the GDS target are not built.
