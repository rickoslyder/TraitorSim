from types import SimpleNamespace

from traitorsim.core.deliberation import breakfast_headline


def _state(day, record):
    return SimpleNamespace(
        day=day,
        players=[SimpleNamespace(id="p1", name="Ann", alive=True)],
        public_day_record=record,
        public_ballot_rounds=[],
    )


def test_headline_is_today_only():
    record = [
        {"day": 2, "kind": "murder_revealed", "player_id": "p1", "player_name": "Ann"},
        {"day": 3, "kind": "shield_blocked_murder", "player_id": None},
    ]
    text = breakfast_headline(_state(3, record))
    assert "nobody died" in text
    assert "murdered" not in text
    assert "Ann had been murdered" in breakfast_headline(_state(2, record))


def test_no_breakfast_today_is_empty():
    assert breakfast_headline(_state(1, [])) == ""
