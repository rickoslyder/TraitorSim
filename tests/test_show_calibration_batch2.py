"""Second show-calibration batch: speeches, exchanges, momentum, grudges."""

from src.traitorsim.core import deliberation as d


def _acc(sid, speaker, subject):
    return {"statement_id": sid, "stage": "accusation", "speaker_id": speaker,
            "speaker_name": speaker.upper(), "subject_id": subject,
            "subject_name": subject.upper(), "text": "x"}


def _def(sid, speaker):
    return {"statement_id": sid, "stage": "defence", "speaker_id": speaker,
            "speaker_name": speaker.upper(), "subject_id": speaker,
            "subject_name": speaker.upper(), "text": "y"}


def test_three_accusers_earn_a_full_speech():
    assert d.turn_length({"extraversion": 0.0}, "defence", 3, 1, 1, "p1") == "speech"
    assert d.turn_length({"extraversion": 0.0}, "defence", 2, 1, 1, "p1") == "long"
    assert d.TURN_BUDGETS["speech"] >= 150
    assert d.BALLOT_WORD_BUDGET <= 25


def test_speech_fits_the_public_text_cap():
    from src.traitorsim.events.replay import PUBLIC_STATEMENT_TEXT_MAX_LENGTH
    # A speech at its word budget (~6 chars per spoken word) fits comfortably.
    assert d.TURN_BUDGETS["speech"] * 6 <= PUBLIC_STATEMENT_TEXT_MAX_LENGTH


def test_accusation_tally_ranks_the_pile_on():
    t = [_acc("s1", "a", "b"), _acc("s2", "c", "b"), _acc("s3", "b", "a")]
    assert d.accusation_tally(t).startswith("B named by 2 (A, C)")
    assert d.accusation_tally([]) == "Nobody has been named yet."


def test_exchange_pairs_are_bounded_seeded_and_need_a_defence():
    t = [_acc("s1", "a", "b"), _acc("s2", "c", "b"), _acc("s3", "b", "a"),
         _acc("s4", "d", "e"), _acc("s5", "e", "f"), _acc("s6", "f", "g"),
         _def("s7", "b"), _def("s8", "a"), _def("s9", "e"), _def("s10", "f")]
    pairs = d.exchange_pairs(t, 7, 2)
    assert pairs == d.exchange_pairs(t, 7, 2)
    assert len(pairs) == d.MAX_EXCHANGES
    assert pairs[0][1] == "b" and pairs[0][0] in {"a", "c"}
    assert all(accused != "g" for _, accused, _ in pairs)  # g never defended


def test_quiet_players_from_history():
    history = [{"speaker_id": "a", "text": "one two three four"},
               {"speaker_id": "b", "text": "one"}]
    alive = {"a": "A", "b": "B", "c": "C"}
    assert d.quiet_players(history, alive) == ["C", "B"]
    assert d.quiet_players([], alive) == []


def test_mission_grudge_is_public_and_role_free():
    class S:
        day = 2
        public_day_record = [{"day": 1, "kind": "mission", "player_id": "p1",
                              "player_name": "Name1", "succeeded": False, "earnings": 2000.0}]
        ballot_round_history = []
        players = []
    text = d.public_record_summary(S())
    assert "Day 1 mission: failed, $2,000 added to the pot. Name1 struggled most." in text
    assert "traitor" not in text.lower()
