"""Build and run the host C++ unit tests (tests/unit/*.cpp)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

UNIT = Path(__file__).parent / "unit"
CXX = os.environ.get("CXX") or shutil.which("c++") or "c++"


@pytest.mark.parametrize("source", sorted(UNIT.glob("*.cpp")), ids=lambda p: p.stem)
def test_unit(source: Path, tmp_path: Path) -> None:
    exe = tmp_path / source.stem
    build = subprocess.run(
        [CXX, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-o", str(exe), str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
