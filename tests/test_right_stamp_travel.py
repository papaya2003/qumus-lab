"""Right-board transfers use the operator-confirmed local clearance, not the stage height."""

from __future__ import annotations

import itertools
import threading

import pytest

from qumus_lab.modules.base import ActionContext
from qumus_lab.ops import route
from qumus_lab.ops import stacking as so
from qumus_lab.safety.gate import Rejected

from .conftest import wait_done


@pytest.mark.parametrize("start_z", [16, 150])
def test_stamp_5_to_4_avoids_the_reported_firmware_refusal(stack, start_z):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    emulator = arm.ser.emulator
    refused = []

    def reachable(x, y, z):
        # Only the operator's known refusal, not a general physical workspace model.
        if (x, y, z) == (216.5, 35, 150):
            refused.append((x, y, z))
            return False
        return True

    emulator.reachable = reachable
    emulator.motion.go({"x": 216.5, "y": 150, "z": start_z}, speed=0)
    arm.read()
    arm.ser.writes.clear()
    svc.heartbeat("page")
    command = svc.command({"action": "go_to_point", "point": "arm_right.right_stamp_4"}, "page", loopback=True)
    last = wait_done(svc, command["command_id"])
    if last["result"] != "ok":
        assert refused == [(216.5, 35, 150)], "the injected old-path fault must fire"
    assert last["result"] == "ok", last
    assert not refused
    writes = arm.ser.writes
    indices = [i for i, w in enumerate(writes) if w.startswith(b"G0 ")]
    assert [writes[i].decode().split()[:4] for i in indices] == [
        ["G0", "X216.5", "Y150.0", "Z30.0"],
        ["G0", "X216.5", "Y35.0", "Z30.0"],
        ["G0", "X216.5", "Y35.0", "Z16.0"],
    ]
    for a, b in zip(indices, indices[1:], strict=False):
        assert b"M400\r\n" in writes[a + 1:b]


def test_all_right_board_pairs_use_z30_without_a_ring_detour(cfg):
    points = cfg.points["points"]["arm_right"]
    names = [n for n in points if n.startswith(("right_stamp_", "right_chip_"))]
    assert len(names) == 13
    for start, end in itertools.permutations(names, 2):
        for start_z in (points[start]["xyz"][2], 150):
            x, y, _ = points[start]["xyz"]
            steps = route.plan(cfg.points, "arm_right", {"x": x, "y": y, "z": start_z}, end)
            assert (steps[0].x, steps[0].y, steps[0].z) == (x, y, 30), (start, end, start_z)
            assert steps[0].kind == ("lift" if start_z < 30 else "down")
            assert steps[1].kind == "across" and steps[1].z == 30
            assert (steps[-1].x, steps[-1].y, steps[-1].z) == tuple(points[end]["xyz"])
            assert not any(s.kind == "ring" for s in steps)


def test_stamp_to_stage_still_uses_the_z140_ring(cfg):
    steps = route.plan(cfg.points, "arm_right", {"x": 216.5, "y": 35, "z": 16}, "stage_chip")
    assert (steps[0].x, steps[0].y, steps[0].z) == (216.5, 35, 30)
    assert [(s.point, s.z) for s in steps if s.kind == "ring"] == [
        ("travel_R", 140), ("travel_R1", 140), ("park", 140)]
    assert (steps[-2].x, steps[-2].y, steps[-2].z) == (0, 300, 140)
    assert steps[-1].z == 130


def test_local_board_height_does_not_lower_the_stage_travel_plane(cfg):
    steps = route.plan(cfg.points, "arm_right", {"x": 0, "y": 300, "z": 160}, "stamp_holder")
    assert steps[0].kind == "across" and steps[0].z == 160
    assert all(s.z >= 134 for s in steps)


def test_local_travel_never_undercuts_either_approach_height(cfg):
    points = cfg.points["points"]["arm_right"]
    points["right_stamp_5"]["approach_z"] = 40
    points["right_stamp_4"]["approach_z"] = 45
    steps = route.plan(cfg.points, "arm_right", {"x": 216.5, "y": 150, "z": 150}, "right_stamp_4")
    assert steps[0].kind == "down" and steps[0].z == 45
    assert steps[1].kind == "across" and steps[1].z == 45


@pytest.mark.parametrize("height", [float("nan"), float("inf")])
def test_nonfinite_local_height_is_refused(cfg, height):
    cfg.points["routes"]["arm_right"]["same_area_z"]["travel_R"] = height
    with pytest.raises(Rejected, match="invalid same-area travel height"):
        route.plan(cfg.points, "arm_right", {"x": 216.5, "y": 150, "z": 16}, "right_stamp_4")


def test_loading_a_stamp_leaves_the_board_through_the_ring(stack):
    module = stack.services["stacking"].module
    arm = module.devices["arm_right"]
    arm.ser.emulator.motion.go({"x": 216.5, "y": 35, "z": 16}, speed=0)
    arm.read()
    arm.ser.writes.clear()
    ctx = ActionContext(module, module.gate, None, threading.Event(), lambda *args: None)
    so.load_stamp(ctx, {"place": "right_stamp_4"})
    moves = [w.decode().strip() for w in arm.ser.writes if w.startswith(b"G0 ")]
    assert not any(line.startswith("G0 X216.5 Y35.0 Z150") for line in moves)
    ring = ["G0 X163.0 Y163.0 Z140.0", "G0 X88.0 Y212.0 Z140.0", "G0 X0.0 Y230.0 Z140.0"]
    indices = [next(i for i, line in enumerate(moves) if line.startswith(prefix)) for prefix in ring]
    assert indices == sorted(indices)
    assert not any(line.startswith("G0 X200.0 Y275.0 Z150") for line in moves)
    writes = arm.ser.writes
    at_park = next(i for i, w in enumerate(writes) if w.startswith(b"G0 X0.0 Y230.0 Z140.0"))
    rotation = next(i for i, w in enumerate(writes) if w.startswith(b"M2101 "))
    at_holder = next(i for i, w in enumerate(writes) if w.startswith(b"G0 X42.0 Y275.0 Z150.0"))
    assert at_park < rotation < at_holder
