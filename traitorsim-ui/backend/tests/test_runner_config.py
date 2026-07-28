"""Adversarial tests for the production runner configuration boundary."""

import asyncio
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.routers import runner
from src.traitorsim.core.rulesets import load_ruleset


def _request(**overrides) -> runner.RunGameRequest:
    values = {"ruleset_id": "uk_s3", "num_players": 22, "num_traitors": 3}
    values.update(overrides)
    return runner.RunGameRequest(**values)


def test_canonical_ruleset_request_and_canonical_output() -> None:
    request = _request()
    assert request.ruleset_id == "uk_s3"
    assert request.model_dump() == {
        "ruleset_id": "uk_s3",
        "num_players": 22,
        "num_traitors": 3,
        "seer_mission_day": 10,
    }


def test_api_defaults_match_authoritative_ruleset_roster() -> None:
    request = runner.RunGameRequest()
    roster = load_ruleset("uk_s3")["roster"]

    assert request.ruleset_id == "uk_s3"
    assert request.num_players == roster["active_contestants"]
    assert request.num_traitors == roster["initial_traitors"]


def test_legacy_rule_variant_alias_is_accepted_but_output_is_canonical() -> None:
    request = runner.RunGameRequest(rule_variant="uk_s3")
    assert request.ruleset_id == "uk_s3"
    assert "rule_variant" not in request.model_dump()
    assert request.model_dump()["ruleset_id"] == "uk_s3"


@pytest.mark.parametrize(
    "payload",
    [
        {"ruleset_id": "uk_s3", "unexpected": "value"},
        {"ruleset_id": "unknown"},
        {"ruleset_id": "uk_s3", "num_players": 21},
        {"ruleset_id": "uk_s3", "num_traitors": 2},
    ],
)
def test_invalid_or_mismatched_request_configuration_is_rejected(payload: dict) -> None:
    with pytest.raises(ValidationError):
        runner.RunGameRequest(**payload)


def test_process_spec_has_discrete_authoritative_argv_and_safe_paths() -> None:
    root = Path("/tmp/project root; $(touch never) && nope")
    spec = runner.build_process_spec(
        root,
        _request(),
        session_id="game_safe",
        parent_env={},
    )

    assert spec.argv == (
        "/usr/sbin/runuser",
        "--user",
        "gamerunner",
        "--preserve-environment",
        "--",
        "/opt/venv/bin/python3",
        "-m",
        "traitorsim",
        "--ruleset",
        "uk_s3",
        "--players",
        "22",
        "--traitors",
        "3",
        "--seer-mission-day",
        "10",
    )
    assert spec.cwd == str(root)
    assert spec.env["PYTHONPATH"] == str(root / "src")
    assert str(root) not in spec.argv

    forbidden = {"-c", "export", "&&", "python3", "sh", "bash", "/bin/sh"}
    assert forbidden.isdisjoint(spec.argv)


def test_process_spec_uses_immutable_venv_python_not_path_lookup() -> None:
    """Production image installs engine deps in /opt/venv; bare python3 is wrong."""
    spec = runner.build_process_spec(
        Path("/safe/root"),
        _request(),
        session_id="game_safe",
        parent_env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
    )

    assert "/opt/venv/bin/python3" in spec.argv
    interpreter = spec.argv[spec.argv.index("--") + 1]
    assert interpreter == "/opt/venv/bin/python3"
    assert Path(interpreter).is_absolute()
    assert "python3" not in spec.argv
    assert spec.env["PATH"] == "/usr/local/bin:/usr/bin:/bin"
    assert "/opt/venv/bin" not in spec.env["PATH"]


def test_process_spec_derives_engine_and_data_paths_without_argv_credentials() -> None:
    root = Path("/app/engine")
    parent_env = {
        "TRAITORSIM_ENGINE_ROOT": str(root),
        "TRAITORSIM_SESSIONS_DIR": "/app/engine/data/sessions",
        "TRAITORSIM_REPORTS_DIR": "/app/reports",
        "REPORTS_DIR": "/app/reports",
        "GEMINI_API_KEY": "credential-sentinel",
    }

    spec = runner.build_process_spec(
        root,
        _request(),
        session_id="game_safe",
        parent_env=parent_env,
    )

    assert spec.cwd == str(root)
    assert spec.env["PYTHONPATH"] == str(root / "src")
    assert spec.env["TRAITORSIM_ENGINE_ROOT"] == str(root)
    assert spec.env["TRAITORSIM_SESSIONS_DIR"] == str(root / "data" / "sessions")
    assert spec.env["TRAITORSIM_REPORTS_DIR"] == "/app/reports"
    assert spec.env["REPORTS_DIR"] == "/app/reports"
    assert all("credential-sentinel" not in argument for argument in spec.argv)


def test_process_spec_uses_explicit_debian_runuser_path() -> None:
    spec = runner.build_process_spec(
        Path("/safe/root"),
        _request(),
        session_id="game_safe",
        parent_env={},
    )

    assert spec.argv[0] == "/usr/sbin/runuser"
    assert Path(spec.argv[0]).is_absolute()


def test_child_environment_is_allowlisted_and_credentials_never_enter_argv() -> None:
    allowed = {
        "GEMINI_API_KEY": "gemini-secret-sentinel",
        "CLAUDE_CODE_OAUTH_TOKEN": "oauth-secret-sentinel",
        "ANTHROPIC_API_KEY": "anthropic-secret-sentinel",
        "ZAI_API_KEY": "zai-secret-sentinel",
    }
    parent_env = {
        **allowed,
        "AWS_SECRET_ACCESS_KEY": "unrelated-secret",
        "DATABASE_URL": "another-secret",
        "PATH": "/attacker/path",
    }
    spec = runner.build_process_spec(
        Path("/safe/root"),
        _request(),
        session_id="game_safe",
        parent_env=parent_env,
    )

    for key, sentinel in allowed.items():
        assert spec.env[key] == sentinel
        assert all(sentinel not in argument for argument in spec.argv)
    assert "AWS_SECRET_ACCESS_KEY" not in spec.env
    assert "DATABASE_URL" not in spec.env
    assert spec.env["PATH"] != parent_env["PATH"]


def test_process_spec_revalidates_request_configuration() -> None:
    request = _request()
    request.num_players = 21

    with pytest.raises(ValueError, match="players"):
        runner.build_process_spec(
            Path("/safe/root"), request, session_id="game_safe", parent_env={}
        )


@pytest.mark.asyncio
async def test_start_and_status_metadata_match_execution(monkeypatch) -> None:
    runner._current_run = None
    scheduled = []

    def capture_task(coroutine):
        scheduled.append(coroutine)
        coroutine.close()
        return object()

    monkeypatch.setattr(asyncio, "create_task", capture_task)
    response = await runner.start_game(_request())
    status = await runner.get_run_status()

    expected = {
        "ruleset_id": "uk_s3",
        "num_players": 22,
        "num_traitors": 3,
        "seer_mission_day": 10,
    }
    assert {key: response[key] for key in expected} == expected
    assert {key: getattr(status, key) for key in expected} == expected
    assert runner._current_run is not None
    assert runner._current_run.ruleset_id == "uk_s3"
    assert runner._current_run.num_players == 22
    assert runner._current_run.num_traitors == 3
    assert len(scheduled) == 1

    runner._current_run = None
