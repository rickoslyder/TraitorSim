from types import SimpleNamespace

from traitorsim.agents.player_agent_sdk import PlayerAgentSDK


def _agent(role="traitor", mates=("p2",), transcript=()):
    a = PlayerAgentSDK.__new__(PlayerAgentSDK)
    a.player = SimpleNamespace(id="p1", role=SimpleNamespace(value=role))
    a.game_state = SimpleNamespace(private_knowledge_for=lambda pid: {
        "living_traitor_teammates": [{"id": m, "name": m.upper()} for m in mates]})
    a.tool_context = {"public_roundtable_transcript": list(transcript)}
    return a


def acc(spk, subj):
    return {"stage": "accusation", "speaker_id": spk, "subject_id": subj}


def test_nudge_when_room_lands_on_teammate(monkeypatch):
    monkeypatch.setenv("TRAITORSIM_TRAITOR_BALLOT_OPTIONS", "nudge")
    a = _agent(transcript=[acc("p3", "p2"), acc("p4", "p2"), acc("p5", "p6")])
    assert "fellow Traitor P2" in a._traitor_ballot_options()


def test_no_nudge_otherwise(monkeypatch):
    monkeypatch.setenv("TRAITORSIM_TRAITOR_BALLOT_OPTIONS", "nudge")
    # top target is a Faithful
    assert _agent(transcript=[acc("p3", "p6"), acc("p4", "p6"), acc("p5", "p2")])._traitor_ballot_options() == ""
    # tie at the top
    assert _agent(transcript=[acc("p3", "p2"), acc("p4", "p2"), acc("p5", "p6"), acc("p7", "p6")])._traitor_ballot_options() == ""
    # one accuser only; own accusations ignored
    assert _agent(transcript=[acc("p3", "p2"), acc("p1", "p2")])._traitor_ballot_options() == ""
    # Faithfuls never see it
    assert _agent(role="faithful", transcript=[acc("p3", "p2"), acc("p4", "p2")])._traitor_ballot_options() == ""


def test_off_and_legacy_modes(monkeypatch):
    monkeypatch.delenv("TRAITORSIM_TRAITOR_BALLOT_OPTIONS", raising=False)
    t = [acc("p3", "p2"), acc("p4", "p2")]
    assert _agent(transcript=t)._traitor_ballot_options() == ""
    monkeypatch.setenv("TRAITORSIM_TRAITOR_BALLOT_OPTIONS", "1")
    assert "Your options as a Traitor" in _agent(transcript=t)._traitor_ballot_options()
