from types import SimpleNamespace

from traitorsim.agents.player_agent_sdk import PlayerAgentSDK


def _agent(role):
    a = PlayerAgentSDK.__new__(PlayerAgentSDK)
    a.player = SimpleNamespace(role=SimpleNamespace(value=role))
    a.config = SimpleNamespace(agent_model="claude-haiku-5-5")
    return a


def test_override_applies_to_traitors_only(monkeypatch):
    monkeypatch.setenv("TRAITORSIM_TRAITOR_MODEL", "claude-sonnet-5-5")
    assert _agent("traitor")._role_model() == "claude-sonnet-5-5"
    assert _agent("faithful")._role_model() == "claude-haiku-5-5"


def test_no_override_by_default(monkeypatch):
    monkeypatch.delenv("TRAITORSIM_TRAITOR_MODEL", raising=False)
    assert _agent("traitor")._role_model() == "claude-haiku-5-5"


def test_players_run_outside_the_repo():
    import os
    from traitorsim.agents.player_agent_sdk import lean_player_harness_options
    cwd = lean_player_harness_options()["cwd"]
    assert os.path.isdir(cwd) and not os.path.exists(os.path.join(cwd, ".git"))


def test_agy_maps_retired_gemini_ids(monkeypatch):
    from traitorsim.agents.gm_agy_transport import agy_model_for
    monkeypatch.delenv("TRAITORSIM_GM_AGY_MODEL", raising=False)
    assert agy_model_for("gemini-3.8-flash", "medium") == "gemini-4-hydrogen-medium"
    assert agy_model_for("gemini-4-neon", "high") == "gemini-4-neon-high"
