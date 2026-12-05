"""Coordinated debug-page arm targets use one motion command and the existing gate."""

from __future__ import annotations

import pytest

from qumus_lab.launcher import build_stack
from qumus_lab.service.core import ApiError

from .conftest import wait_done


def _body(device="arm_left", **xyz):
    return {"action": "move_xyz", "device": device, "x": 0, "y": 230, "z": 95, **xyz}


@pytest.mark.parametrize("module,device,xyz", [
    ("exfoliation", "arm_left", (0, 230, 95)),
    ("stacking", "arm_right", (10, 270, 140)),
])
def test_xyz_is_one_complete_gcode_move(stack, module, device, xyz):
    svc = stack.services[module]
    arm = svc.module.devices[device]
    arm.ser.writes.clear()
    svc.heartbeat("page")
    r = svc.command(_body(device, **dict(zip("xyz", xyz, strict=True))), "page", loopback=True)
    last = wait_done(svc, r["command_id"])
    assert last["result"] == "ok", last
    moves = [w.decode().strip() for w in arm.ser.writes if w.startswith((b"G0 ", b"G1 "))]
    assert len(moves) == 1
    assert moves[0].split()[:4] == ["G0", *(f"{a.upper()}{float(v)}" for a, v in zip("xyz", xyz, strict=True))]
    assert tuple(last["output"][f"{a}_mm"] for a in "xyz") == xyz


def test_xyz_requires_local_client_and_lease(stack):
    svc = stack.services["exfoliation"]
    spec = svc.describe()["commands"]["move_xyz"]
    assert spec["local_only"] and spec["motion"] and not spec["any_client"]
    with pytest.raises(ApiError) as exc:
        svc.command(_body(), "page", loopback=True)
    assert exc.value.status == 409
    svc.heartbeat("page")
    with pytest.raises(ApiError) as exc:
        svc.command(_body(), "page", loopback=False)
    assert exc.value.status == 403


@pytest.mark.parametrize("changes", [
    {"device": "tape_gantry"}, {"x": float("nan")}, {"y": float("inf")}, {"z": True},
])
def test_xyz_rejects_invalid_params_before_acceptance(stack, changes):
    svc = stack.services["exfoliation"]
    svc.heartbeat("page")
    arm = svc.module.devices["arm_left"]
    arm.ser.writes.clear()
    with pytest.raises(ApiError) as exc:
        svc.command({**_body(), **changes}, "page", loopback=True)
    assert exc.value.status == 400
    assert not arm.ser.writes


def test_xyz_requires_all_three_coordinates(stack):
    svc = stack.services["exfoliation"]
    svc.heartbeat("page")
    body = _body()
    del body["y"]
    with pytest.raises(ApiError) as exc:
        svc.command(body, "page", loopback=True)
    assert exc.value.status == 400


def test_xyz_checks_downward_cap_before_any_axis_moves(stack):
    svc = stack.services["exfoliation"]
    arm = svc.module.devices["arm_left"]
    before = arm.snapshot()
    arm.ser.writes.clear()
    svc.heartbeat("page")
    r = svc.command(_body(x=30, z=94), "page", loopback=True)
    last = wait_done(svc, r["command_id"])
    assert last["result"] == "rejected" and "min_z_mm" in last["message"], last
    assert not any(w.startswith((b"G0 ", b"G1 ")) for w in arm.ser.writes)
    assert arm.snapshot() == before


def test_xyz_keeps_minimum_z_in_development_mode(cfg):
    cfg.limits["dev_mode"] = True
    cfg.limits["arms"]["arm_left"]["min_z_mm"] = 90
    s = build_stack(cfg, demo=True, demo_speed=50)
    try:
        svc = s.services["exfoliation"]
        svc.heartbeat("page")
        arm = svc.module.devices["arm_left"]
        arm.ser.writes.clear()
        with pytest.raises(ApiError) as exc:
            svc.command(_body(x=30, z=89), "page", loopback=True)
        assert exc.value.status == 400 and "below min_z" in exc.value.message
        assert not arm.ser.writes
    finally:
        s.safe_state("test teardown")
        s.close()
