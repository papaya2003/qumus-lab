"""Operator-confirmed arm reconnection reads a fresh pose without replaying motion."""

from __future__ import annotations

import pytest

from qumus_lab.drivers.base import NoReply, OutcomeUnknown
from qumus_lab.service.core import ApiError

from .conftest import wait_done


def _right(stack):
    svc = stack.services["stacking"]
    return svc, svc.module.devices["arm_right"]


def _request(svc, **changes):
    return svc.command({"action": "reconnect_arm", "device": "arm_right", "confirmed_stopped": True, **changes},
                       "local-operator", loopback=True)


def test_serial_query_failure_invalidates_the_old_pose(stack, monkeypatch):
    _, arm = _right(stack)
    fired = []

    def broken_write(data):
        fired.append(data)
        raise OSError(22, "The device does not recognize the command")

    monkeypatch.setattr(arm.ser, "write", broken_write)
    with pytest.raises((OSError, NoReply)) as exc:
        arm.read()
    assert fired == [b"M114\r\n"], "the injected serial fault must fire"
    assert not arm.connected
    assert not arm.pose_trusted and all(v is None for v in arm.pose.values())
    assert isinstance(exc.value, NoReply)
    assert arm.last_error


def test_serial_motion_write_failure_locks_without_retry(stack, monkeypatch):
    svc, arm = _right(stack)
    old = arm.ser
    original = old.write
    fired = []

    def fail_motion(data):
        if data.startswith(b"G0 "):
            fired.append(data)
            raise OSError(22, "The device does not recognize the command")
        return original(data)

    monkeypatch.setattr(old, "write", fail_motion)
    svc.heartbeat("page")
    command = svc.command({"action": "move_xyz", "device": "arm_right", "x": 0, "y": 300, "z": 140},
                          "page", loopback=True)
    last = wait_done(svc, command["command_id"])
    assert len(fired) == 1, "the failed motion write must never be retried"
    assert last["result"] == "failed" and svc.locked
    assert svc.fault["code"] == "outcome_unknown", last
    assert not arm.connected and not arm.pose_trusted


def test_reconnect_reads_only_and_keeps_an_existing_fault_lock(stack):
    svc, arm = _right(stack)
    old = arm.ser
    old_writes = list(old.writes)
    fault = {"code": "outcome_unknown", "message": "operator must inspect the instrument"}
    svc.locked, svc.fault = True, fault.copy()
    old.emulator.motion.go({"x": 4.58, "y": 229.55, "z": 136.51}, speed=0)
    command = _request(svc)
    last = wait_done(svc, command["command_id"])
    assert last["result"] == "ok", last
    assert not old.is_open and arm.ser is not old
    assert old.writes == old_writes
    assert arm.ser.writes == [b"M114\r\n"]
    assert (last["output"]["x_mm"], last["output"]["y_mm"], last["output"]["z_mm"]) == (4.58, 229.55, 136.51)
    assert arm.connected and arm.pose_trusted
    assert arm.vacuum_on is None and not arm._modes_sent
    assert svc.locked and svc.fault == fault
    assert svc.lease is None
    with pytest.raises(ApiError, match="locked"):
        svc.command({"action": "move_xyz", "device": "arm_right", "x": 0, "y": 300, "z": 140},
                    "local-operator", loopback=True)


def test_reconnect_recovers_a_failed_serial_handle(stack, monkeypatch):
    svc, arm = _right(stack)
    old = arm.ser
    fired = []

    def broken_write(data):
        fired.append(data)
        raise OSError(22, "stale USB serial handle")

    monkeypatch.setattr(old, "write", broken_write)
    with pytest.raises(NoReply):
        arm.read()
    assert fired == [b"M114\r\n"]
    old.emulator.motion.go({"x": 322, "y": 125, "z": 15}, speed=0)
    last = wait_done(svc, _request(svc)["command_id"])
    assert last["result"] == "ok", last
    assert arm.ser.writes == [b"M114\r\n"]
    assert (arm.pose["x"], arm.pose["y"], arm.pose["z"]) == (322, 125, 15)
    assert arm.last_error is None


def test_reconnect_requires_local_access_and_explicit_confirmation(stack):
    svc, arm = _right(stack)
    old = arm.ser
    before = list(old.writes)
    body = {"action": "reconnect_arm", "device": "arm_right", "confirmed_stopped": True}
    with pytest.raises(ApiError) as exc:
        svc.command(body, "remote", loopback=False)
    assert exc.value.status == 403
    with pytest.raises(ApiError) as exc:
        _request(svc, confirmed_stopped=False)
    assert exc.value.status == 409
    with pytest.raises(ApiError) as exc:
        svc.command({"action": "reconnect_arm", "device": "arm_right"}, "local", loopback=True)
    assert exc.value.status == 400
    assert old.is_open and old.writes == before and arm.ser is old


def test_reconnect_cannot_interrupt_a_busy_module_or_a_moving_arm(stack):
    svc, arm = _right(stack)
    old = arm.ser
    svc.busy_command = {"id": "busy", "action": "go_to_point"}
    try:
        with pytest.raises(ApiError) as exc:
            _request(svc)
        assert exc.value.status == 409
    finally:
        svc.busy_command = None
    arm.moving = True
    try:
        with pytest.raises(ApiError) as exc:
            _request(svc)
        assert exc.value.status == 409
    finally:
        arm.moving = False
    assert arm.ser is old and old.is_open


@pytest.mark.parametrize("failure", ["missing_port", "no_position", "reset_pose", "boot_banner"])
def test_failed_recovery_keeps_the_old_pose_unusable(stack, monkeypatch, failure):
    svc, arm = _right(stack)
    old = arm.ser
    arm.reply_timeout_s = 0.05
    if failure == "missing_port":
        def missing(spec):
            raise OSError("COM port missing")
        monkeypatch.setattr(arm.factory, "open", missing)
    elif failure == "no_position":
        old.emulator.drop_replies = True
    elif failure == "reset_pose":
        old.emulator.motion.go({"x": 0, "y": 0, "z": 0}, speed=0)
    else:
        old.emulator.boot_banner = "Marlin start"
    svc.locked = True
    svc.fault = {"code": "internal_error", "message": "previous connection fault"}
    fault = svc.fault.copy()
    last = wait_done(svc, _request(svc)["command_id"])
    assert last["result"] in ("failed", "rejected"), last
    assert not arm.connected and not arm.pose_trusted
    assert all(v is None for v in arm.pose.values())
    assert svc.locked and svc.fault == fault
    assert not old.is_open


def test_direct_reconnect_does_not_replay_an_unknown_move(stack, monkeypatch):
    _, arm = _right(stack)
    old = arm.ser
    original = old.write
    fired = []

    def fail_motion(data):
        if data.startswith(b"G0 "):
            fired.append(data)
            raise OSError("USB write failed")
        return original(data)

    monkeypatch.setattr(old, "write", fail_motion)
    with pytest.raises(OutcomeUnknown):
        arm.move_to(0, 300, 140, 1000)
    assert len(fired) == 1
    arm.reconnect()
    assert arm.ser.writes == [b"M114\r\n"]
    assert len(fired) == 1
