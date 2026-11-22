"""Explicit offline harness, NOT a game simulator or provider entrypoint."""

import asyncio
import logging
import os
import random
import socket
import subprocess
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from .producer import Recorder, compile_capture, digest, encode, require

_GUARDED = False


def denied(*args, **kwargs):
    raise RuntimeError("offline boundary denied")


@contextmanager
def offline_guard():
    """Deny network/process/provider construction; preserve asyncio socketpair."""
    global _GUARDED
    with ExitStack() as stack:
        for obj, attr in (
            (socket.socket, "connect"),
            (socket.socket, "connect_ex"),
            (socket, "create_connection"),
            (socket, "getaddrinfo"),
            (subprocess.Popen, "__init__"),
        ):
            stack.enter_context(patch.object(obj, attr, denied))
        from ..core import game_engine_async as ae
        from ..core import game_engine_containerized as ce
        import httpx

        stack.enter_context(patch.object(ae.GameMasterInteractions, "__init__", denied))
        stack.enter_context(patch.object(ae, "create_player_backend", denied))
        stack.enter_context(
            patch.object(ae.player_backend_mod, "create_player_backend", denied)
        )
        stack.enter_context(patch.object(httpx.AsyncClient, "__init__", denied))
        stack.enter_context(patch.object(httpx.Client, "__init__", denied))
        require(ce.GameMasterInteractions is ae.GameMasterInteractions)
        previous = _GUARDED
        state = random.getstate()
        random.seed(20260922)
        _GUARDED = True
        try:
            yield
        finally:
            _GUARDED = previous
            random.setstate(state)


class ScriptedGM:
    async def announce_banishment_async(self, *args, **kwargs):
        return "Scripted banishment announcement completed."

    async def announce_murder_async(self, *args, **kwargs):
        return "Scripted murder announcement completed."


class ScriptedPlayer:
    def __init__(self, player, target):
        self.player = player
        self.target = target
        self.tool_context = {}

    async def cast_vote_async(self):
        target = "p3" if self.player.id == "p1" else "p1"
        self.tool_context["vote_result"] = {
            "target": target,
            "round_id": "ordinary",
            "reasoning": "Scripted public ballot.",
        }
        return target

    async def choose_murder_victim_async(self, **kwargs):
        return self.target

    async def reflect_on_day_async(self, events):
        return None


def build_engine(kind, base_dir, *, reveal=True, target="p2", capture=True):
    """__new__ plus explicit fixed state: no real engine/provider constructor."""
    require(_GUARDED and Path(base_dir).is_absolute())
    from ..core.config import GameConfig
    from ..core.game_engine_async import GameEngineAsync
    from ..core.game_engine_containerized import GameEngineContainerized
    from ..core.game_state import GameState, Player, Role
    from ..events import EventBus

    require(kind in ("async", "containerized"))
    cls = GameEngineAsync if kind == "async" else GameEngineContainerized
    engine = cls.__new__(cls)
    engine.config = GameConfig(
        total_players=8,
        num_traitors=2,
        rule_set="custom",
        enable_recruitment=False,
        enable_shields=False,
        enable_seer=False,
        enable_death_list=False,
        enable_dramatic_entry=False,
        dagger_mode="never",
        final_player_count=7 if not reveal else 4,
        endgame_reveal_roles=False,
        voice_mode="disabled",
    )
    engine.game_state = GameState(
        players=[
            Player(
                id=f"p{i}",
                name=f"Player {i}",
                role=Role.TRAITOR if i in (0, 7) else Role.FAITHFUL,
            )
            for i in range(8)
        ]
    )
    engine.event_bus = EventBus(session_id="offline", base_dir=Path(base_dir))
    engine.director_recorder = Recorder("offline", kind) if capture else None
    engine.logger = logging.Logger("offline-scripted", level=logging.CRITICAL + 1)
    engine.gm = ScriptedGM()
    engine.player_agents = {
        p.id: ScriptedPlayer(p, target) for p in engine.game_state.players
    }
    engine._pending_ballot_rounds = {}
    engine._latest_vote_explanations = {}
    engine._published_ballot_round_ids = set()
    engine.agent_reasoning_by_day = {}
    engine.agent_urls = {}
    if kind == "containerized":

        async def votes():
            return {
                p.id: ("p3" if p.id == "p1" else "p1")
                for p in engine.game_state.alive_players
            }

        async def murder(*args):
            return target

        async def reflect(events):
            return None

        # These three boundaries otherwise issue HTTP requests; mechanics stay real.
        engine._collect_votes_parallel_async = votes
        engine._choose_murder_victim_http = murder
        engine._parallel_reflection_async = reflect
    return engine


def write_private(path, raw):
    """Explicit exclusive-create, 0600; no parent creation or overwrite."""
    path = Path(path)
    require(path.is_absolute() and type(raw) is bytes)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)


def capture_directory(destination):
    """Write four original captures and their compilations to a NEW private dir."""
    destination = Path(destination)
    require(destination.is_absolute())
    destination.mkdir(mode=0o700, parents=False, exist_ok=False)
    manifest = {
        "generator": "traitorsim.director_contract.producer_capture.capture_directory",
        "construction": "__new__; explicit fixed GameState and GameConfig; no SDK stubs",
        "guard": "network, subprocess, GM/backend and HTTP constructors denied",
        "real_methods": [
            "_emit_session_started",
            "_emit_event",
            "_run_roundtable_phase_async",
            "_resolve_vote_tie_async",
            "_run_turret_phase_async",
            "_run_breakfast_phase_async",
            "EventBus.emit",
            "EventBus.write_snapshot",
            "GameEvent.model_dump_json",
        ],
        "scripted": {
            "gm": "successful fixed banishment and murder narration",
            "votes": "all vote p1 except p1 votes p3; no tie",
            "murder": "p2",
            "reflection": "no-op",
            "roster": "p0..p7; p0,p7 traitor",
            "day": "1 then increment to 2",
            "seed": 20260922,
            "variants": "reveal false uses final_player_count=7; no endgame method invoked",
        },
        "files": {},
        "source_sha256": {},
    }
    root = Path(__file__).resolve().parents[3]
    source_paths = [
        Path(__file__),
        Path(__file__).with_name("producer.py"),
        root / "scripts/capture_director_producer.py",
    ]
    source_paths += [
        root / "src/traitorsim/core" / f"game_engine_{kind}.py"
        for kind in ("async", "containerized")
    ]
    source_paths += [
        root / "src/traitorsim/events" / f"{name}.py" for name in ("bus", "schemas")
    ]
    source_paths += [
        Path(__file__).with_name(f"{name}.py")
        for name in ("models", "projection", "__init__", "__main__")
    ]
    for path in source_paths:
        manifest["source_sha256"][str(path.relative_to(root))] = digest(
            path.read_bytes()
        )

    async def run():
        for kind in ("async", "containerized"):
            for reveal in (True, False):
                sub = destination / f"{kind}-{'revealed' if reveal else 'hidden'}"
                sub.mkdir(mode=0o700)
                engine = build_engine(kind, sub, reveal=reveal)
                engine._emit_session_started()
                await engine._run_roundtable_phase_async()
                await engine._run_turret_phase_async()
                engine.game_state.day += 1
                await engine._run_breakfast_phase_async()
                raw = engine.director_recorder.export()
                result = compile_capture(raw)
                require(result == compile_capture(raw))
                for filename, content in (
                    ("capture.json", raw),
                    ("contract.json", result.artifact),
                    ("provenance.json", result.provenance),
                ):
                    write_private(sub / filename, content)
                for path in sub.rglob("*"):
                    if path.is_file():
                        # Legacy EventBus is unchanged; protect its private outputs too.
                        path.chmod(0o600)
                        manifest["files"][str(path.relative_to(destination))] = digest(
                            path.read_bytes()
                        )

    with offline_guard():
        asyncio.run(run())
    write_private(destination / "manifest.json", encode(manifest))
    return manifest
