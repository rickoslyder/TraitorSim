"""Gate B7 tests for the sole mechanics authority and explicit Seer plan."""

import inspect

import pytest

from src.traitorsim import __main__ as cli
from src.traitorsim import __main_containerized__ as legacy_cli
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.engine_authority import (
    LEGACY_ENGINE_MESSAGE,
    UnsupportedLegacyEngineError,
)
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState
from src.traitorsim.events.projection import build_projection_from_state


@pytest.mark.parametrize("day", [0, -1, 21, True, 1.5, "10"])
def test_game_config_rejects_invalid_seer_mission_day(day) -> None:
    with pytest.raises((TypeError, ValueError), match="Seer mission day"):
        GameConfig(max_days=20, seer_mission_day=day)


def test_configured_seer_day_is_optional_and_cli_passes_it_exactly() -> None:
    omitted = cli.parse_args([])
    assert omitted.seer_mission_day is None
    assert cli.build_config(omitted, environ={}).seer_mission_day is None

    explicit = cli.parse_args(["--seer-mission-day", "10"])
    assert cli.build_config(explicit, environ={}).seer_mission_day == 10


@pytest.mark.asyncio
async def test_director_plan_is_installed_after_initialization_before_execution(
    monkeypatch,
) -> None:
    engine = GameEngineAsync(
        GameConfig(
            total_players=5,
            num_traitors=1,
            max_days=12,
            seer_mission_day=10,
            personality_generation="random",
            enable_event_log=False,
        )
    )
    observed = {}

    def reset_transient_state() -> None:
        engine.game_state = GameState()
        engine.game_state.seer_directives = []

    class StopAfterObservation(Exception):
        pass

    async def observe_start(*_args) -> None:
        observed["directives"] = list(engine.game_state.seer_directives)
        raise StopAfterObservation

    monkeypatch.setattr(engine, "_initialize_players", reset_transient_state)
    monkeypatch.setattr(engine.gm, "announce_game_start_async", observe_start)

    with pytest.raises(StopAfterObservation):
        await engine.run_game_async()

    assert len(observed["directives"]) == 1
    assert observed["directives"][0].day == 10
    assert engine.game_state.seer_directives == observed["directives"]
    public = build_projection_from_state(engine.game_state, "session-test").model_dump()
    assert "seer_directives" not in public
    assert "seer_mission_day" not in public


@pytest.mark.asyncio
async def test_omitted_director_plan_installs_no_directive(monkeypatch) -> None:
    engine = GameEngineAsync(
        GameConfig(
            total_players=5,
            num_traitors=1,
            max_days=12,
            seer_mission_day=None,
            personality_generation="random",
            enable_event_log=False,
        )
    )

    class StopAfterObservation(Exception):
        pass

    monkeypatch.setattr(engine, "_initialize_players", lambda: None)

    async def observe_start(*_args) -> None:
        assert engine.game_state.seer_directives == []
        raise StopAfterObservation

    monkeypatch.setattr(engine.gm, "announce_game_start_async", observe_start)
    with pytest.raises(StopAfterObservation):
        await engine.run_game_async()


def _legacy_engine_classes():
    from src.traitorsim.arena.engine import GameEngineArena
    from src.traitorsim.core.game_engine import GameEngine
    from src.traitorsim.core.game_engine_containerized import GameEngineContainerized
    from src.traitorsim.core.playable_engine import PlayableGameEngine
    from src.traitorsim.voice.game_engine_hitl import GameEngineHITL

    return (
        GameEngine,
        GameEngineContainerized,
        GameEngineArena,
        PlayableGameEngine,
        GameEngineHITL,
    )


@pytest.mark.parametrize("engine_class", _legacy_engine_classes())
def test_divergent_legacy_engine_construction_fails_closed(engine_class) -> None:
    with pytest.raises(UnsupportedLegacyEngineError) as caught:
        engine_class(GameConfig())
    assert str(caught.value) == LEGACY_ENGINE_MESSAGE


@pytest.mark.parametrize("engine_class", _legacy_engine_classes())
def test_divergent_legacy_engine_subclass_cannot_escape_guard(engine_class) -> None:
    mutations = {"new": False, "init": False}

    class AdversarialLegacySubclass(engine_class):
        def __new__(cls, *_args, **_kwargs):
            mutations["new"] = True
            return object.__new__(cls)

        def __init__(self, *_args, **_kwargs) -> None:
            mutations["init"] = True

    with pytest.raises(UnsupportedLegacyEngineError) as caught:
        AdversarialLegacySubclass(GameConfig())

    assert str(caught.value) == LEGACY_ENGINE_MESSAGE
    assert mutations == {"new": False, "init": False}


def test_unsupported_error_is_central_typed_and_stable() -> None:
    assert issubclass(UnsupportedLegacyEngineError, RuntimeError)
    assert LEGACY_ENGINE_MESSAGE == (
        "Legacy mechanics engines are unsupported; GameEngineAsync is the sole "
        "executable mechanics authority."
    )


def test_containerized_cli_exits_nonzero_without_constructing_engine(
    monkeypatch,
) -> None:
    constructed = False

    def forbidden(*_args, **_kwargs):
        nonlocal constructed
        constructed = True
        raise AssertionError("must not construct")

    monkeypatch.setattr(legacy_cli, "GameEngineContainerized", forbidden, raising=False)
    with pytest.raises(SystemExit) as caught:
        legacy_cli.main()
    assert caught.value.code == 2
    assert constructed is False


def test_production_cli_still_constructs_only_game_engine_async() -> None:
    source = inspect.getsource(cli)
    assert "GameEngineAsync(config)" in source
    assert "GameEngineContainerized" not in source
