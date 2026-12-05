"""G-code robot arm (left = exfoliation, right = stacking).

Wire format taken from v1 common/hardware/robot_arm_controller.py (commands end with CR LF, the
controller answers ``ok``; ``M888`` lines get no ``ok``). Only generic operations live here:
move_to / get_pose / set_vacuum / release_item / rotate_nozzle / dwell / finish_moves.
Named places (stage, slots, park) are in config/points.yaml, not in code.

Changed on purpose versus v1 (hazards):
- connect() sends only ``M114`` (v1 sent G21, G90 and M17 on connect).
- the unit/absolute mode (G21, G90) is sent once before the first move of a connection.
- every move needs an explicit feed; there is no default F5000.
- a move or switch with no reply raises OutcomeUnknown (v1 printed and carried on).
"""

from __future__ import annotations

import re
import time

from ..transport.serial_port import PortSpec
from .base import Device, FirmwareError, Interrupted, NoReply, OutcomeUnknown, Refused, fmt_num

OK_RE = re.compile(r"\bok\b", re.IGNORECASE)
ERR_RE = re.compile(r"(?:^|[\r\n])(?:error|alarm|unknown command|!!)|beyond limit", re.IGNORECASE)
# The DexArm refuses a target outside its reach with "XY beyond limit....." and then still answers "ok"; the
# arm does not move (bench, 2026-11-14: G0 X0 Y220 Z95 refused, X0 Y223 Z95 accepted). Without this the move
# looked successful.
LIMIT_RE = re.compile(r"beyond limit", re.IGNORECASE)
POSE_RE = re.compile(r"X:([\-\d\.]+)\s+Y:([\-\d\.]+)\s+Z:([\-\d\.]+)")
BOOT_RE = re.compile(r"start|marlin|grbl", re.IGNORECASE)
MODULE_RE = re.compile(r"the current module (?:is|maybe) ([^\r\n!]+)", re.IGNORECASE)
ROTARY_VERSION_RE = re.compile(r"Rotary Firmware (V\d+\.\d+\.\d+|Read Failed)", re.IGNORECASE)
FIRMWARE_RE = re.compile(r"FIRMWARE_NAME:([^\r\n]+)", re.IGNORECASE)
NO_OK_PREFIXES = ("M888",)  # v1 robot_arm_controller.py:15


class GcodeArm(Device):
    kind = "arm"
    fields = {"x_mm": "mm", "y_mm": "mm", "z_mm": "mm", "nozzle_turned_deg": "deg", "nozzle_since_pick_deg": "deg",
              "vacuum_on": "bool",
              "pose_trusted": "bool", "moving": "bool"}

    def __init__(self, device_id: str, cfg: dict, serial_factory):
        super().__init__(device_id, cfg)
        self.spec = PortSpec.from_config(cfg["port"])
        self.factory = serial_factory
        self.ser = None
        self.reply_timeout_s = float(cfg.get("reply_timeout_s", 2.0))
        self.open_settle_s = float(cfg.get("open_settle_s", 2.0))
        self.stop_gcode: list[str] = list(cfg.get("stop_gcode") or [])
        self.pose: dict[str, float | None] = {"x": None, "y": None, "z": None}
        # The nozzle turns BY an angle (v1 M2101 R is relative) and cannot be read back, so the driver only counts:
        # degrees turned since connecting, and since the last pick (suction on) - the slot angle being measured.
        self.nozzle_turned_deg: float | None = 0.0
        self.nozzle_since_pick_deg: float | None = 0.0
        self._rotary_query_ready = False
        self.vacuum_on: bool | None = None
        self.pose_trusted = False
        self.boot_banner = ""
        self._modes_sent = False
        self.moving = False

    # --- link ----------------------------------------------------------
    def connect(self) -> None:
        with self._lock:
            self.connected = self.pose_trusted = False
            self.pose = dict.fromkeys("xyz")
            self.vacuum_on = None
            self._modes_sent = False
            self._rotary_query_ready = False
            self.nozzle_turned_deg = self.nozzle_since_pick_deg = 0.0
            try:
                self.ser = self.factory.open(self.spec)
                if self.open_settle_s > 0:
                    time.sleep(self.open_settle_s)  # opening may reset the board (DTR); v1 waited 2 s
                self.boot_banner = self.ser.read_all().decode(errors="ignore") if hasattr(self.ser, "read_all") else ""
                self.ser.reset_input_buffer()
                self.connected = True
                self.read()
            except (OSError, NoReply) as exc:
                self._link_failed(exc)
                raise NoReply(f"{self.id}: connection could not be verified ({exc})") from exc
            # A reset board reports X0 Y0 Z0 or prints a banner: its position is not trustworthy.
            p = self.pose
            reset_like = bool(BOOT_RE.search(self.boot_banner)) or (p["x"] == 0 and p["y"] == 0 and p["z"] == 0)
            self.pose_trusted = not reset_like and p["x"] is not None
            self.last_error = None

    def close(self) -> None:
        with self._lock:
            port, self.ser = self.ser, None
            self.connected = self.pose_trusted = False
            self._rotary_query_ready = False
            try:
                if port is not None:
                    port.close()
            finally:
                self.pose = dict.fromkeys("xyz")

    def _link_failed(self, exc: Exception) -> None:
        """Invalidate cached state and dispose the failed handle; never reopen or resend here."""
        self.last_error = f"{type(exc).__name__}: {exc}"
        self.vacuum_on = None
        self.last_read_unix = None
        try:
            self.close()
        except OSError as close_error:
            self.last_error += f"; close failed: {close_error}"

    def reconnect(self) -> dict:
        """Operator-requested close/open/M114 only. No motor enable, home, switch or motion."""
        with self._lock:
            if self.moving:
                raise Refused(f"{self.id}: cannot reconnect while moving")
            try:
                self.close()
            except OSError as exc:
                self._link_failed(exc)
                raise NoReply(f"{self.id}: could not close the old serial handle ({exc})") from exc
            self.connect()
            if not self.pose_trusted:
                exc = NoReply(f"{self.id}: controller reset detected; verify the physical reference before recovery")
                self._link_failed(exc)
                raise exc
            return self.snapshot()

    def _write_line(self, cmd: str) -> None:
        self.ser.reset_input_buffer()
        self.ser.write((cmd.strip() + "\r\n").encode())

    def _wait_ok(self, timeout_s: float) -> str:
        """Wait for ``ok``. ``timeout_s`` is silence: any byte from the controller renews it (v1 rule)."""
        t0 = time.monotonic()
        buf = ""
        while True:
            n = self.ser.in_waiting
            if n:
                buf += self.ser.read(n).decode(errors="ignore")
                t0 = time.monotonic()
                if ERR_RE.search(buf):
                    raise FirmwareError(f"{self.id}: {buf.strip()}")
                if OK_RE.search(buf):
                    return buf
            else:
                if time.monotonic() - t0 > timeout_s:
                    raise NoReply(f"{self.id}: no 'ok' within {timeout_s:.1f} s (got {buf.strip()!r})")
                time.sleep(0.003)

    def send(self, cmd: str, *, actuating: bool = True, timeout_s: float | None = None) -> str:
        """Send one G-code line and wait for ``ok`` (unless it is an M888 line)."""
        with self._lock:
            self.require_connected()
            if cmd.split(" ", 1)[0].upper() in ("G0", "G1", "G2", "G3", "G28"):
                self.check_not_stopped()
            try:
                self._write_line(cmd)
                if cmd.strip().upper().startswith(NO_OK_PREFIXES):
                    return ""
                return self._wait_ok(timeout_s or self.reply_timeout_s)
            except OSError as exc:
                self._link_failed(exc)
                error = OutcomeUnknown if actuating else NoReply
                raise error(f"{self.id}: serial connection lost during {cmd!r}; command not retried ({exc})") from exc
            except NoReply as exc:
                if actuating:
                    raise OutcomeUnknown(f"{exc} after {cmd!r}") from exc
                raise

    # --- reads ---------------------------------------------------------
    def read(self) -> dict:
        with self._lock:
            self.require_connected()
            try:
                self.ser.reset_input_buffer()
                self.ser.write(b"M114\r\n")
                deadline = time.monotonic() + self.reply_timeout_s
                got = None
                received = []
                while time.monotonic() < deadline:
                    if self.ser.in_waiting:
                        line = self.ser.readline().decode(errors="ignore").strip()
                        if len(received) < 3:
                            received.append(line[:160])
                        m = POSE_RE.search(line)
                        if m:
                            got = tuple(float(g) for g in m.groups())
                        # A delayed acknowledgement from the previous command is not an XYZ reply.
                        if got is not None and OK_RE.search(line):
                            break
                    else:
                        time.sleep(0.005)
                if got is None:
                    detail = repr(" | ".join(received)) if received else "no bytes"
                    raise NoReply(f"{self.id}: M114 gave no position; received {detail}")
            except (OSError, NoReply) as exc:
                self._link_failed(exc)
                raise NoReply(f"{self.id}: position query failed; reconnect after checking the arm ({exc})") from exc
            self.pose = {"x": got[0], "y": got[1], "z": got[2]}
            self.stamp_read()
            return self.snapshot()

    def snapshot(self) -> dict:
        return {"x_mm": self.pose["x"], "y_mm": self.pose["y"], "z_mm": self.pose["z"],
                "nozzle_turned_deg": self.nozzle_turned_deg, "nozzle_since_pick_deg": self.nozzle_since_pick_deg,
                "vacuum_on": self.vacuum_on, "pose_trusted": self.pose_trusted,
                "moving": self.moving}

    def _diagnostic_query(self, cmd: str, pattern: re.Pattern, timeout_s: float, *,
                          wait_ok: bool = False) -> tuple[str, str]:
        """Read a fixed diagnostic reply; a stray acknowledgement is not the requested data."""
        self.require_connected()
        try:
            self._write_line(cmd)
            deadline = time.monotonic() + timeout_s
            received = ""
            while time.monotonic() < deadline:
                if self.ser.in_waiting:
                    received += self.ser.read(self.ser.in_waiting).decode(errors="ignore")
                    if len(received) > 4096:
                        raise NoReply(f"{self.id}: {cmd} diagnostic reply exceeded 4096 bytes")
                    if ERR_RE.search(received):
                        raise FirmwareError(f"{self.id}: {cmd}: {received[:480].strip()}")
                    # Wait for the complete line, including when the text arrives in fragments.
                    complete = received[:received.rfind("\n") + 1]
                    match = pattern.search(complete)
                    # M115/M2103 acknowledge after the data. Consume that acknowledgement so
                    # it cannot be mistaken for the next command's completion. M888 has none.
                    if match and (not wait_ok or re.search(r"(?im)^ok\b", complete[match.end():])):
                        return match.group(1).strip(), received[:480].strip()
                else:
                    time.sleep(0.005)
            raise NoReply(f"{self.id}: {cmd} gave no diagnostic data; received {received[:480]!r}; not retried")
        except OSError as exc:
            self._link_failed(exc)
            raise NoReply(f"{self.id}: diagnostic connection failed; not retried ({exc})") from exc

    def read_rotary_status(self) -> dict:
        """Query module and rotary firmware only; never select a module or initialize the servo.

        Manufacturer protocol: manual.rotrics.com/get-start/rotary-module (M2103),
        Marlin_For_DexArm: Marlin/src/gcode/control/M_dexarm.cpp (M888 without P).
        M2103 reads the servo register without initializing its UART. Query it only after
        this connection observed initialization, with ROTARY still selected. Saved module
        selection alone does not prove the UART was initialized after a controller reset.
        """
        with self._lock:
            if self.moving:
                raise Refused(f"{self.id}: cannot diagnose while moving")
            module, _ = self._diagnostic_query("M888", MODULE_RE, self.reply_timeout_s)
            firmware, _ = self._diagnostic_query("M115", FIRMWARE_RE, self.reply_timeout_s, wait_ok=True)
            out = {"module": module.upper(), "controller_firmware": firmware, "rotary_firmware": None}
            if module.upper() != "ROTARY" or not self._rotary_query_ready:
                return {**out, "rotary_query": "skipped: rotary UART initialization not established in this "
                        "connection or current module is not ROTARY; no initialization or module change sent"}
            # Manufacturer M2103 can spend two seconds waiting for its internal UART, then 100 ms.
            version, reply = self._diagnostic_query("M2103", ROTARY_VERSION_RE, self.reply_timeout_s + 0.5, wait_ok=True)
            if version.lower() == "read failed":
                raise NoReply(f"{self.id}: ROTARY module firmware query failed; received {reply!r}; not retried")
            return {**out, "rotary_firmware": version, "rotary_query": "ok"}

    # --- generic operations ---------------------------------------------
    def _ensure_modes(self) -> None:
        if not self._modes_sent:
            self.send("G21")  # millimetres
            self.send("G90")  # absolute
            self._modes_sent = True

    def move_to(self, x: float | None, y: float | None, z: float | None, feed: float, *,
                linear: bool = False, wait: bool = True) -> dict:
        """Move to an absolute pose in the arm's own frame. Omitted axes stay where they are."""
        if feed is None or float(feed) <= 0:
            raise Refused("feed (mm/min) is required")
        parts = ["G1" if linear else "G0"]
        for name, v in (("X", x), ("Y", y), ("Z", z)):
            if v is not None:
                parts.append(f"{name}{fmt_num(v)}")
        parts.append(f"F{fmt_num(feed)}")
        with self._lock:
            self._ensure_modes()
            dist = self._distance(x, y, z)
            self.moving = True
            try:
                try:
                    self.send(" ".join(parts))
                except FirmwareError as exc:
                    if LIMIT_RE.search(str(exc)):
                        target = " ".join(p for p in parts[1:] if not p.startswith("F"))
                        raise FirmwareError(f"{self.id}: target {target} is outside the arm's reach "
                                            f"(controller: 'XY beyond limit'); the arm did not move") from exc
                    raise
                if wait:
                    self.finish_moves(expected_s=60.0 * dist / float(feed) if dist is not None else None)
            finally:
                self.moving = False
        return self.snapshot()

    def _distance(self, x, y, z) -> float | None:
        cur = self.pose
        if any(cur[k] is None for k in "xyz"):
            return None
        tgt = {"x": x if x is not None else cur["x"], "y": y if y is not None else cur["y"],
               "z": z if z is not None else cur["z"]}
        return sum((tgt[k] - cur[k]) ** 2 for k in "xyz") ** 0.5

    def finish_moves(self, expected_s: float | None = None) -> dict:
        """M400: wait until queued moves finish, then read the pose (v1 did the same after each move)."""
        budget = self.reply_timeout_s + (1.5 * expected_s if expected_s else float(self.cfg.get("unknown_move_s", 60)))
        self.send("M400", timeout_s=budget)
        try:
            self.read()
        except NoReply as exc:
            raise NoReply(f"{self.id}: completion acknowledged by M400, but final position read failed; "
                          f"do not repeat motion ({exc})") from exc
        return self.snapshot()

    def dwell(self, ms: int) -> None:
        self.send(f"G4 P{int(ms)}")

    def set_vacuum(self, on: bool) -> None:
        """Nozzle suction. v1 vacuum_on: M888 P2, M1000. vacuum_off: M888 P2, M1003."""
        self.send("M888 P2")
        self.send("M1000" if on else "M1003")
        if on and not self.vacuum_on:
            self.nozzle_since_pick_deg = 0.0  # a new pick: count the turns from here
        self.vacuum_on = bool(on)

    def release_item(self) -> None:
        """v1 place_item: M888 P2, M1002, M1001, G4 P300, M1003, M400 (release valve then pump off)."""
        self.send("M888 P2")
        self.send("M1002")
        self.send("M1001")
        self.send("G4 P300")
        self.send("M1003")
        self.vacuum_on = False
        self.finish_moves(expected_s=1.0)

    def rotate_nozzle(self, deg: float) -> None:
        """v1 rotate_nose: M888 P6, M2100, M2101 R<int deg>. Turns the nozzle BY deg from where it is (relative).

        Changed on purpose: then ``M888 P2`` + ``M400``. M888 picks the DexArm front-end module, and the arm
        computes XY for that module's tool offset. v1 left the arm in P6 (rotary) after a turn, so every move
        until the next pump command (M888 P2) went to the wrong XY, and that pump command then shifted the arm
        (bench, 2026-11-14: a chip carried from the stage to a slot landed off target and, on suction off, the
        arm first slid to the right XY and then released; each P2<->P6 switch costs ~1 s of motion). Switching
        back to the pump right after the turn keeps every move in the suction-nozzle frame."""
        with self._lock:
            if self.nozzle_turned_deg is None or self.nozzle_since_pick_deg is None:
                raise Refused(f"{self.id}: nozzle state unknown; inspect and reconnect before another turn")
            self.check_not_stopped()
            self.moving = True
            try:
                try:
                    self.send("M888 P6")
                    self.check_not_stopped()
                    self.send("M2100")
                    self._rotary_query_ready = True
                    self.check_not_stopped()
                    self.send(f"M2101 R{int(deg)}")
                    self.nozzle_turned_deg += int(deg)
                    self.nozzle_since_pick_deg += int(deg)
                    self.check_not_stopped()
                    self.send("M888 P2")
                    self.finish_moves(expected_s=2.0)  # wait for the module switch, then read the pose
                except (FirmwareError, OutcomeUnknown, Interrupted) as exc:
                    if "send font model cmd fail" in str(exc).lower() and self.connected:
                        self._rotary_query_ready = True  # known firmware path entered its initialized UART
                    # Module selection itself queues XYZ motion. Never switch back in an error handler.
                    self.pose = dict.fromkeys("xyz")
                    self.pose_trusted = False
                    self.last_read_unix = None
                    self.nozzle_turned_deg = self.nozzle_since_pick_deg = None
                    self.last_error = str(exc)
                    raise OutcomeUnknown(f"{self.id}: rotary/module state uncertain; do not repeat the turn "
                                         f"or move XYZ; no automatic module restoration ({exc})") from exc
            finally:
                self.moving = False

    def stop(self) -> bool | None:
        if not self.connected:
            return None
        self._stop_evt.set()  # no further queued move is sent (e.g. approach -> final)
        if not self.moving:
            return None
        if not self.stop_gcode:
            return False  # v1 had no stop command: cannot confirm (docs/open-questions.md)
        try:
            for line in self.stop_gcode:
                self.ser.write((line + "\r\n").encode())
            return True
        except Exception as exc:
            self.last_error = str(exc)
            return False
