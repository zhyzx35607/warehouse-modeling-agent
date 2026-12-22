"""Command-line interface for version 1 slotting JSON."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .models import SlottingInput
from .optimizer import optimize


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Optimize SKU warehouse locations")
    parser.add_argument("input", nargs="?", default="-", help="versioned JSON file; defaults to stdin")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        result = optimize(SlottingInput.from_dict(json.loads(raw)))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        json.dump({"error": str(exc)}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    json.dump(result, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if result["feasible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
