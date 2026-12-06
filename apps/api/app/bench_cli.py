"""Console script shim ensuring repository root is on `sys.path` before invoking `services.benchmark.cli`."""
from __future__ import annotations

import sys

from app import _paths as _paths
from services.benchmark.cli import main as _bench_main


def main() -> None:
    sys.exit(_bench_main())
