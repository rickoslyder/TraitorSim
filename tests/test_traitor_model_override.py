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
