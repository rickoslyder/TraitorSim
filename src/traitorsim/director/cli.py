"""Offline CLI. All paths are bounded to cwd; artifacts are exclusive mode-0600 writes."""

import argparse
import json
import os
from pathlib import Path
import stat

from .compiler import _compile_records
from .models import DirectorRound, InputEvent
from .projection import project_frame

MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_EVENTS = 100000


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise ValueError("non-finite JSON constant")


def _json(text: str):
    return json.loads(text, object_pairs_hook=_object, parse_constant=_constant)


def _open_bounded(path: str, flags: int) -> int:
    """Walk relative to a pinned cwd fd; reject symlinks and traversal, including races."""
    root = Path.cwd().resolve()
    candidate = Path(path)
    if ".." in candidate.parts:
        raise ValueError("path traversal not allowed")
    if candidate.is_absolute():
        try:
            candidate = candidate.relative_to(root)
        except ValueError:
            raise ValueError("path outside cwd") from None
    if not candidate.parts:
        raise ValueError("file path required")
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in candidate.parts[:-1]:
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            os.close(directory)
            directory = child
        fd = os.open(
            candidate.parts[-1],
            flags | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=directory,
        )
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise ValueError("regular file required")
        return fd
    finally:
        os.close(directory)


def _read(path: str) -> str:
    with os.fdopen(_open_bounded(path, os.O_RDONLY), "rb") as stream:
        data = stream.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds size limit")
    return data.decode("utf-8")


def load_events(path: str) -> list[InputEvent]:
    lines = _read(path).splitlines()
    if not lines or len(lines) > MAX_EVENTS:
        raise ValueError("invalid event count")
    events = []
    for index, line in enumerate(lines):
        try:
            events.append(InputEvent.model_validate(_json(line)))
        except (ValueError, TypeError):
            raise ValueError(f"invalid event at original line index {index}") from None
    return events


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    compile_parser = commands.add_parser("compile")
    compile_parser.add_argument("--events", required=True)
    compile_parser.add_argument("--session", required=True)
    compile_parser.add_argument("--day", type=int)
    compile_parser.add_argument("--output", required=True)
    frame_parser = commands.add_parser("frame")
    frame_parser.add_argument("--input", required=True)
    frame_parser.add_argument(
        "--pov", choices=["faithful", "traitor", "omniscient"], required=True
    )
    frame_parser.add_argument("--viewer")
    frame_parser.add_argument("--time-ms", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            artifact = _compile_records(
                load_events(args.events), args.session, args.day
            )
            data = artifact.model_dump_json(indent=2) + "\n"
            # O_EXCL also rejects existing input/output aliases and hard links.
            with os.fdopen(
                _open_bounded(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL),
                "w",
                encoding="utf-8",
            ) as stream:
                stream.write(data)
            print(f"Private compile artifact written: {Path(args.output).absolute()}")
        else:
            artifact = DirectorRound.model_validate(_json(_read(args.input)))
            frame = project_frame(artifact, args.pov, args.time_ms, args.viewer)
            print(frame.model_dump_json(exclude_none=True))
        return 0
    except (ValueError, TypeError, OSError):
        # Never echo Pydantic input_value, raw payloads, or hidden outcomes.
        parser.exit(
            2,
            "director: rejected invalid input, artifact, viewer, or bounded file path; no overwrite permitted\n",
        )


if __name__ == "__main__":
    raise SystemExit(main())
