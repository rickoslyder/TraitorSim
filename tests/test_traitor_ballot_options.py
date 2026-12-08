from types import SimpleNamespace

from traitorsim.agents.player_agent_sdk import PlayerAgentSDK, TRAITOR_BALLOT_OPTIONS


def _agent(role):
    a = PlayerAgentSDK.__new__(PlayerAgentSDK)
    a.player = SimpleNamespace(role=SimpleNamespace(value=role))
    return a


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("TRAITORSIM_TRAITOR_BALLOT_OPTIONS", raising=False)
    assert _agent("traitor")._traitor_ballot_options() == ""


def test_traitors_only_when_enabled(monkeypatch):
    monkeypatch.setenv("TRAITORSIM_TRAITOR_BALLOT_OPTIONS", "1")
    assert TRAITOR_BALLOT_OPTIONS in _agent("traitor")._traitor_ballot_options()
    assert _agent("faithful")._traitor_ballot_options() == ""
