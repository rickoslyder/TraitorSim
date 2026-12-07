from types import SimpleNamespace

from traitorsim.agents.player_agent_sdk import PlayerAgentSDK


def _agent(role: str):
    agent = PlayerAgentSDK.__new__(PlayerAgentSDK)
    agent.player = SimpleNamespace(role=SimpleNamespace(value=role))
    return agent


def test_traitor_gets_neutral_private_check() -> None:
    text = PlayerAgentSDK._traitor_ballot_check(_agent("traitor"))
    assert "never say this aloud" in text
    for option in ("defending them", "voting elsewhere", "joining the vote against them"):
        assert option in text


def test_faithful_gets_nothing() -> None:
    assert PlayerAgentSDK._traitor_ballot_check(_agent("faithful")) == ""
