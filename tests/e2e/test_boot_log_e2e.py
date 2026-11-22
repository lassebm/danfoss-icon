"""The example config's boot log: warnings from startup reach a log viewer that connects later."""

from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.asyncio


async def test_boot_warnings_are_replayed_over_the_api(node):
    for _ in range(int(6 / 0.05)):
        if any("Replaying boot logs" in line for line in node.api_log):
            break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError("no boot log replay over the API")
    # Replayed lines carry an "@<ms>ms" header. This warning was logged during setup, before any
    # client could subscribe, so the replay is the only way it arrives.
    replayed = [line for line in node.api_log if line.startswith("@")]
    assert any("waiting for client connection" in line for line in replayed)
