"""Keep the simulator's attribute model in step with the component (no firmware build needed)."""

from __future__ import annotations

from pathlib import Path
import re

from danfoss_sim import ATTR_SIZES, IconSim, crc16_modbus, parse_command, room_idx

PROTOCOL_H = (
    Path(__file__).parents[2] / "esphome" / "components" / "danfoss_icon" / "protocol.h"
)


def component_sizes() -> dict[int, int]:
    """Map attr -> size, parsed from the switch in protocol.h's attr_value_size()."""
    src = PROTOCOL_H.read_text()
    body = src[src.index("inline size_t attr_value_size(") :]
    body = body[: body.index("\n}\n")]
    sizes: dict[int, int] = {}
    pending: list[int] = []
    for line in body.splitlines():
        pending += [int(h, 16) for h in re.findall(r"case 0x([0-9A-Fa-f]{4}):", line)]
        if m := re.search(r"return (\d+);", line):
            for attr in pending:
                sizes[attr] = int(m.group(1))
            pending = []
    return sizes


def test_simulator_sizes_match_protocol_h():
    sizes = component_sizes()
    assert len(sizes) > 20, "parsing attr_value_size() found too few cases"
    mismatched = {
        f"0x{a:04X}": (s, sizes.get(a))
        for a, s in ATTR_SIZES.items()
        if sizes.get(a) != s
    }
    assert not mismatched, f"(simulator, protocol.h) sizes differ: {mismatched}"


def test_room_index_formula():
    # docs/PROTOCOL.md: Room n on controller c is 0x31 + (c-1)*15 + (n-1).
    assert room_idx(1) == 0x31
    assert room_idx(15) == 0x3F
    assert room_idx(1, 2) == 0x40
    assert room_idx(15, 3) == 0x5D


def test_simulator_reply_framing():
    sim = IconSim()
    sim.add_room(1, temperature=24.42)
    # READ room 1 attr 0x0300: the reference frame from tests/unit/test_protocol.cpp.
    cmd = parse_command(bytes.fromhex("010a010c3110030035de"))
    assert cmd is not None and not cmd.is_write and cmd.attrs == [0x0300]
    reply = sim.handle(cmd)
    assert reply == bytes.fromhex("0109010d00098ab3c2")
    assert crc16_modbus(reply[:-2]) == reply[-2] | (reply[-1] << 8)
