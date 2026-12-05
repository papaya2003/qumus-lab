"""Rotary faults never restore a module or repeat a turn automatically."""

from __future__ import annotations

import pytest

from qumus_lab.drivers.base import NoReply, Refused
from qumus_lab.service.core import ApiError

from .conftest import wait_done


@pytest.mark.parametrize("failed_command", ["M2100", "M2101 R-20"])
def test_rotary_firmware_fault_invalidates_frame_and_locks(stack, monkeypatch, failed_command):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    port = arm.ser
    port.writes.clear()
    original = port.emulator.on_line
    fired = []

    def fault(line):
        if line == failed_command:
            fired.append(line)
            port.emulator.emit("receive time out......\r\nERROR:send font model cmd fail!!!\r\n")
        else:
            original(line)

    monkeypatch.setattr(port.emulator, "on_line", fault)
    svc.heartbeat("page")
    accepted = svc.command({"action": "rotate_nozzle", "device": "arm_right", "deg": -20},
                           "page", loopback=True)
    last = wait_done(svc, accepted["command_id"])
    assert fired == [failed_command], "the rotary fault must fire once, without retry"
    assert last["result"] == "failed"
    assert svc.locked, last
    assert not arm.pose_trusted and all(value is None for value in arm.pose.values())
    assert "do not repeat" in last["message"]
    assert b"M888 P2\r\n" not in port.writes, "restoring the tool frame can move XYZ"
    if failed_command == "M2100":
        assert b"M2101 R-20\r\n" not in port.writes
    assert arm.nozzle_turned_deg is None and arm.nozzle_since_pick_deg is None
    assert not arm.moving
    with pytest.raises(Refused, match="nozzle state unknown"):
        arm.rotate_nozzle(-20)


def test_diagnostics_after_rotary_fault_only_queries_and_preserves_lock(stack, monkeypatch):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    emulator = arm.ser.emulator
    original = emulator.on_line
    fired = []

    def fault(line):
        if line == "M2100":
            fired.append(line)
            emulator.emit("ERROR:send font model cmd fail!!!\r\n")
        else:
            original(line)

    monkeypatch.setattr(emulator, "on_line", fault)
    svc.heartbeat("page")
    accepted = svc.command({"action": "rotate_nozzle", "device": "arm_right", "deg": -20},
                           "page", loopback=True)
    wait_done(svc, accepted["command_id"])
    assert fired == ["M2100"]
    assert svc.locked
    fault_before = svc.fault.copy()
    arm.ser.writes.clear()
    accepted = svc.command({"action": "arm_diagnostics", "device": "arm_right"}, "diagnostic", loopback=True)
    last = wait_done(svc, accepted["command_id"])
    assert last["result"] == "ok", last
    assert last["output"]["module"] == "ROTARY"
    assert last["output"]["rotary_firmware"] == "V1.1.2"
    assert arm.ser.writes == [b"M888\r\n", b"M115\r\n", b"M2103\r\n"]
    assert svc.locked and svc.fault == fault_before
    assert not arm.pose_trusted and all(value is None for value in arm.pose.values())


@pytest.mark.parametrize("module", ["PUMP", "ROTARY"])
def test_saved_module_does_not_trigger_uart_initialization_or_servo_query(stack, module):
    arm = stack.services["stacking"].module.devices["arm_right"]
    arm.ser.emulator.front_module = module
    arm.ser.writes.clear()
    before = arm.snapshot()
    result = arm.read_rotary_status()
    assert result["module"] == module and result["rotary_firmware"] is None
    assert result["rotary_query"].startswith("skipped")
    assert arm.ser.writes == [b"M888\r\n", b"M115\r\n"]
    assert arm.snapshot() == before


def test_diagnostic_ignores_early_ack_and_waits_for_complete_line(stack, monkeypatch):
    arm = stack.services["stacking"].module.devices["arm_right"]
    emulator = arm.ser.emulator
    original = emulator.on_line

    def fragmented(line):
        if line == "M115":
            emulator.emit("ok\r\nFIRMWARE_NAME:Mar")
            emulator.emit("lin test\r\nok\r\n", delay=.02)
        else:
            original(line)

    monkeypatch.setattr(emulator, "on_line", fragmented)
    assert arm.read_rotary_status()["controller_firmware"] == "Marlin test"


def test_diagnostic_consumes_delayed_ack_after_firmware_data(stack, monkeypatch):
    arm = stack.services["stacking"].module.devices["arm_right"]
    emulator = arm.ser.emulator
    original = emulator.on_line

    def delayed_ack(line):
        if line == "M115":
            emulator.emit("ok\r\nFIRMWARE_NAME:Marlin test\r\n")
            emulator.emit("ok\r\n", delay=.02)
        else:
            original(line)

    monkeypatch.setattr(emulator, "on_line", delayed_ack)
    assert arm.read_rotary_status()["controller_firmware"] == "Marlin test"
    assert arm.ser.in_waiting == 0
    assert not any(timer.is_alive() for timer in arm.ser._timers)


@pytest.mark.parametrize("reply", ["receive time out......\r\nRotary Firmware Read Failed\r\nok\r\n", "ok\r\n"])
def test_failed_servo_query_does_not_accept_ack_or_retry(stack, monkeypatch, reply):
    arm = stack.services["stacking"].module.devices["arm_right"]
    emulator = arm.ser.emulator
    emulator.front_module = "ROTARY"
    arm._rotary_query_ready = True
    arm.reply_timeout_s = .03
    original = emulator.on_line
    fired = []

    def failed_version(line):
        if line == "M2103":
            fired.append(line)
            emulator.emit(reply)
        else:
            original(line)

    monkeypatch.setattr(emulator, "on_line", failed_version)
    with pytest.raises(NoReply, match="not retried"):
        arm.read_rotary_status()
    assert fired == ["M2103"]
    assert arm.connected, "missing servo data does not establish a broken PC-to-controller link"


def test_diagnostics_rejects_remote_busy_moving_and_raw_gcode(stack):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    request = {"action": "arm_diagnostics", "device": "arm_right"}
    before = list(arm.ser.writes)
    with pytest.raises(ApiError):
        svc.command(request, "remote", loopback=False)
    with pytest.raises(ApiError, match="unknown param"):
        svc.command({**request, "gcode": "M888 P6"}, "local", loopback=True)
    svc.busy_command = {"id": "already-running", "action": "rotate_nozzle"}
    with pytest.raises(ApiError, match="busy"):
        svc.command(request, "local", loopback=True)
    svc.busy_command = None
    arm.moving = True
    with pytest.raises(Refused, match="moving"):
        arm.read_rotary_status()
    arm.moving = False
    assert arm.ser.writes == before


def test_reconnect_forgets_uart_initialization(stack):
    arm = stack.services["stacking"].module.devices["arm_right"]
    arm._rotary_query_ready = True
    arm.reconnect()
    assert not arm._rotary_query_ready


def test_stop_between_module_setup_and_turn_does_not_send_later_steps(stack, monkeypatch):
    svc = stack.services["stacking"]
    arm = svc.module.devices["arm_right"]
    emulator = arm.ser.emulator
    original = emulator.on_line

    def stop_after_setup(line):
        original(line)
        if line == "M2100":
            arm._stop_evt.set()

    monkeypatch.setattr(emulator, "on_line", stop_after_setup)
    arm.ser.writes.clear()
    svc.heartbeat("page")
    accepted = svc.command({"action": "rotate_nozzle", "device": "arm_right", "deg": -20},
                           "page", loopback=True)
    last = wait_done(svc, accepted["command_id"])
    assert last["result"] == "failed" and svc.locked
    assert arm.ser.writes == [b"M888 P6\r\n", b"M2100\r\n"]
    assert not arm.pose_trusted


def test_diagnostic_serial_error_invalidates_link_without_reopening(stack, monkeypatch):
    arm = stack.services["stacking"].module.devices["arm_right"]
    old_port = arm.ser
    fired = []

    def broken_write(data):
        fired.append(data)
        raise OSError(22, "stale serial handle")

    monkeypatch.setattr(old_port, "write", broken_write)
    with pytest.raises(NoReply, match="not retried"):
        arm.read_rotary_status()
    assert fired == [b"M888\r\n"]
    assert not arm.connected and not arm.pose_trusted and not old_port.is_open


def test_demo_http_diagnostics_only_on_debug_route(stack):
    from qumus_lab.service.http import make_server, serve_in_thread

    from .conftest import Http

    svc = stack.services["stacking"]
    debug = make_server("127.0.0.1", 0, services=stack.services, web=True)
    module = make_server("127.0.0.1", 0, service=svc)
    servers = (debug, module)
    for server in servers:
        serve_in_thread(server)
    try:
        request = {"action": "arm_diagnostics", "device": "arm_right"}
        remote = Http(f"http://127.0.0.1:{module.server_address[1]}/api/")
        assert remote.post("command", request)[0] == 403
        local = Http(f"http://127.0.0.1:{debug.server_address[1]}/m/stacking/api/")
        status, accepted = local.post("command", request)
        assert status == 202
        last = wait_done(svc, accepted["command_id"])
        assert last["result"] == "ok" and last["output"]["module"] == "PUMP"
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
