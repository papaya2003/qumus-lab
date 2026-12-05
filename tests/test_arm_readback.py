"""Position replies must contain XYZ; a completion-read failure must not be reported as success."""

from __future__ import annotations

import pytest

from qumus_lab.drivers.base import NoReply

from .conftest import wait_done


def test_a_leading_ok_does_not_discard_the_following_position(stack, monkeypatch):
    arm = stack.services["stacking"].module.devices["arm_right"]
    emulator = arm.ser.emulator
    original = emulator.on_line
    fired = []

    def delayed_pose(line):
        if line == "M114":
            fired.append(line)
            emulator.emit("ok\r\n")
            emulator.emit("X:4.58 Y:229.55 Z:136.51 E:0.00\r\nok\r\n", delay=0.02)
        else:
            original(line)

    monkeypatch.setattr(emulator, "on_line", delayed_pose)
    try:
        result = arm.read()
    except NoReply:
        assert fired == ["M114"], "the leading-ack fault must fire before the old parser fails"
        raise
    assert fired == ["M114"], "query must not be retried"
    assert (result["x_mm"], result["y_mm"], result["z_mm"]) == (4.58, 229.55, 136.51)
    assert arm.connected and arm.pose_trusted


def test_nozzle_completion_with_missing_pose_is_not_reported_ok(stack, monkeypatch):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    old_port = arm.ser
    emulator = old_port.emulator
    original = emulator.on_line
    arm.reply_timeout_s = 0.05
    fired = []

    def no_pose(line):
        if line == "M114":
            fired.append(line)
            return
        original(line)

    monkeypatch.setattr(emulator, "on_line", no_pose)
    svc.heartbeat("page")
    command = svc.command({"action": "rotate_nozzle", "device": "arm_right", "deg": 15}, "page", loopback=True)
    last = wait_done(svc, command["command_id"])
    assert fired == ["M114"], "the missing final-position fault must fire, without retries"
    assert old_port.writes.count(b"M2101 R15\r\n") == 1
    assert last["result"] == "failed", last
    assert "completion acknowledged" in last["message"] and "do not repeat" in last["message"]
    assert not arm.connected and not arm.pose_trusted
    assert all(v is None for v in arm.pose.values())
    assert not svc.locked, "M400 acknowledged completion; the failed query does not imply unknown motion"


@pytest.mark.parametrize("reply", ["ok\r\n", "echo: unexpected response\r\nok\r\n", ""])
def test_missing_position_reports_received_text_without_reusing_old_coordinates(stack, monkeypatch, reply):
    arm = stack.services["stacking"].module.devices["arm_right"]
    emulator = arm.ser.emulator
    original = emulator.on_line
    arm.reply_timeout_s = 0.05

    def no_position(line):
        if line == "M114":
            emulator.emit(reply)
        else:
            original(line)

    monkeypatch.setattr(emulator, "on_line", no_position)
    with pytest.raises(NoReply) as exc:
        arm.read()
    assert "received" in str(exc.value)
    assert ("no bytes" if not reply else reply.splitlines()[0]) in str(exc.value)
    assert not arm.connected and all(v is None for v in arm.pose.values())
