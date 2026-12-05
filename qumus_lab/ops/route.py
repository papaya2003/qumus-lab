"""Arm travel routes: lift before lateral travel, then lower vertically at the destination.

Both arms use an operator-configured travel ring. The right arm shares the left arm's ~230 mm XY ring
at its own Z140 (2026-12-04); the middle board is on its negative-X side and the right board on positive X.
Right-arm ring reach and physical clearance remain unverified. Legacy clearance_z profiles remain supported.

The left arm can not pass over the tape (it stands tall beside the exfoliation stage), so it travels on a ring of
named points close to its base (``routes:`` in config/points.yaml): high (ring z) and at about the shortest radius
the arm reaches. Every named point is served by one ring point (left board -> travel_L, stage -> park, middle board
-> travel_R). A route from where the arm is to a target point is:

1. leave: straight up at the current x/y to the leave height of where the arm is (its point's approach z; slowly
   where the config says so, e.g. off the stage);
2. go to the ring point that serves the start, walk the ring point by point to the ring point that serves the
   target (never a shortcut);
3. go to above the target (its approach z), then straight down (slowly where the config says so).

Start and target served by the same ring point (slot -> slot on one board, stage_chip -> stage_carrier): adjust
height vertically, move across, go down; no ring. A configured ``same_area_z`` settles at that region's local
clearance before XY, never below either approach height. Otherwise preserve a higher starting Z. The right
board uses operator-confirmed Z30 so high starts do not request unreachable Z150 over its inner stamp slots.

v1 had no ring: every sequence went through its park point X0 Y220 Z95, which this arm can not reach (PR #21), so
on the bench the arm swung straight through the tape. This module only plans; ops/common.py and the go_to_point
action execute the steps with the usual gate checks.
"""

from __future__ import annotations

import fnmatch
import math
from typing import NamedTuple

from ..safety.gate import Rejected

NEAR_MM = 60.0  # a pose within this x/y distance of a named point counts as "at" that point


class Step(NamedTuple):
    x: float
    y: float
    z: float
    slow: bool    # straight up / down at the slow feed
    point: str    # the named point this move belongs to ("" = none: a lift where the arm already is)
    kind: str     # "lift" | "ring" | "above" | "down" | "across"


def config(points_cfg: dict, arm_id: str) -> dict | None:
    """The arm's ring or clearance config, or None when no route is configured."""
    return ((points_cfg or {}).get("routes") or {}).get(arm_id)


def _xyz(pt: dict) -> tuple[float, float, float]:
    x, y, z = (float(v) for v in pt["xyz"])
    return x, y, z


def ring_point_for(cfg: dict, name: str) -> str:
    """The ring point that serves a named point (a ring point serves itself)."""
    if name in cfg["ring"]:
        return name
    for ring_pt, patterns in (cfg.get("serve") or {}).items():
        if any(fnmatch.fnmatchcase(name, p) for p in patterns):
            return ring_pt
    raise Rejected(f"no travel route to {name}: add it to routes.serve in config/points.yaml")


def _is_slow(cfg: dict, name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in cfg.get("slow", []))


def where(cfg: dict, points: dict, pose: dict) -> tuple[str, str]:
    """(kind, name) of where the arm is: ("ring", ring point) when it is at a ring point, else ("point", the
    nearest served named point). Rejected when the pose is unknown or far from every known point."""
    if pose.get("x") is None or pose.get("y") is None or pose.get("z") is None:
        raise Rejected("the arm position is unknown: press Read first")
    px, py = float(pose["x"]), float(pose["y"])
    best = None
    for name, pt in points.items():
        if "xyz" not in pt:
            continue
        x, y, _ = _xyz(pt)
        d = math.hypot(px - x, py - y)
        if best is None or d < best[0]:
            best = (d, name)
    if best is None or best[0] > NEAR_MM:
        raise Rejected(f"the arm (x {px:g}, y {py:g}) is far from every named point: move it near one with the "
                       "position boxes first")
    name = best[1]
    if name in cfg["ring"]:
        return "ring", name
    ring_point_for(cfg, name)  # raises when the point has no route
    return "point", name


def _ring_walk(cfg: dict, a: str, b: str) -> list[str]:
    ring = list(cfg["ring"])
    i, j = ring.index(a), ring.index(b)
    return ring[i:j + 1] if i <= j else list(reversed(ring[j:i + 1]))


def _clearance_plan(cfg: dict, points: dict, pose: dict, target: str, dx: float, dy: float,
                    stop_above: bool) -> list[Step]:
    """All lateral travel has constant Z; never combine an unfinished lift/descent with XY."""
    if any(pose.get(a) is None or not math.isfinite(float(pose[a])) for a in "xyz"):
        raise Rejected("the arm position is unknown: press Read first")
    if target not in points:
        raise Rejected(f"unknown point {target}")
    px, py, pz = (float(pose[a]) for a in "xyz")
    tx, ty, tz = _xyz(points[target])
    tx, ty = tx + dx, ty + dy
    az = float(points[target].get("approach_z", tz))
    clearance = float(cfg["clearance_z"])
    if not all(math.isfinite(v) for v in (tx, ty, tz, az, clearance)) or az < tz:
        raise Rejected("invalid arm clearance or approach height")
    end_z = az if stop_above else tz
    if (px, py) == (tx, ty):
        return [] if pz == end_z else [Step(tx, ty, end_z, True, target, "lift" if end_z > pz else "down")]
    travel_z = max(clearance, pz, az, tz)
    steps = []
    if pz < travel_z:
        steps.append(Step(px, py, travel_z, True, "", "lift"))
    steps.append(Step(tx, ty, travel_z, False, target, "across"))
    if az < travel_z:
        steps.append(Step(tx, ty, az, True, target, "above"))
    if not stop_above and tz < az:
        steps.append(Step(tx, ty, tz, True, target, "down"))
    return steps


def plan(points_cfg: dict, arm_id: str, pose: dict, target: str, *, dx: float = 0.0, dy: float = 0.0,
         stop_above: bool = False) -> list[Step]:
    """Steps from ``pose`` to the named point ``target`` (+ dx, dy). ``stop_above`` ends at the target's approach
    height. Raises Rejected when the arm has no route config, the pose is unknown or a point has no route."""
    cfg = config(points_cfg, arm_id)
    if cfg is None:
        raise Rejected(f"{arm_id} has no travel route (routes in config/points.yaml)")
    points = points_cfg["points"][arm_id]
    if "clearance_z" in cfg:
        return _clearance_plan(cfg, points, pose, target, dx, dy, stop_above)
    ring_z = float(cfg["ring_z"])
    if target not in points:
        raise Rejected(f"unknown point {arm_id}.{target}")
    tx, ty, tz = _xyz(points[target])
    tx, ty = tx + dx, ty + dy
    t_ring = ring_point_for(cfg, target)
    t_is_ring = target in cfg["ring"]
    t_az = float(points[target].get("approach_z", ring_z if not t_is_ring else tz))
    t_slow = _is_slow(cfg, target)

    kind, here = where(cfg, points, pose)
    px, py, pz = float(pose["x"]), float(pose["y"]), float(pose["z"])
    departure_z = pz
    steps: list[Step] = []

    if kind == "point":
        h_pt = points[here]
        leave_z = float(h_pt.get("approach_z", ring_z))
        s_ring = ring_point_for(cfg, here)
        h_slow = _is_slow(cfg, here)
        if s_ring == t_ring and not t_is_ring:
            # Only a region with explicitly configured local clearance may lower before traversing.
            local_z = cfg.get("same_area_z", {}).get(s_ring)
            across = max(pz, leave_z, t_az) if local_z is None else max(float(local_z), leave_z, t_az)
            if not math.isfinite(across):
                raise Rejected("invalid same-area travel height")
            if abs(pz - across) > 1e-6:
                steps.append(Step(px, py, across, h_slow, "", "lift" if pz < across else "down"))
            steps.append(Step(tx, ty, across, False, target, "across"))
            end_z = t_az if stop_above else tz
            if abs(end_z - across) > 1e-6:
                steps.append(Step(tx, ty, end_z, t_slow, target, "above" if stop_above else "down"))
            return steps
        if pz < leave_z - 1e-6:
            steps.append(Step(px, py, leave_z, h_slow, "", "lift"))
        departure_z = max(pz, leave_z)
    else:
        s_ring = here
        if pz < ring_z - 1e-6:
            steps.append(Step(px, py, ring_z, False, "", "lift"))
        departure_z = max(pz, ring_z)

    for index, name in enumerate(_ring_walk(cfg, s_ring, t_ring)):
        x, y, _ = _xyz(points[name])
        above_ring = index == 0 and departure_z > ring_z + 1e-6
        if above_ring and (px, py) != (x, y):
            # Retract at the departure height; lower only after reaching the ring XY.
            steps.append(Step(x, y, departure_z, False, name, "above"))
        steps.append(Step(x, y, ring_z, above_ring, name, "ring"))
    if t_is_ring:
        if abs(tz - ring_z) > 1e-6:
            steps.append(Step(tx, ty, tz, False, target, "down"))
        return steps
    steps.append(Step(tx, ty, t_az, False, target, "above"))
    if not stop_above and abs(tz - t_az) > 1e-6:
        steps.append(Step(tx, ty, tz, t_slow, target, "down"))
    return steps
