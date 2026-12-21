#!/usr/bin/env python3
"""Repository and wheel wrapper for the package client CLI."""

from pathlib import Path
import sys

SRC = Path(__file__).resolve().parents[1] / "src"
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def main() -> None:
    try:
        from jike.client_cli import main as run
    except ImportError as exc:
        raise RuntimeError(f"Could not import jike (checked {SRC}); run 'pip install jike-skill'") from exc
    run()


if __name__ == "__main__":
    main()
