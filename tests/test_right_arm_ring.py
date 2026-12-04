"""Both arms use a travel ring; right-arm XY geometry matches the operator's chosen left ring."""

from __future__ import annotations

import itertools

import pytest

from qumus_lab.ops import route
from qumus_lab.safety.gate import Rejected

from .conftest import wait_done

RING = ["travel_L", "travel_L1", "park", "travel_R1", "travel_R"]


def _at(cfg, name, z=None):
    x, y, pz = cfg.points["points"]["arm_right"][name]["xyz"]
    return {"x": float(x), "y": float(y), "z": float(pz if z is None else z)}


@pytest.mark.parametrize("target", [f"right_chip_{i}" for i in range(1, 9)])
def test_stage_to_right_board_retracts_before_turning(cfg, target):
    steps = route.plan(cfg.points, "arm_right", _at(cfg, "stage_chip"), target)
    assert (steps[0].kind, steps[0].x, steps[0].y, steps[0].z) == ("lift", 0, 300, 140)
    rings = [s for s in steps if s.kind == "ring"]
    assert [s.point for s in rings] == ["park", "travel_R1", "travel_R"]
    assert [(s.x, s.y, s.z) for s in rings] == [(0, 230, 140), (88, 212, 140), (163, 163, 140)]
    assert steps[-1].kind == "down"
    assert (steps[-1].x, steps[-1].y, steps[-1].z) == tuple(cfg.points["points"]["arm_right"][target]["xyz"])


def test_middle_board_uses_the_negative_x_ring_end(cfg):
    steps = route.plan(cfg.points, "arm_right", _at(cfg, "stage_chip"), "slot_S1")
    assert [s.point for s in steps if s.kind == "ring"] == ["park", "travel_L1", "travel_L"]


def test_cross_board_move_walks_every_intermediate_point(cfg):
    steps = route.plan(cfg.points, "arm_right", _at(cfg, "slot_S1"), "right_chip_1")
    assert [s.point for s in steps if s.kind == "ring"] == RING


def test_board_to_stage_returns_via_park(cfg):
    steps = route.plan(cfg.points, "arm_right", _at(cfg, "right_chip_1"), "stage_chip")
    assert steps[0].kind == "lift" and steps[0].z == 30
    assert [s.point for s in steps if s.kind == "ring"] == ["travel_R", "travel_R1", "park"]
    assert (steps[-2].x, steps[-2].y, steps[-2].z) == (0, 300, 140)
    assert steps[-1].kind == "down" and steps[-1].z == 130 and steps[-1].slow


def test_higher_departure_retracts_before_lowering_to_the_ring(cfg):
    steps = route.plan(cfg.points, "arm_right", _at(cfg, "stage_chip", z=160), "right_chip_1")
    assert (steps[0].kind, steps[0].x, steps[0].y, steps[0].z) == ("above", 0, 230, 160)
    assert (steps[1].kind, steps[1].x, steps[1].y, steps[1].z) == ("ring", 0, 230, 140)


def test_same_board_does_not_need_a_detour(cfg):
    steps = route.plan(cfg.points, "arm_right", _at(cfg, "right_chip_1"), "right_chip_2")
    assert [(s.kind, s.z) for s in steps] == [("lift", 30), ("across", 30), ("down", 14)]


def test_unknown_pose_is_not_routed(cfg):
    with pytest.raises(Rejected, match="unknown"):
        route.plan(cfg.points, "arm_right", {"x": None, "y": None, "z": None}, "park")


def test_every_right_arm_point_has_a_region_and_no_area_shortcuts(cfg):
    points = cfg.points["points"]["arm_right"]
    routing = route.config(cfg.points, "arm_right")
    area = {n: route.ring_point_for(routing, n) for n in points}
    for start, end in itertools.permutations(points, 2):
        pose = _at(cfg, start)
        previous = (start, pose["x"], pose["y"])
        for step in route.plan(cfg.points, "arm_right", pose, end):
            here = step.point or previous[0]
            if (step.x, step.y) != previous[1:]:
                assert (previous[0] in RING and here in RING) or area[previous[0]] == area[here], (start, end, step)
            previous = (here, step.x, step.y)


def test_demo_go_to_point_finishes_lift_before_retracting(stack):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    arm.ser.emulator.motion.go({"x": 0, "y": 300, "z": 130}, speed=0)
    arm.read()
    arm.ser.writes.clear()
    svc.heartbeat("page")
    command = svc.command({"action": "go_to_point", "point": "arm_right.right_chip_1"}, "page", loopback=True)
    last = wait_done(svc, command["command_id"])
    assert last["result"] == "ok", last
    writes = arm.ser.writes
    indices = [i for i, line in enumerate(writes) if line.startswith(b"G0 ")]
    moves = [writes[i].decode().split()[:4] for i in indices]
    assert moves[:4] == [
        ["G0", "X0.0", "Y300.0", "Z140.0"],
        ["G0", "X0.0", "Y230.0", "Z140.0"],
        ["G0", "X88.0", "Y212.0", "Z140.0"],
        ["G0", "X163.0", "Y163.0", "Z140.0"],
    ]
    assert b"M400\r\n" in writes[indices[0] + 1:indices[1]]
