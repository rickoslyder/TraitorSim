"""Explicit offline producer capture. Run with PYTHONPATH=src; never a full game."""

from traitorsim.director_contract.producer_cli import Parser
import sys

from traitorsim.director_contract.producer_capture import capture_directory


def main(argv=None):
    parser = Parser(description=__doc__)
    parser.add_argument("destination", help="absolute path to a new directory")
    try:
        args = parser.parse_args(argv)
        capture_directory(args.destination)
    except Exception:
        print("director-producer: capture failed", file=sys.stderr)
        return 2
    print(
        "Captured both engines, two disclosure variants; repeat compilation verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
