"""End-to-end: the real component (host build) against the simulated controller."""

from __future__ import annotations

import asyncio
import math
import re
import time

from aioesphomeapi import ClimateMode, ClimatePreset
from danfoss_sim import LOCAL_IDX, IconSim, output_idx, room_idx, temp, u16
import pytest

pytestmark = pytest.mark.asyncio

K = room_idx(1)  # Kitchen (on its own sub-device)
B = room_idx(2)  # Bedroom (name-prefixed on the node, floor sensor)


def close(v: float) -> callable:
    return lambda x: x is not None and math.isclose(x, v, abs_tol=0.01)


async def written(
    sim: IconSim, idx: int, attr: int, value: bytes, timeout: float = 3.0
) -> None:
    """Wait until the latest write of (idx, attr) the simulator received carries `value`. Entities
    publish optimistically and only queue the write, so it can land after the state update."""
    deadline = time.monotonic() + timeout
    while True:
        writes = sim.writes(idx, attr)
        if writes and writes[-1].value == value:
            return
        if time.monotonic() > deadline:
            got = writes[-1].value.hex() if writes else None
            raise AssertionError(
                f"idx=0x{idx:02X} attr=0x{attr:04X}: last write {got}, want {value.hex()}"
            )
        await asyncio.sleep(0.05)


async def test_initial_states(node):
    await node.wait_for("kitchen/kitchen", close(22.25), attr="current_temperature")
    await node.wait_for("kitchen/kitchen", close(21.0), attr="target_temperature")
    assert node.states["kitchen/kitchen"].mode == ClimateMode.HEAT
    assert node.states["kitchen/kitchen"].preset == ClimatePreset.HOME
    await node.wait_for("kitchen/room_temperature", close(22.25))
    await node.wait_for("kitchen/setpoint", close(21.0))
    await node.wait_for("kitchen/battery", 87)
    await node.wait_for("kitchen/model", "RTbattery Display (wireless)")
    await node.wait_for("kitchen/firmware_version", "1.20")
    await node.wait_for("kitchen/outputs", "#1")
    await node.wait_for("kitchen/fault", "OK")
    await node.wait_for("kitchen/problem", False)
    await node.wait_for("bedroom_floor", close(24.5))
    await node.wait_for("bedroom_floor_sensor_mode", "Comfort")
    # Primary controller identity on the node itself.
    await node.wait_for("firmware_version", "6.04")
    await node.wait_for("hardware_version", "1.02")
    await node.wait_for("software_version", "3.04")
    await node.wait_for("serial", "1234567")
    await node.wait_for("connection", True)
    await node.wait_for("all_rooms_mode", "Home")


async def test_live_value_follows_fast_poll(node, sim: IconSim):
    await node.wait_for("kitchen/room_temperature", close(22.25))
    sim.set(K, 0x0300, temp(23.5))
    await node.wait_for("kitchen/room_temperature", close(23.5), timeout=3)
    await node.wait_for("kitchen/kitchen", close(23.5), attr="current_temperature")
    sim.set(K, 0x1013, bytes([1]))  # heating
    await node.wait_for("kitchen/kitchen", lambda a: a.name == "HEATING", attr="action")


async def test_target_temperature_writes_home_setpoint(node, sim: IconSim):
    await node.wait_for("kitchen/kitchen", close(21.0), attr="target_temperature")
    node.climate("kitchen/kitchen", target_temperature=22.5)
    await node.wait_for("kitchen/kitchen", close(22.5), attr="target_temperature")
    await node.wait_for("kitchen/setpoint", close(22.5))
    writes = sim.writes(K, 0x0509)
    assert writes and writes[-1].value == u16(2250)
    assert sim.get(K, 0x0509) == u16(2250)


async def test_target_temperature_is_clamped_to_room_limits(node, sim: IconSim):
    await node.wait_for("kitchen/setpoint_max", close(35.0))
    node.number("kitchen/setpoint_max", 25.0)
    await node.wait_for("kitchen/setpoint_max", close(25.0))
    await written(sim, K, 0x0508, u16(2500))
    # The write was accepted, so the climate's clamp follows immediately.
    await node.wait_log("write idx=0x31 attr=0x0508 OK")
    node.climate("kitchen/kitchen", target_temperature=30.0)
    await node.wait_for("kitchen/kitchen", close(25.0), attr="target_temperature")
    await written(sim, K, 0x0509, u16(2500))


async def test_away_preset_switches_mode_and_edits_away_setpoint(node, sim: IconSim):
    await node.wait_for("kitchen/kitchen", close(21.0), attr="target_temperature")
    node.climate("kitchen/kitchen", preset=ClimatePreset.AWAY)
    await node.wait_for("kitchen/kitchen", ClimatePreset.AWAY, attr="preset")
    await node.wait_for("kitchen/kitchen", close(17.0), attr="target_temperature")
    await written(sim, K, 0x100A, bytes([1]))
    node.climate("kitchen/kitchen", target_temperature=16.0)
    await node.wait_for("kitchen/kitchen", close(16.0), attr="target_temperature")
    await written(sim, K, 0x050A, u16(1600))
    assert not sim.writes(K, 0x0509), "Home setpoint must not be touched in Away"


async def test_off_parks_at_min_and_heat_restores(node, sim: IconSim):
    await node.wait_for("kitchen/kitchen", close(21.0), attr="target_temperature")
    node.climate("kitchen/kitchen", mode=ClimateMode.OFF)
    await node.wait_for("kitchen/kitchen", ClimateMode.OFF, attr="mode")
    await written(sim, K, 0x0509, u16(500))
    # Stays OFF across polls (the controller now reports the parked setpoint).
    await node.wait_log("write idx=0x31 attr=0x0509 OK")
    await asyncio.sleep(1.2)  # a couple of fast polls (500 ms)
    assert node.state("kitchen/kitchen").mode == ClimateMode.OFF
    node.climate("kitchen/kitchen", mode=ClimateMode.HEAT)
    await node.wait_for("kitchen/kitchen", ClimateMode.HEAT, attr="mode")
    await node.wait_for("kitchen/kitchen", close(21.0), attr="target_temperature")
    await written(sim, K, 0x0509, u16(2100))


async def test_all_rooms_mode_fans_out_and_aggregates(node, sim: IconSim):
    await node.wait_for("all_rooms_mode", "Home")
    node.select("all_rooms_mode", "Away")
    await node.wait_for("all_rooms_mode", "Away")
    await written(sim, K, 0x100A, bytes([1]))
    await written(sim, B, 0x100A, bytes([1]))
    await node.wait_for("kitchen/kitchen", ClimatePreset.AWAY, attr="preset")
    await node.wait_for("bedroom", ClimatePreset.AWAY, attr="preset")
    # A thermostat-side change in one room makes the aggregate "Mixed".
    sim.set(B, 0x100A, bytes([2]))
    await node.wait_for("bedroom", ClimatePreset.SLEEP, attr="preset", timeout=3)
    await node.wait_for("all_rooms_mode", "Mixed")
    # "Mixed" is read-only: selecting it writes nothing. A later command acts as a barrier: the
    # node handles API commands and queued writes in order.
    n_writes = len(sim.writes())
    node.select("all_rooms_mode", "Mixed")
    node.number("kitchen/setpoint_min", 6.0)
    await written(sim, K, 0x0507, u16(600))
    assert [(w.idx, w.attrs[0]) for w in sim.writes()[n_writes:]] == [(K, 0x0507)]
    assert node.state("all_rooms_mode") == "Mixed"


async def test_all_rooms_off(node, sim: IconSim):
    await node.wait_for("all_rooms_mode", "Home")
    node.select("all_rooms_mode", "Off")
    await node.wait_for("all_rooms_mode", "Off")
    await node.wait_for("kitchen/kitchen", ClimateMode.OFF, attr="mode")
    await node.wait_for("bedroom", ClimateMode.OFF, attr="mode")
    await written(sim, K, 0x0509, u16(500))
    await written(sim, B, 0x0509, u16(500))


async def test_rejected_write_is_logged(node, sim: IconSim):
    from danfoss_sim import WriteRule

    sim.rules[(K, 0x0507)] = WriteRule(min=500, max=1000)
    await node.wait_for("kitchen/setpoint_min", close(5.0))
    node.number("kitchen/setpoint_min", 12.0)
    await node.wait_log(
        "write idx=0x31 attr=0x0507 rejected status=0x14 (value out of range)"
    )
    assert sim.get(K, 0x0507) == temp(5.0)


def _scheduled(sim: IconSim) -> None:
    sim.set(K, 0x100B, bytes([1]))


@pytest.mark.sim_setup.with_args(_scheduled)
async def test_room_running_schedule_is_forced_manual(node, sim: IconSim):
    await node.wait_log("idx=0x31 scheduled (0x100B=1) -> manual")
    await written(sim, K, 0x100B, bytes([0]))
    assert sim.get(K, 0x100B) == bytes([0])


def _floor_mode(sim: IconSim) -> None:
    sim.set(B, 0x030A, bytes([1]))


@pytest.mark.sim_setup.with_args(_floor_mode)
async def test_floor_mode_current_temperature_tracks_floor(node):
    await node.wait_for("bedroom_floor_sensor_mode", "Floor")
    await node.wait_for("bedroom", close(24.5), attr="current_temperature")
    await node.wait_for("bedroom_room_temperature", close(20.0))


def _faults(sim: IconSim) -> None:
    sim.set(
        K, 0x03F0, u16(0x0401)
    )  # floor sensor short + the "errors present" summary bit
    sim.set(
        B, 0x03F0, u16(0x0201)
    )  # RT touch error (also raised on low battery) + summary: not a Problem on a room


@pytest.mark.sim_setup.with_args(_faults)
async def test_room_fault_raises_problem(node):
    await node.wait_for("kitchen/problem", True)
    await node.wait_for("kitchen/fault", lambda s: s not in (None, "", "OK"))
    await node.wait_for("bedroom_fault", "RT touch error")
    assert node.state("bedroom_problem") is False


async def test_connection_lost_and_restored(node, sim: IconSim):
    await node.wait_for("connection", True)
    sim.drop = lambda _cmd: True
    await node.wait_for("connection", False, timeout=6)
    sim.drop = None
    await node.wait_for("connection", True, timeout=6)


async def test_late_reply_is_discarded_not_misattributed(node, sim: IconSim):
    """A reply that arrives after the timeout must be dropped, or every later reply would be
    attributed to the wrong request (no idx/attr echo on the wire)."""
    await node.wait_for("kitchen/battery", 87)
    fired = []

    def late_once(cmd) -> float:
        if not fired and not cmd.is_write and cmd.idx == K:
            fired.append(cmd)
            return 0.30  # > reply_timeout (200 ms), inside the resync window after it
        return 0.0

    sim.delay = late_once
    await node.wait_log("timeout on room idx=0x31", timeout=5)
    await node.wait_log("discarded stale 0x0D after timeout (resync)")
    # After resync, values still land on the right entities.
    sim.set(K, 0x0300, temp(19.75))
    await node.wait_for("kitchen/room_temperature", close(19.75), timeout=4)
    await node.wait_for("kitchen/battery", 87)
    await node.wait_for("bedroom_floor", close(24.5))
    assert not node.log_has("short reply")


async def test_discovery_inventory_and_yaml(node):
    await node.wait_log("discovery complete", timeout=10)
    assert node.log_has(
        "Room 1 (idx 0x31): RTbattery Display (wireless), fw 1.20, floor none, outputs #1"
    )
    assert node.log_has("Room 2 (idx 0x32): RTbattery Display (wireless), fw 1.20")
    assert node.log_has("Controller 1 (idx 0x01): fw 6.04, hw 1.02, sw 3.04")
    node.button("discover_config")
    await node.wait_log("discovered config (paste-ready")
    await node.wait_log(re.compile(r"\]: danfoss_icon:$"))
    await node.wait_log("      floor: true")
    await node.wait_log("----------------------------------------------------")


A = room_idx(1, controller=2)  # Attic, room 1 on secondary controller 2 (idx 0x40)


async def test_secondary_controller_room_is_addressed_by_rail(node, sim: IconSim):
    await node.wait_for("attic", close(15.5), attr="current_temperature")
    await node.wait_for("attic_room_temperature", close(15.5))
    await node.wait_for("rail_2_firmware_version", "6.10")
    # With more than one controller, every room says which one it is on.
    await node.wait_for("attic_controller", "2")
    await node.wait_for("bedroom_controller", "1")
    await node.wait_for("kitchen/controller", "1")
    # Room 1 on controller 2 is a different thermostat from room 1 on controller 1.
    await node.wait_for("kitchen/room_temperature", close(22.25))
    node.climate("attic", target_temperature=18.5)
    await node.wait_for("attic", close(18.5), attr="target_temperature")
    await written(sim, A, 0x0509, u16(1850))
    assert sim.get(K, 0x0509) == temp(21.0)
    await node.wait_log("discovery complete", timeout=15)
    assert node.log_has("controller 2 present: probing rooms 0x40-0x4E")
    # Discovery numbers rooms globally across controllers (1-45), so this is "Room 16".
    assert node.log_has("Room 16 (idx 0x40): RTbattery Display (wireless)")
    assert node.log_has("Controller 2 (idx 0x02): fw 6.10")
    assert not node.log_has("controller 3 present")
    node.button("discover_config")
    await node.wait_log("      controller: 2")
    await node.wait_log("  secondary_controllers:")
    await node.wait_log("      device_id: dev_secondary_2")


async def test_sleep_preset_edits_sleep_setpoint(node, sim: IconSim):
    await node.wait_for("kitchen/kitchen", close(21.0), attr="target_temperature")
    node.climate("kitchen/kitchen", preset=ClimatePreset.SLEEP)
    await node.wait_for("kitchen/kitchen", ClimatePreset.SLEEP, attr="preset")
    await node.wait_for("kitchen/kitchen", close(18.0), attr="target_temperature")
    await written(sim, K, 0x100A, bytes([2]))
    node.climate("kitchen/kitchen", target_temperature=17.5)
    await node.wait_for("kitchen/kitchen", close(17.5), attr="target_temperature")
    await written(sim, K, 0x050B, u16(1750))
    assert not sim.writes(K, 0x0509) and not sim.writes(K, 0x050A)


async def test_corrupted_reply_is_dropped_and_polling_recovers(node, sim: IconSim):
    await node.wait_for("kitchen/battery", 87)
    fired = []

    def corrupt_once(cmd) -> bool:
        if not fired and not cmd.is_write and cmd.idx == K:
            fired.append(cmd)
            return True
        return False

    sim.corrupt = corrupt_once
    await node.wait_log("bad CRC", timeout=5)
    # The request then times out (no valid reply) and the link stays up.
    await node.wait_log("timeout on room idx=0x31", timeout=5)
    sim.set(K, 0x0300, temp(26.0))
    await node.wait_for("kitchen/room_temperature", close(26.0), timeout=4)
    assert node.state("connection") is True
    assert not node.log_has("short reply")


async def test_write_to_read_only_attribute_is_rejected(node, sim: IconSim):
    from danfoss_sim import WriteRule

    sim.rules[(K, 0x0508)] = WriteRule(read_only=True)
    await node.wait_for("kitchen/setpoint_max", close(35.0))
    node.number("kitchen/setpoint_max", 30.0)
    await node.wait_log(
        "write idx=0x31 attr=0x0508 rejected status=0x15 (read-only / protected)"
    )
    assert sim.get(K, 0x0508) == temp(35.0)


def _outputs(sim: IconSim) -> None:
    # Kitchen on outputs 1 (slow) and 3 (fast), with a duty each as in Dual mode; the fast one counts.
    # Attic on output 2 of controller 2.
    sim.set(K, 0x1020, u16(0x0001))
    sim.set(K, 0x1022, u16(0x0004))
    sim.set(A, 0x1020, u16(0x0002))
    sim.set(output_idx(1), 0x030C, bytes([51]))
    sim.set(output_idx(3), 0x030C, bytes([146]))
    sim.set(output_idx(3), 0x03F0, u16(0x0201))
    sim.set(output_idx(2), 0x030C, bytes([255]))  # not the Attic's: controller 1
    sim.set(output_idx(2, controller=2), 0x030C, bytes([51]))
    sim.set(1, 0x03F0, u16(0x0102))  # the controller's summary of the output error ...
    sim.set(LOCAL_IDX, 0x110C, bytes([12]))  # ... and its alarm for the same


@pytest.mark.sim_setup.with_args(_outputs)
async def test_heating_demand_and_output_error(node, sim: IconSim):
    await node.wait_for("kitchen/heating_demand", close(146 / 2.55), timeout=10)
    # The room says which output failed, the controller only that one did (and not twice).
    await node.wait_for("kitchen/fault", "No actuator detected on #3")
    await node.wait_for("kitchen/problem", True)
    await node.wait_for("problem", True)
    assert node.state("fault") == "Output error"
    await node.wait_for("attic_heating_demand", close(20.0))
    await node.wait_for("attic_fault", "OK")
    await node.wait_for("attic_problem", False)
    # Follows the outputs' own poll interval (10 s).
    sim.set(output_idx(3), 0x030C, bytes([0]))
    await node.wait_for("kitchen/heating_demand", 0, timeout=14)
    # Reading the controller's own index must not bring the rooms' schedule handling along.
    assert not any(c.idx == LOCAL_IDX and 0x100B in c.attrs for c in sim.commands)


def _cooling(sim: IconSim) -> None:
    _outputs(sim)
    sim.set(1, 0x107E, bytes([1]))  # controller 1 only


@pytest.mark.sim_setup.with_args(_cooling)
async def test_heating_demand_is_zero_while_cooling(node):
    await node.wait_for("attic_heating_demand", close(20.0), timeout=10)
    await node.wait_for("kitchen/heating_demand", 0)


def _alarm(sim: IconSim) -> None:
    sim.set(LOCAL_IDX, 0x110C, bytes([10]))
    sim.set(K, 0x03F0, u16(0x0101))
    sim.set(K, 0x1020, u16(0x000D))  # outputs 1, 3 and 4
    for number, code in ((1, 0x0101), (3, 0x0201), (4, 0x0201)):
        sim.set(output_idx(number), 0x03F0, u16(code))


@pytest.mark.sim_setup.with_args(_alarm)
async def test_faults_from_both_sources_are_combined(node):
    # An alarm that no error code covers. Controller 2 is not the one that reports it.
    await node.wait_for("fault", "Er10: Repeater missing", timeout=10)
    await node.wait_for("problem", True)
    await node.wait_for("rail_2_fault", "OK")
    await node.wait_for(
        "kitchen/fault",
        "Thermostat missing, No actuator detected on #3, #4, Overload on #1",
        timeout=10,
    )
    await node.wait_for("kitchen/problem", True)


def _unsupported(sim: IconSim) -> None:
    _outputs(sim)
    sim.missing = {
        (output_idx(1), 0x03F0),
        (output_idx(3), 0x03F0),
        (LOCAL_IDX, 0x110C),
    }
    sim.set(1, 0x03F0, u16(0))


@pytest.mark.sim_setup.with_args(_unsupported)
async def test_unsupported_attributes_affect_nothing_else(node):
    await node.wait_log("read output idx=0x04 attr=0x03F0 status=0x12", timeout=10)
    await node.wait_log("read controller idx=0x8B attr=0x110C status=0x12", timeout=10)
    await node.wait_for("kitchen/heating_demand", close(146 / 2.55))
    await node.wait_for("kitchen/fault", "OK")
    await node.wait_for("fault", "OK")


async def test_register_trace_logs_raw_changes(node, sim: IconSim):
    # 0x04 / 0x030C is known to the simulator, 0x1015 is not (see configs/host-basic.yaml).
    await node.wait_log("trace idx=0x04 attr=0x030C value=00")
    await node.wait_log(
        "trace idx=0x04 attr=0x1015 status=0x12 (attribute not found (read))"
    )
    sim.set(0x04, 0x030C, bytes([0x7F]))
    await node.wait_log("trace idx=0x04 attr=0x030C value=7f")
    await node.wait_for("trace_04_030c", 127)
    # The unsupported attribute must not disturb normal polling.
    sim.set(K, 0x0300, temp(23.0))
    await node.wait_for("kitchen/room_temperature", close(23.0), timeout=4)
