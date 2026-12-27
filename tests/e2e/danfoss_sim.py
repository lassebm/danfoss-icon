"""Simulated Danfoss Icon controller for host-platform end-to-end tests.

Speaks the controller side of the RJ45 attribute protocol described in docs/PROTOCOL.md over a
pseudo-terminal: it answers 0x0C read/write commands with 0x0D responses. The firmware under test
(an ESPHome `host` build) opens the pty's terminal end as its UART.

The model is deliberately small: a dict of (idx, attr) -> value bytes, with optional per-attribute
write rules (min/max range, read-only). It mirrors our understanding of the protocol, so it
catches regressions in the component but can't prove the protocol model itself is right.
"""

from __future__ import annotations

from collections.abc import Callable
import contextlib
from dataclasses import dataclass, field
import os
from pathlib import Path
import select
import threading
import time
import tty

SYNC = 0x01
FIXED = 0x01
CMD_COMMAND = 0x0C
CMD_RESPONSE = 0x0D

# Reason codes: the low nibble of the status byte (see rejected()).
STATUS_OK = 0x00
STATUS_BAD_INDEX = 0x01
STATUS_NOT_FOUND_READ = 0x02
STATUS_NOT_FOUND_WRITE = 0x03
STATUS_OUT_OF_RANGE = 0x04
STATUS_READ_ONLY = 0x05
STATUS_LENGTH = 0x07

TEMP_INVALID = 0x8000

# Value sizes (bytes) per attribute, per docs/PROTOCOL.md. A read of an attribute not listed here
# is answered with STATUS_NOT_FOUND_READ.
ATTR_SIZES: dict[int, int] = {
    0x0015: 4,  # revision (hw u16, sw u16)
    0x0016: 4,  # serial
    0x007F: 6,  # firmware version, length-prefixed ASCII
    0x0080: 7,  # device descriptor
    0x0300: 2,  # room temperature
    0x0304: 2,  # floor temperature
    0x030A: 1,  # floor-sensor mode
    0x030C: 1,  # output duty
    0x030F: 1,  # battery
    0x03F0: 2,  # error code
    0x0507: 2,  # setpoint min
    0x0508: 2,  # setpoint max
    0x0509: 2,  # home setpoint
    0x050A: 2,  # away setpoint
    0x050B: 2,  # sleep setpoint
    0x050C: 2,  # floor min
    0x050D: 2,  # floor max
    0x100A: 1,  # room mode
    0x100B: 1,  # room control
    0x1013: 1,  # heating/cooling state
    0x1020: 2,  # output bitmap, slow
    0x1021: 2,  # output bitmap, medium
    0x1022: 2,  # output bitmap, fast
    0x107E: 1,  # controller heat/cool mode
    0x110C: 1,  # alarm code
}

ROOM_BASE = 0x31
OUTPUT_BASE = 0x04
LOCAL_IDX = 0x8B
MAX_IDX = LOCAL_IDX


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def frame(payload: bytes) -> bytes:
    """Wrap `payload` (cmd + rest) into a full frame with sync, len, fixed byte and CRC."""
    body = bytes([SYNC, len(payload) + 5, FIXED]) + payload
    crc = crc16_modbus(body)
    return body + bytes([crc & 0xFF, crc >> 8])


def response(status: int, value: bytes = b"") -> bytes:
    return frame(bytes([CMD_RESPONSE, status]) + value)


def rejected(reason: int, position: int = 1) -> bytes:
    """Error reply: the failing attribute's 1-based position goes in the status' high nibble."""
    return response((position << 4) | reason)


def u16(v: int) -> bytes:
    return bytes([(v >> 8) & 0xFF, v & 0xFF])


def temp(c: float | None) -> bytes:
    return u16(TEMP_INVALID if c is None else round(c * 100))


def verstr(s: str, size: int = 6) -> bytes:
    raw = s.encode()[: size - 1]
    return (bytes([len(raw)]) + raw).ljust(size, b"\x00")


def room_idx(number: int, controller: int = 1) -> int:
    return ROOM_BASE + (controller - 1) * 15 + (number - 1)


def output_idx(number: int, controller: int = 1) -> int:
    return OUTPUT_BASE + (controller - 1) * 15 + (number - 1)


@dataclass
class Command:
    idx: int
    is_write: bool
    attrs: list[int]
    value: bytes = b""


def parse_command(f: bytes) -> Command | None:
    """Parse one complete, CRC-checked 0x0C frame. Returns None for anything else."""
    if len(f) < 8 or f[0] != SYNC or f[2] != FIXED or f[3] != CMD_COMMAND:
        return None
    idx, counts = f[4], f[5]
    n1, n2 = counts & 0x0F, counts >> 4
    if n1 == 1 and n2 == 0:  # single-attribute write
        attr = (f[6] << 8) | f[7]
        return Command(idx, True, [attr], bytes(f[8:-2]))
    if n1 == 0 and n2 >= 1:
        attrs = [(f[6 + 2 * i] << 8) | f[7 + 2 * i] for i in range(n2)]
        return Command(idx, False, attrs)
    return None


@dataclass
class WriteRule:
    min: int | None = None
    max: int | None = None
    read_only: bool = False


@dataclass
class IconSim:
    """Attribute store + protocol responder. Thread-safe for the test thread reading state."""

    store: dict[tuple[int, int], bytes] = field(default_factory=dict)
    rules: dict[tuple[int, int], WriteRule] = field(default_factory=dict)
    # Every command received, in order (for assertions).
    commands: list[Command] = field(default_factory=list)
    # (idx, attr) pairs whose read is answered as if the controller didn't have the attribute.
    missing: set[tuple[int, int]] = field(default_factory=set)
    # Hook: return True to drop (not answer) this command, to simulate a lost reply.
    drop: Callable[[Command], bool] | None = None
    # Hook: seconds to wait before answering this command (simulates a slow/late reply).
    delay: Callable[[Command], float] | None = None
    # Hook: return True to send this command's reply with a broken CRC (line noise).
    corrupt: Callable[[Command], bool] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    # --- model setup -------------------------------------------------------------------------
    def set(self, idx: int, attr: int, value: bytes) -> None:
        with self.lock:
            self.store[(idx, attr)] = value

    def get(self, idx: int, attr: int) -> bytes | None:
        with self.lock:
            return self.store.get((idx, attr))

    def add_controller(
        self, idx: int = 1, fw: str = "6.04", hw: int = 0x0102, sw: int = 0x0304
    ) -> None:
        self.set(idx, 0x0015, u16(hw) + u16(sw))
        self.set(idx, 0x007F, verstr(fw))
        self.set(idx, 0x03F0, u16(0))
        for attr in (0x0015, 0x007F, 0x03F0):
            self.rules[(idx, attr)] = WriteRule(read_only=True)

    def add_room(
        self,
        number: int,
        controller: int = 1,
        *,
        temperature: float = 21.5,
        floor: float | None = None,
        home: float = 21.0,
        away: float = 17.0,
        sleep: float = 18.0,
        sp_min: float = 5.0,
        sp_max: float = 35.0,
        mode: int = 0,
        control: int = 0,
        battery: int = 87,
        heating: int = 0,
        product: int = 0x8030,
        outputs: int = 0x0001,
    ) -> int:
        idx = room_idx(number, controller)
        s = self.set
        s(idx, 0x0080, bytes([0, number, controller, 0]) + u16(product) + b"\x00")
        s(idx, 0x007F, verstr("1.20"))
        s(idx, 0x0300, temp(temperature))
        s(idx, 0x0304, temp(floor))
        s(idx, 0x030A, bytes([0]))
        s(idx, 0x030F, bytes([battery]))
        s(idx, 0x03F0, u16(0))
        s(idx, 0x0507, temp(sp_min))
        s(idx, 0x0508, temp(sp_max))
        s(idx, 0x0509, temp(home))
        s(idx, 0x050A, temp(away))
        s(idx, 0x050B, temp(sleep))
        s(idx, 0x050C, temp(18.0))
        s(idx, 0x050D, temp(29.0))
        s(idx, 0x100A, bytes([mode]))
        s(idx, 0x100B, bytes([control]))
        s(idx, 0x1013, bytes([heating]))
        s(idx, 0x1020, u16(outputs))
        s(idx, 0x1021, u16(0))
        s(idx, 0x1022, u16(0))
        # Preset setpoints (0x0509-0x050B) are range-checked against the room's current
        # setpoint min/max (0x0507/0x0508); see _limits().
        for attr in (0x0300, 0x0304, 0x0080, 0x007F, 0x030F, 0x1013):
            self.rules[(idx, attr)] = WriteRule(read_only=True)
        return idx

    # --- protocol ----------------------------------------------------------------------------
    def _default_value(self, idx: int, attr: int) -> bytes:
        """Value for an attribute the model doesn't hold: zeroed, the way an empty slot answers.
        These replies (an empty room's descriptor ending in 0xFF, an absent controller's zero
        revision, 0x8000 temperatures) follow what the component's discovery expects, so they
        don't independently check it."""
        size = ATTR_SIZES[attr]
        if attr == 0x0080:
            return bytes(6) + b"\xff"
        if attr in (0x0300, 0x0304, 0x0507, 0x0508, 0x0509, 0x050A, 0x050B):
            return u16(TEMP_INVALID)
        return bytes(size)

    def _limits(self, idx: int, attr: int) -> WriteRule:
        """Preset setpoints must lie within the room's stored setpoint min/max."""
        lo, hi = self.store.get((idx, 0x0507)), self.store.get((idx, 0x0508))
        if attr in (0x0509, 0x050A, 0x050B) and lo is not None and hi is not None:
            return WriteRule(
                min=int.from_bytes(lo, "big"), max=int.from_bytes(hi, "big")
            )
        return WriteRule()

    def handle(self, cmd: Command) -> bytes:
        with self.lock:
            self.commands.append(cmd)
            if cmd.idx > MAX_IDX:
                return response(STATUS_BAD_INDEX)
            if cmd.is_write:
                attr = cmd.attrs[0]
                if attr not in ATTR_SIZES:
                    return rejected(STATUS_NOT_FOUND_WRITE)
                if len(cmd.value) < ATTR_SIZES[attr]:
                    return rejected(STATUS_LENGTH)
                rule = self.rules.get((cmd.idx, attr)) or self._limits(cmd.idx, attr)
                if rule.read_only:
                    return rejected(STATUS_READ_ONLY)
                if len(cmd.value) == 2 and (
                    rule.min is not None or rule.max is not None
                ):
                    v = (cmd.value[0] << 8) | cmd.value[1]
                    if (rule.min is not None and v < rule.min) or (
                        rule.max is not None and v > rule.max
                    ):
                        return rejected(STATUS_OUT_OF_RANGE)
                self.store[(cmd.idx, attr)] = bytes(cmd.value[: ATTR_SIZES[attr]])
                return response(STATUS_OK)
            out = b""
            for pos, attr in enumerate(cmd.attrs, start=1):
                if attr not in ATTR_SIZES or (cmd.idx, attr) in self.missing:
                    return rejected(STATUS_NOT_FOUND_READ, pos)
                out += self.store.get((cmd.idx, attr)) or self._default_value(
                    cmd.idx, attr
                )
            return response(STATUS_OK, out)

    def writes(self, idx: int | None = None, attr: int | None = None) -> list[Command]:
        with self.lock:
            return [
                c
                for c in self.commands
                if c.is_write
                and (idx is None or c.idx == idx)
                and (attr is None or c.attrs[0] == attr)
            ]


class PtyLink:
    """Owns a pty pair; exposes its terminal end via a stable symlink and runs `sim` on the controlling end."""

    def __init__(self, sim: IconSim, link_path: Path) -> None:
        self.sim = sim
        self.link_path = link_path
        self.ctrl_fd, self.uart_fd = os.openpty()
        tty.setraw(self.ctrl_fd)
        tty.setraw(self.uart_fd)
        link_path.parent.mkdir(parents=True, exist_ok=True)
        if link_path.is_symlink() or link_path.exists():
            link_path.unlink()
        self.tty_name = os.ttyname(self.uart_fd)
        link_path.symlink_to(self.tty_name)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> PtyLink:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        for fd in (self.ctrl_fd, self.uart_fd):
            with contextlib.suppress(OSError):
                os.close(fd)
        # Only remove the link if it is still ours (another run may have replaced it).
        if (
            self.link_path.is_symlink()
            and str(self.link_path.readlink()) == self.tty_name
        ):
            self.link_path.unlink()

    def _run(self) -> None:
        buf = bytearray()
        while not self._stop.is_set():
            r, _, _ = select.select([self.ctrl_fd], [], [], 0.05)
            if not r:
                continue
            try:
                chunk = os.read(self.ctrl_fd, 1024)
            except OSError:
                return
            buf += chunk
            while True:
                f = self._take_frame(buf)
                if f is None:
                    break
                cmd = parse_command(f)
                if cmd is None:
                    continue
                if self.sim.drop is not None and self.sim.drop(cmd):
                    with self.sim.lock:
                        self.sim.commands.append(cmd)
                    continue
                reply = self.sim.handle(cmd)
                wait = self.sim.delay(cmd) if self.sim.delay is not None else 0.0
                if wait:
                    time.sleep(wait)
                if self.sim.corrupt is not None and self.sim.corrupt(cmd):
                    reply = reply[:-1] + bytes([reply[-1] ^ 0xFF])
                os.write(self.ctrl_fd, reply)

    def _take_frame(self, buf: bytearray) -> bytes | None:
        while buf and buf[0] != SYNC:
            buf.pop(0)
        if len(buf) < 2:
            return None
        n = buf[1]
        if n < 7 or n > 128:
            buf.pop(0)
            return self._take_frame(buf)
        if len(buf) < n:
            return None
        f = bytes(buf[:n])
        if crc16_modbus(f[:-2]) != (f[-2] | (f[-1] << 8)):
            buf.pop(0)
            return self._take_frame(buf)
        del buf[:n]
        return f
