"""Focused tests for authoritative ruleset-derived CLI configuration."""

import ast
import inspect

import pytest

from src.traitorsim import __main__ as cli
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.rulesets import RulesetError


def test_cli_defaults_build_authoritative_uk_s3_config() -> None:
    args = cli.parse_args([])

    assert args.ruleset == "uk_s3"
    assert args.players is None
    assert args.traitors is None

    config = cli.build_config(args, environ={})
    assert config.ruleset_id == "uk_s3"
    assert config.total_players == 22
    assert config.num_traitors == 3


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--ruleset", "unknown"], "unknown ruleset"),
        (["--players", "21"], "players"),
        (["--traitors", "2"], "traitors"),
    ],
)
def test_cli_rejects_unknown_or_mismatched_overrides_before_engine_construction(
    argv: list[str], message: str
) -> None:
    args = cli.parse_args(argv)
    constructed = False

    with pytest.raises(RulesetError, match=f"(?i){message}"):
        cli.build_config(args, environ={})
        constructed = True

    assert constructed is False


def test_game_config_ruleset_constructor_derives_roster_and_keeps_model_settings() -> (
    None
):
    config = GameConfig.from_ruleset(
        "uk_s3",
        agent_model_provider="zai",
        agent_model="sentinel-model",
        agent_fallback_enabled=True,
        personality_generation="archetype",
        persona_library_path="personas",
    )

    assert (config.total_players, config.num_traitors) == (22, 3)
    assert config.ruleset_id == "uk_s3"
    assert config.agent_model_provider == "zai"
    assert config.agent_model == "sentinel-model"
    assert config.agent_fallback_enabled is True
    assert config.persona_library_path == "personas"


@pytest.mark.parametrize(
    "overrides",
    [{"total_players": 21}, {"num_traitors": 2}],
)
def test_game_config_rejects_mislabeled_ruleset_overrides(overrides: dict) -> None:
    with pytest.raises(RulesetError):
        GameConfig.from_ruleset("uk_s3", **overrides)


def test_legacy_direct_game_config_construction_remains_available() -> None:
    config = GameConfig(total_players=5, num_traitors=1)
    assert config.total_players == 5
    assert config.num_traitors == 1
    assert config.ruleset_id is None


def test_main_engine_owner_is_game_engine_async_only() -> None:
    source = inspect.getsource(cli)
    tree = ast.parse(source)
    constructed_names = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }

    assert "GameEngineAsync" in constructed_names
    assert "GameEngineContainerized" not in source
