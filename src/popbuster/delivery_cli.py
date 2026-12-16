"""Command-line helpers for staging a Popbuster library package."""

from __future__ import annotations

import argparse
from pathlib import Path

from popbuster.delivery import LibraryPackageUpdater


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify and install a local Popbuster library update package."
    )
    parser.add_argument("source", type=Path, help="Package directory containing popbuster-package.json.")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[2]
    result = LibraryPackageUpdater(project_root, args.source.expanduser()).refresh()
    if result.succeeded:
        if result.updated:
            print(result.detail)
        else:
            print("This Popbuster library package is already installed.")
        return 0
    print(f"Package installation failed: {result.detail}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
