"""Bounded real-producer tests; no production entrypoint or model calls."""

import json
import asyncio
import pytest
import inspect
import socket
from pathlib import Path
from unittest.mock import patch

from traitorsim.director_contract.producer import (
    CaptureError,
    Recorder,
    compile_capture,
    digest,
    encode,
)
from traitorsim.director_contract.producer_capture import (
    capture_directory,
    write_private,
)
from traitorsim.director_contract.producer_cli import main as replay_main

from traitorsim.director_contract.producer_capture import offline_guard, build_engine


@pytest.mark.parametrize("kind", ["async", "containerized"])
@pytest.mark.parametrize("reveal", [True, False])
def test_real_vertical(kind, reveal, tmp_path):
    async def run():
        engine = build_engine(kind, tmp_path, reveal=reveal)
        engine._emit_session_started()
        await engine._run_roundtable_phase_async()
        await engine._run_turret_phase_async()
        before = compile_capture(engine.director_recorder.export())
        engine.game_state.day += 1
        await engine._run_breakfast_phase_async()
        raw = engine.director_recorder.export()
        result = compile_capture(raw)
        assert result == compile_capture(raw)
        c = json.loads(raw)
        legacy = [
            json.loads(line)
            for line in engine.event_bus.events_path.read_bytes().splitlines()
        ]
        assert legacy == [r["event"] for r in c["records"] if r["kind"] == "event"]
        view = result.current_view(len(c["records"]))
        players = {p["id"]: p for p in view["players"]}
        assert players["p1"]["state"] == "banished"
        # Canon ordinary Round Tables always reveal the banished role.
        expect_role = True if kind == "async" else reveal
        assert ("role" in players["p1"]) is expect_role
        assert players["p2"]["state"] == "murdered"
        assert "role" not in players["p2"]
        old = before.current_view(len(c["records"]) - 2)
        assert next(p for p in old["players"] if p["id"] == "p2")["state"] == "alive"
        assert "terminal" not in view

    with offline_guard():
        asyncio.run(run())


def test_bootstrap_required():
    recorder = Recorder("offline", "async")
    with pytest.raises(CaptureError, match="^invalid producer capture$"):
        recorder.export()


def test_parser_generic():
    for raw in (b'{"x":1,"x":2}', b"{}", b'{"secret":NaN}'):
        with pytest.raises(CaptureError, match="^invalid producer capture$"):
            compile_capture(raw)


def test_recorder_failure_latched():
    recorder = Recorder("offline", "async")
    recorder.fail()
    with pytest.raises(CaptureError):
        recorder.export()


@pytest.mark.parametrize("kind", ["async", "containerized"])
def test_announcement_boundary(kind, tmp_path):
    async def run():
        engine = build_engine(kind, tmp_path)
        engine._emit_session_started()
        initial = compile_capture(engine.director_recorder.export()).current_view(1)
        await engine._run_turret_phase_async()
        raw = engine.director_recorder.export()
        compilation = compile_capture(raw)
        cursor = len(json.loads(raw)["records"])
        assert compilation.current_view(cursor) == initial
        assert "through_seq" not in initial
        # Canon does not publish a private turret murder. The omniscient
        # producer view stays alive until breakfast emits player_murdered.
        expected_state = "murdered" if kind == "containerized" else "alive"
        assert (
            next(
                p
                for p in compilation.current_view(cursor, "omniscient")["players"]
                if p["id"] == "p2"
            )["state"]
            == expected_state
        )
        engine.game_state.day = 2

        async def failure(*args):
            # Narration failure must not write murder_announced.
            c = engine.director_recorder.export()
            records = json.loads(c)["records"]
            assert not any(r["kind"] == "murder_announced" for r in records)
            if kind == "containerized":
                assert compile_capture(c).current_view(len(records)) == initial
            raise RuntimeError("scripted announcement failed")

        with patch.object(engine.gm, "announce_murder_async", failure):
            with pytest.raises(RuntimeError):
                await engine._run_breakfast_phase_async()
        failed = engine.director_recorder.export()
        assert not any(
            r["kind"] == "murder_announced" for r in json.loads(failed)["records"]
        )
        engine.game_state.day = 3
        await engine._run_breakfast_phase_async()
        finished = json.loads(engine.director_recorder.export())
        if kind == "async":
            # Canon breakfast publication is the reveal. There is no separate
            # murder_announced record, because there was no private turret log.
            murdered = [
                r
                for r in finished["records"]
                if r["kind"] == "event" and r["event"]["type"] == "player_murdered"
            ]
            assert len(murdered) == 1
            assert murdered[0]["event"]["payload"]["player_id"] == "p2"
            assert murdered[0]["event"]["day"] == 3
        else:
            announced = [
                r for r in finished["records"] if r["kind"] == "murder_announced"
            ]
            assert len(announced) == 1
            assert announced[0]["player_id"] == "p2"
            assert announced[0]["day"] == 3
        await engine._run_breakfast_phase_async()
        records = json.loads(engine.director_recorder.export())["records"]
        if kind == "async":
            assert (
                sum(
                    r["kind"] == "event" and r["event"]["type"] == "player_murdered"
                    for r in records
                )
                == 1
            )
        else:
            assert sum(r["kind"] == "murder_announced" for r in records) == 1

    with offline_guard():
        asyncio.run(run())


@pytest.mark.parametrize("kind", ["async", "containerized"])
def test_owned_roles_legacy_off_and_capture_failure(kind, tmp_path, caplog):
    with offline_guard():
        enabled = build_engine(kind, tmp_path / "enabled")
        disabled = build_engine(kind, tmp_path / "disabled", capture=False)
        assert (
            inspect.signature(type(enabled).__init__).parameters["director_recorder"].default
            is None
        )
        # Canon async emits session start from the lifecycle bootstrap, not from
        # the phase-graph cursor. The shared method must still be the only writer.
        source = inspect.getsource(type(enabled).run_game_async)
        owner = getattr(type(enabled), "_bootstrap_lifecycle_async", None)
        wired = source + (inspect.getsource(owner) if owner else "")
        assert "self._emit_session_started()" in wired
        assert "EventType.SESSION_STARTED" not in source
        enabled._emit_session_started()
        disabled._emit_session_started()
        a = json.loads(enabled.event_bus.events_path.read_text())
        b = json.loads(disabled.event_bus.events_path.read_text())
        a.pop("timestamp")
        b.pop("timestamp")
        assert a == b
        assert (
            enabled.event_bus.snapshot_path.read_bytes()
            == disabled.event_bus.snapshot_path.read_bytes()
        )
        assert all(set(p) == {"id", "name"} for p in a["payload"]["players"])
        original = enabled.director_recorder.export()
        saved_role = enabled.game_state.players[0].role
        enabled.game_state.players[0].role = enabled.game_state.players[1].role
        enabled.game_state.players[0].name = "mutated private sentinel"
        assert enabled.director_recorder.export() == original
        # Canon session validation counts traitors from the live roster.
        # Restore the role so the second emission stays a valid public log.
        enabled.game_state.players[0].role = saved_role
        with patch.object(
            enabled.director_recorder,
            "record",
            side_effect=ValueError("PRIVATE_SENTINEL"),
        ):
            enabled._emit_session_started()
        assert (
            json.loads(enabled.event_bus.snapshot_path.read_bytes())["players"][0][
                "display_name"
            ]
            == "mutated private sentinel"
        )
        assert len(enabled.event_bus.events_path.read_bytes().splitlines()) == 2
        assert "PRIVATE_SENTINEL" not in caplog.text
        with pytest.raises(CaptureError, match="^invalid producer capture$"):
            enabled.director_recorder.export()


@pytest.mark.parametrize("kind", ["async", "containerized"])
def test_bus_failure_missing_source_and_duplicate_names(kind, tmp_path):
    async def run():
        engine = build_engine(kind, tmp_path / "duplicate")
        engine.game_state.players[3].name = engine.game_state.players[2].name
        engine._emit_session_started()
        await engine._run_turret_phase_async()
        engine.game_state.day = 2
        await engine._run_breakfast_phase_async()
        c = json.loads(engine.director_recorder.export())
        if kind == "async":
            murdered = [
                r
                for r in c["records"]
                if r["kind"] == "event" and r["event"]["type"] == "player_murdered"
            ]
            assert murdered[-1]["event"]["payload"]["player_id"] == "p2"
        else:
            announced = [r for r in c["records"] if r["kind"] == "murder_announced"]
            assert announced[-1]["player_id"] == "p2"
        missing = build_engine(kind, tmp_path / "missing")
        missing._emit_session_started()
        missing.game_state.last_murder_victim = "Player 2"
        missing.game_state.day = 2
        await missing._run_breakfast_phase_async()
        assert all(
            r["kind"] == "event"
            for r in json.loads(missing.director_recorder.export())["records"]
        )
        with patch.object(
            missing.event_bus, "emit", side_effect=OSError("sink failed")
        ):
            missing._emit_session_started()
        with pytest.raises(CaptureError):
            missing.director_recorder.export()
        missing.event_bus = None
        missing._emit_session_started()
        with pytest.raises(CaptureError):
            missing.director_recorder.export()

    with offline_guard():
        asyncio.run(run())


@pytest.mark.parametrize("kind", ["async", "containerized"])
def test_hidden_world_differential(kind, tmp_path):
    async def run():
        views = []
        final = []
        for variant, target in enumerate(("p2", "p3")):
            engine = build_engine(
                kind, tmp_path / str(variant), target=target, reveal=False
            )
            if variant:
                engine.game_state.players[0].role, engine.game_state.players[4].role = (
                    engine.game_state.players[4].role,
                    engine.game_state.players[0].role,
                )
            engine._emit_session_started()
            await engine._run_roundtable_phase_async()
            await engine._run_turret_phase_async()
            c = engine.director_recorder.export()
            result = compile_capture(c)
            views.append(encode(result.current_view(len(json.loads(c)["records"]))))
            player = result.current_view(1, "player", "p7")
            assert not any("role" in p for p in player["players"])
            engine.game_state.day = 2
            await engine._run_breakfast_phase_async()
            c = engine.director_recorder.export()
            final.append(
                encode(compile_capture(c).current_view(len(json.loads(c)["records"])))
            )
        assert views[0] == views[1]
        assert final[0] != final[1]

    with offline_guard():
        asyncio.run(run())


def test_guard_and_no_clobber(tmp_path):
    with offline_guard():
        from traitorsim.core.game_engine_async import GameEngineAsync
        from traitorsim.core.game_engine_containerized import GameEngineContainerized
        import httpx

        with (
            socket.socket() as sock,
            pytest.raises(RuntimeError, match="offline boundary denied"),
        ):
            sock.connect(("127.0.0.1", 1))
        for constructor in (
            GameEngineAsync,
            GameEngineContainerized,
            httpx.Client,
            httpx.AsyncClient,
        ):
            # Avoid engine constructor logging/voice setup: directly probe denied GM.
            if constructor in (GameEngineAsync, GameEngineContainerized):
                from traitorsim.agents.game_master_interactions import (
                    GameMasterInteractions,
                )

                constructor = GameMasterInteractions
            with pytest.raises(RuntimeError, match="offline boundary denied"):
                constructor()
    destination = tmp_path / "private.json"
    write_private(destination, b"original")
    assert destination.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        write_private(destination, b"replacement")
    assert destination.read_bytes() == b"original"
    with pytest.raises(FileExistsError):
        capture_directory(tmp_path)


def test_strict_corruptions_and_cli(tmp_path, capsys):
    with offline_guard():
        engine = build_engine("async", tmp_path / "source")
        engine._emit_session_started()
        raw = engine.director_recorder.export()
    valid = json.loads(raw)
    bad = []
    for key, value in (
        ("ordinal", True),
        ("ordinal", 2),
        ("extra", "PRIVATE_SENTINEL"),
        ("sha256", "rewritten"),
    ):
        c = json.loads(raw)
        c["records"][0][key] = value
        bad.append(encode(c))
    for key, value in (
        ("session_id", "other"),
        ("day", True),
        ("type", "recruitment"),
        ("payload", {"PRIVATE_SENTINEL": "secret"}),
    ):
        c = json.loads(raw)
        e = c["records"][0]["event"]
        e[key] = value
        c["records"][0]["sha256"] = digest(encode(e))
        bad.append(encode(c))
    c = json.loads(raw)
    c["records"][0]["initial_roles"][0]["name"] = "conflict"
    bad.append(encode(c))
    c = json.loads(raw)
    c["records"].append(
        {
            "ordinal": 2,
            "kind": "murder_announced",
            "source_ordinal": 1,
            "player_id": "p2",
            "day": 2,
        }
    )
    bad.append(encode(c))
    bad += [
        b'{"secret":1,"secret":2}',
        b"[" * 30 + b"]" * 30,
        b" " * (2 * 1024 * 1024 + 1),
    ]
    for i, corruption in enumerate(bad):
        with pytest.raises(CaptureError, match="^invalid producer capture$"):
            compile_capture(corruption)
        path = tmp_path / f"bad-{i}.json"
        write_private(path, corruption)
        assert replay_main([str(path), "--cursor", "1"]) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "director-producer: invalid input or arguments\n"
    path = tmp_path / "valid.json"
    write_private(path, encode(valid))
    assert replay_main([str(path), "--cursor", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == compile_capture(raw).current_view(1)


def test_actual_event_copy_and_injected_source_fields(tmp_path):
    with offline_guard():
        engine = build_engine("async", tmp_path)
        returned = []
        normal_emit = engine.event_bus.emit

        def spy(*args, **kwargs):
            event = normal_emit(*args, **kwargs)
            returned.append(event)
            return event

        with patch.object(engine.event_bus, "emit", spy):
            engine._emit_session_started()
        raw = engine.director_recorder.export()
        returned[0].payload["players"][0]["name"] = "PRIVATE_SENTINEL"
        assert engine.director_recorder.export() == raw
        returned[0].__dict__["unrecognized_authority"] = "PRIVATE_SENTINEL"
        with pytest.raises(CaptureError, match="^invalid producer capture$"):
            engine.director_recorder.record(returned[0])
        with pytest.raises(CaptureError):
            engine.director_recorder.export()


@pytest.mark.parametrize("kind", ["async", "containerized"])
def test_banishment_role_conflict_latches(kind, tmp_path):
    async def run():
        engine = build_engine(kind, tmp_path)
        engine._emit_session_started()
        engine.game_state.players[1].role = engine.game_state.players[0].role
        await engine._run_roundtable_phase_async()
        assert not engine.game_state.players[1].alive
        assert engine.event_bus.snapshot_path.is_file()
        with pytest.raises(CaptureError):
            engine.director_recorder.export()

    with offline_guard():
        asyncio.run(run())


def test_generated_fixture_integrity_and_relationships():
    root = Path(__file__).parent / "fixtures/director_producer/generated"
    manifest = json.loads((root / "manifest.json").read_bytes())
    assert (
        manifest["generator"]
        == "traitorsim.director_contract.producer_capture.capture_directory"
    )
    for relative, expected in manifest["files"].items():
        assert digest((root / relative).read_bytes()) == expected
    for kind in ("async", "containerized"):
        for variant in ("hidden", "revealed"):
            sub = root / f"{kind}-{variant}"
            raw = (sub / "capture.json").read_bytes()
            result = compile_capture(raw)
            assert result.artifact == (sub / "contract.json").read_bytes()
            assert result.provenance == (sub / "provenance.json").read_bytes()
            mapping = json.loads(result.provenance)
            assert mapping["boundaries"] == (
                [0, 24, 24, 24, 26, 26, 28, 28, 30]
                if variant == "hidden"
                else [0, 24, 24, 24, 27, 27, 29, 29, 31]
            )
            assert result.current_view(6) == result.current_view(7)
            assert result.current_view(7) != result.current_view(8)
            assert len(mapping["sources"][5]["sequences"]) == 2
            # Hand-authored corruptions stay in test memory, never generated fixtures.
            for mutation in (
                "future",
                "wrong_subject",
                "early",
                "duplicate",
                "rewrite",
                "roles",
                "boolflag",
                "unknown",
            ):
                bad = json.loads(raw)
                marker = bad["records"][-1]
                if mutation == "future":
                    marker["source_ordinal"] = 9
                elif mutation == "wrong_subject":
                    marker["player_id"] = "p3"
                elif mutation == "early":
                    bad["records"][-2]["event"]["phase"] = "turret"
                    bad["records"][-2]["event"]["payload"]["phase"] = "turret"
                    bad["records"][-2]["sha256"] = digest(
                        encode(bad["records"][-2]["event"])
                    )
                elif mutation == "duplicate":
                    bad["records"].append(dict(marker, ordinal=9))
                elif mutation == "rewrite":
                    bad["records"][5]["event"]["payload"]["player_id"] = "p3"
                elif mutation == "roles":
                    bad["records"][0]["initial_roles"] = None
                else:
                    event = bad["records"][3]["event"]
                    if mutation == "boolflag":
                        event["payload"]["role_revealed"] = 1
                    else:
                        event["payload"]["private_authority"] = "PRIVATE_SENTINEL"
                    bad["records"][3]["sha256"] = digest(encode(event))
                with pytest.raises(CaptureError, match="^invalid producer capture$"):
                    compile_capture(encode(bad))
