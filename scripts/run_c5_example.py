"""Reproduce the C5 demonstrator and optionally run one exploratory CalculiX case."""

from __future__ import annotations

import argparse
from pathlib import Path

from core.project import load_project
from scripts.run_project import run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/c5-example"),
                        help="New run directory (default: runs/c5-example)")
    parser.add_argument("--solve", choices=["DVP-04-WORK", "DVP-04-STIFF-X", "DVP-04-STIFF-Z", "all"],
                        help="Run one nominal, exploratory case, or all eight, with the installed CalculiX "
                             "executable, then write the M9 report")
    args = parser.parse_args()
    return run(parser, args, load_project())


if __name__ == "__main__":
    raise SystemExit(main())
