from types import SimpleNamespace as NS
from traitorsim.core.deliberation import public_record_summary


def test_track_record_leads_summary():
    players = [NS(id=i, name=n, alive=a) for i, n, a in
               [("p1", "Ann", True), ("p2", "Bob", False), ("p3", "Cara", True)]]
    gs = NS(day=3, players=players,
            public_day_record=[{"day": 2, "kind": "banishment", "player_id": "p2",
                                "player_name": "Bob", "revealed_role": "traitor"}],
            ballot_round_history=[{"day": 2, "round_type": "ordinary", "ballots": [
                {"voter_id": "p1", "target_id": "p2"}, {"voter_id": "p3", "target_id": "p1"}]}])
    text = public_record_summary(gs)
    assert text.startswith("Voting record vs revealed roles")
    assert "Day by day:" in text and text.index("Day by day:") < text.index("Day 2 Round Table")


def test_no_track_record_keeps_plain_log():
    gs = NS(day=2, players=[], ballot_round_history=[],
            public_day_record=[{"day": 2, "kind": "murder_revealed", "player_name": "Ann"}])
    assert public_record_summary(gs).startswith("Day 2 breakfast")
