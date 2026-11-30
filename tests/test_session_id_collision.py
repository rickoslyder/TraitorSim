"""Auto-generated session ids never share a directory."""

from src.traitorsim.events import bus


def test_same_second_sessions_get_distinct_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(bus, "generate_session_id", lambda: "game_20261130_221833")
    first = bus.EventBus(base_dir=tmp_path)
    second = bus.EventBus(base_dir=tmp_path)
    assert first.session_id == "game_20261130_221833"
    assert second.session_id == "game_20261130_221833_1"
    assert first.session_dir != second.session_dir and second.session_dir.is_dir()


def test_explicit_session_id_is_reused(tmp_path):
    a = bus.EventBus(session_id="game_x", base_dir=tmp_path)
    b = bus.EventBus(session_id="game_x", base_dir=tmp_path)
    assert a.session_dir == b.session_dir
