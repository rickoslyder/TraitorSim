"""Read-only local replay of private producer captures; lenses are not auth."""

import argparse
import sys

from .producer import MAX_BYTES, CaptureError, compile_capture, encode


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CaptureError("invalid producer capture")


def main(argv=None):
    parser = Parser(description=__doc__)
    parser.add_argument("capture")
    parser.add_argument("--cursor", type=int, required=True)
    parser.add_argument(
        "--view", choices=("public", "player", "omniscient"), default="public"
    )
    parser.add_argument("--viewer-id")
    try:
        args = parser.parse_args(argv)
        with open(args.capture, "rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        result = compile_capture(raw).current_view(
            args.cursor, args.view, args.viewer_id
        )
        print(encode(result).decode("ascii"))
        return 0
    except (ValueError, OSError, RecursionError, OverflowError):
        print("director-producer: invalid input or arguments", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
