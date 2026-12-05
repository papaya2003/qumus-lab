"""Named right-arm moves must clear the stage before any lateral travel."""

from __future__ import annotations

import pytest

from qumus_lab.launcher import build_stack

from .conftest import wait_done


@pytest.fixture
def stack(cfg):
    """Keep coverage of the legacy clearance profile as production switches to a ring."""
    cfg.points["routes"]["arm_right"] = {"clearance_z": 150, "source": "operator"}
    cfg.points["points"]["arm_right"]["park"]["xyz"] = [0, 260, 140]
    lab = build_stack(cfg, demo=True, demo_speed=50)
    yield lab
    lab.safe_state("test teardown")
    lab.close()


def _place_simulated_arm(arm, xyz):
    arm.ser.emulator.motion.go(dict(zip("xyz", xyz, strict=True)), speed=0)
    arm.read()


def _run_named_move(stack, start, target, monkeypatch):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    _place_simulated_arm(arm, start)
    moves = []
    original = arm.move_to

    def record(x, y, z, feed, **kwargs):
        moves.append((x, y, z))
        return original(x, y, z, feed, **kwargs)

    monkeypatch.setattr(arm, "move_to", record)
    svc.heartbeat("page")
    accepted = svc.command({"action": "go_to_point", "point": f"arm_right.{target}"}, "page", loopback=True)
    last = wait_done(svc, accepted["command_id"])
    return last, moves


@pytest.mark.parametrize("slot", [f"right_chip_{i}" for i in range(1, 9)])
def test_stage_to_right_board_lifts_before_xy(stack, monkeypatch, slot):
    points = stack.config.points["points"]["arm_right"]
    start = tuple(points["stage_chip"]["xyz"])
    target = tuple(points[slot]["xyz"])
    clearance = float(stack.config.points["routes"]["arm_right"]["clearance_z"])
    last, moves = _run_named_move(stack, start, slot, monkeypatch)
    assert last["result"] == "ok", last
    assert moves[0] == (*start[:2], clearance), "leave the stage vertically before moving XY"
    previous = start
    for move in moves:
        if move[:2] != previous[:2]:
            assert previous[2] >= clearance and move[2] >= clearance, "no diagonal descent across the stage"
        previous = move
    assert moves[-1] == target
    if slot == "right_chip_1":
        writes = stack.services["stacking"].module.devices["arm_right"].ser.writes
        motion = [i for i, line in enumerate(writes) if line.startswith((b"G0 ", b"G1 "))]
        assert b"M400\r\n" in writes[motion[0] + 1:motion[1]], "wait for the lift to finish before sending XY"


def test_board_to_stage_also_lifts_before_xy(stack, monkeypatch):
    points = stack.config.points["points"]["arm_right"]
    start = tuple(points["right_chip_1"]["xyz"])
    last, moves = _run_named_move(stack, start, "stage_chip", monkeypatch)
    clearance = float(stack.config.points["routes"]["arm_right"]["clearance_z"])
    assert last["result"] == "ok", last
    assert moves[0] == (*start[:2], clearance)
    assert moves[1] == (0.0, 300.0, clearance)
    assert moves[-2] == (0.0, 300.0, float(points["stage_chip"]["approach_z"]))
    assert moves[-1] == tuple(points["stage_chip"]["xyz"])


def test_high_start_is_not_lowered_during_xy_travel(stack, monkeypatch):
    points = stack.config.points["points"]["arm_right"]
    start = (0.0, 300.0, 160.0)
    last, moves = _run_named_move(stack, start, "right_chip_1", monkeypatch)
    assert last["result"] == "ok", last
    assert moves[0] == (*points["right_chip_1"]["xyz"][:2], 160.0)
    assert all(m[:2] == moves[0][:2] for m in moves[1:]), "lower only after reaching the target XY"


def test_l4_parking_also_lifts_before_leaving_the_stage(stack, monkeypatch):
    import threading

    from qumus_lab.modules.base import ActionContext
    from qumus_lab.ops.common import park

    module = stack.services["stacking"].module
    arm = module.devices["arm_right"]
    _place_simulated_arm(arm, (0, 300, 130))
    moves = []
    original = arm.move_to

    def record(x, y, z, feed, **kwargs):
        moves.append((x, y, z))
        return original(x, y, z, feed, **kwargs)

    monkeypatch.setattr(arm, "move_to", record)
    ctx = ActionContext(module, module.gate, None, threading.Event(), lambda *args: None)
    park(ctx, "arm_right")
    assert moves[:2] == [(0.0, 300.0, 150.0), (0.0, 260.0, 150.0)]
    assert moves[-1] == (0.0, 260.0, 140.0)
