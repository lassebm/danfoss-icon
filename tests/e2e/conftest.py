from __future__ import annotations

from pathlib import Path

from danfoss_sim import IconSim, PtyLink
from harness import Node, compile_host, exclusive
import pytest
import pytest_asyncio

HERE = Path(__file__).parent
API_PORT = 16053
# The host UART only accepts a two-level device path (/dir/name); the pty terminal end is symlinked here.
UART_PORT = Path("/tmp/danfoss-icon-e2e.pty")


@pytest.fixture(scope="session")
def e2e_lock():
    with exclusive(Path("/tmp/danfoss-icon-e2e.lock")):
        yield


@pytest.fixture(scope="session")
def firmware(e2e_lock) -> Path:
    return compile_host(
        HERE / "configs" / "host-basic.yaml",
        {"api_port": str(API_PORT), "uart_port": str(UART_PORT)},
    )


@pytest.fixture
def sim(request: pytest.FixtureRequest) -> IconSim:
    """Default topology: primary controller + room 1 (Kitchen) + room 2 (Bedroom, floor sensor),
    and secondary controller 2 with its room 1 (Attic).
    A test can adjust the model before boot with @pytest.mark.sim_setup.with_args(fn), fn(sim)."""
    s = IconSim()
    s.add_controller(1)
    s.add_room(1, temperature=22.25, home=21.0, away=17.0, sleep=18.0)
    s.add_room(2, temperature=20.0, floor=24.5, home=20.0)
    s.add_controller(2, fw="6.10")
    s.add_room(1, controller=2, temperature=15.5, home=16.0)
    s.set(0x00, 0x0016, bytes([0x00, 0x12, 0xD6, 0x87]))  # serial 1234567
    if marker := request.node.get_closest_marker("sim_setup"):
        marker.args[0](s)
    return s


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    """Attach the node's log to a failing test's report, for debugging (and CI)."""
    outcome = yield
    report = outcome.get_result()
    node = getattr(item, "_e2e_node", None)
    if report.failed and node is not None:
        report.sections.append(("node log (tail)", "\n".join(node.log[-300:])))


@pytest_asyncio.fixture
async def node(
    firmware: Path, sim: IconSim, tmp_path: Path, request: pytest.FixtureRequest
):
    link = PtyLink(sim, UART_PORT).start()
    n = Node(firmware, API_PORT, tmp_path / "prefs")
    request.node._e2e_node = n
    try:
        await n.start()
        yield n
    finally:
        await n.stop()
        link.stop()
