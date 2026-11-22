"""Bounded local-file CLI; deliberately separate from the pure data core."""

import argparse
import json
import sys
from typing import NoReturn

from . import ContractError, canonical_json, project

MAX_BYTES = 4 * 1024 * 1024


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise ContractError("invalid arguments")


def unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("invalid input")
        result[key] = value
    return result


def invalid_constant(value: str) -> None:
    raise ContractError("invalid input")


def main(argv: list[str] | None = None) -> int:
    parser = Parser(
        description="Offline director contract candidate (lenses are not authentication)"
    )
    parser.add_argument("fixture")
    parser.add_argument("--through-seq", type=int, required=True)
    parser.add_argument(
        "--view", choices=("public", "player", "omniscient"), default="public"
    )
    parser.add_argument("--viewer-id")
    try:
        args = parser.parse_args(argv)
        with open(args.fixture, "rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ContractError("invalid input")
        value = json.loads(
            raw, object_pairs_hook=unique_object, parse_constant=invalid_constant
        )
        result = project(value, args.through_seq, args.view, args.viewer_id)
        print(canonical_json(result))
        return 0
    except (ContractError, ValueError, OSError, RecursionError, OverflowError):
        # Never print Pydantic errors, parser errors, offending values or paths.
        print("director-contract: invalid input or arguments", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
