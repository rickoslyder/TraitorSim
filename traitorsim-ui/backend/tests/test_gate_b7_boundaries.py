"""Gate B7 backend boundary tests."""

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers import arena, lobby, runner


@pytest.mark.parametrize("day", [0, -1, 21, True, 1.5, "10", None])
def test_runner_seer_day_validation_fails_closed(day) -> None:
    payload = {"seer_mission_day": day}
    with pytest.raises(ValidationError):
        runner.RunGameRequest(**payload)


def test_runner_default_and_metadata_match_discrete_argv() -> None:
    request = runner.RunGameRequest()
    assert request.seer_mission_day == 10
    spec = runner.build_process_spec(
        Path("/tmp/root with ;$(metacharacters)"),
        request,
        session_id="safe-session",
        parent_env={},
    )
    index = spec.argv.index("--seer-mission-day")
    assert spec.argv[index : index + 2] == ("--seer-mission-day", "10")
    assert len(spec.argv) == index + 2


def test_mutated_request_is_revalidated_before_process_spec() -> None:
    request = runner.RunGameRequest()
    request.seer_mission_day = "10"
    with pytest.raises((TypeError, ValueError), match="Seer mission day"):
        runner.build_process_spec(
            Path("/safe/root"), request, session_id="safe", parent_env={}
        )


@pytest.mark.asyncio
async def test_post_and_status_include_actual_seer_plan(monkeypatch) -> None:
    runner._current_run = None
    scheduled = []

    def capture(coroutine):
        scheduled.append(coroutine)
        coroutine.close()
        return object()

    monkeypatch.setattr(asyncio, "create_task", capture)
    response = await runner.start_game(runner.RunGameRequest(seer_mission_day=11))
    status = await runner.get_run_status()
    assert response["seer_mission_day"] == 11
    assert status.seer_mission_day == 11
    assert runner._current_run.seer_mission_day == 11
    assert len(scheduled) == 1
    runner._current_run = None


@pytest.mark.asyncio
async def test_post_detaches_execution_snapshot_from_mutated_request(
    monkeypatch,
) -> None:
    runner._current_run = None
    execution_requests = []

    async def pending() -> None:
        return None

    def capture_execution(request):
        execution_requests.append(request)
        return pending()

    def close_task(coroutine):
        coroutine.close()
        return object()

    monkeypatch.setattr(runner, "_run_game_async", capture_execution)
    monkeypatch.setattr(asyncio, "create_task", close_task)
    caller_request = runner.RunGameRequest(seer_mission_day=11)

    await runner.start_game(caller_request)
    caller_request.seer_mission_day = 12

    assert execution_requests[0] is not caller_request
    assert execution_requests[0].seer_mission_day == 11
    assert runner._current_run.seer_mission_day == 11
    runner._current_run = None


def test_unresolved_output_is_never_parsed_as_winner() -> None:
    runner._current_run = runner.GameRun(
        id="game-test", status="running", started_at="now"
    )
    runner._parse_log_line("WINNERS: UNRESOLVED TRAITOR timeout")
    assert runner._current_run.winner is None
    runner._parse_log_line("Game unresolved: max_days_without_valid_end")
    assert runner._current_run.winner is None
    runner._current_run = None


@pytest.mark.asyncio
async def test_lobby_start_fails_503_before_state_or_task_mutation(monkeypatch) -> None:
    game_id = "gate-b7-lobby"
    lobby._lobbies[game_id] = {"status": "waiting", "players": {}}
    before = deepcopy(lobby._lobbies)
    task_calls = []
    monkeypatch.setattr(asyncio, "create_task", lambda value: task_calls.append(value))

    with pytest.raises(HTTPException) as caught:
        await lobby.start_game(game_id, token="anything")

    assert caught.value.status_code == 503
    assert lobby._lobbies == before
    assert task_calls == []
    lobby._lobbies.clear()


@pytest.mark.asyncio
async def test_arena_launch_fails_503_before_state_or_task_mutation(
    monkeypatch,
) -> None:
    game_id = "gate-b7-arena"
    arena._arena_games[game_id] = {"status": "open"}
    arena._game_participants[game_id] = ["agent"]
    before_games = deepcopy(arena._arena_games)
    before_participants = deepcopy(arena._game_participants)
    task_calls = []
    monkeypatch.setattr(asyncio, "create_task", lambda value: task_calls.append(value))

    with pytest.raises(HTTPException) as caught:
        await arena.launch_arena_game(game_id)

    assert caught.value.status_code == 503
    assert arena._arena_games == before_games
    assert arena._game_participants == before_participants
    assert task_calls == []
    arena._arena_games.clear()
    arena._game_participants.clear()
