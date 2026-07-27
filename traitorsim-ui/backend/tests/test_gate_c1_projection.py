"""Gate C1 HTTP auth, replay cursor, and v2 projection boundaries."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from traitorsim.core.enums import GamePhase, Role
from traitorsim.core.game_state import GameState, Player
from traitorsim.events import EventBus, EventType
from traitorsim.events.replay import capture_knowledge_snapshot

REPO = Path(__file__).resolve().parents[3]
SESSION = "game_api_c1"
TOKEN = "throwaway-c1-sentinel"


def load_router():
    path = REPO / "traitorsim-ui/backend/app/routers/projection.py"
    spec = importlib.util.spec_from_file_location("projection_c1_router", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def client(tmp_path, monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    sessions = tmp_path / "sessions"
    state = GameState(day=2, phase=GamePhase.SOCIAL)
    state.players = [
        Player("p1", "Alice", Role.TRAITOR),
        Player("p2", "Bob", Role.FAITHFUL),
    ]
    bus = EventBus(SESSION, sessions)
    bus.emit(
        EventType.SESSION_STARTED,
        2,
        "social",
        {
            "players": [{"id": p.id, "name": p.name} for p in state.players],
            "total_players": 2,
            "num_traitors": 1,
            "rule_set": "uk_s3",
        },
        knowledge=capture_knowledge_snapshot(state),
        overlays={"audience": {"cut": "private"}},
    )
    bus.emit(
        EventType.DAY_STARTED,
        2,
        "social",
        {"day": 2},
        knowledge=capture_knowledge_snapshot(state),
    )
    bus.write_host_snapshot(state)
    bus.write_snapshot_v1_public(state)

    auth = tmp_path / "projection-auth.json"
    auth.write_text(
        json.dumps(
            {
                "schema_version": "v1",
                "credentials": [
                    {
                        "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
                        "session_id": SESSION,
                        "viewer_id": "p1",
                        "modes": ["contestant", "traitor_team"],
                    },
                    {
                        "token_sha256": hashlib.sha256(
                            (TOKEN + "-aud").encode()
                        ).hexdigest(),
                        "session_id": SESSION,
                        "viewer_id": "p1",
                        "modes": ["audience"],
                    },
                ],
            }
        )
    )
    auth.chmod(0o600)
    monkeypatch.setenv("TRAITORSIM_SESSIONS_DIR", str(sessions))
    monkeypatch.setenv("TRAITORSIM_PROJECTION_AUTH_FILE", str(auth))
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    app = fastapi.FastAPI()
    app.include_router(load_router().router, prefix="/api/sessions")
    yield TestClient(app), auth


def test_public_replay_cursor_limit_and_hard_cap(client):
    api, _ = client
    response = api.get(f"/api/sessions/{SESSION}/projection/replay?cursor=0&limit=1")
    assert response.status_code == 200
    body = response.json()
    assert [event["sequence"] for event in body["events"]] == [1]
    assert body["next_cursor"] == 1
    response = api.get(
        f"/api/sessions/{SESSION}/projection/replay?cursor=1&limit=100000"
    )
    assert response.status_code == 422
    assert api.get("/api/sessions/a..b/projection/replay").status_code == 404
    assert (
        api.get(f"/api/sessions/{SESSION}/projection/replay?cursor=-1").status_code
        == 422
    )


def test_private_replay_requires_bearer_and_scope(client):
    api, _ = client
    url = f"/api/sessions/{SESSION}/projection/replay?mode=traitor_team&viewer_id=p1"
    assert api.get(url).status_code == 401
    assert api.get(url + f"&token={TOKEN}").status_code in {401, 422}
    assert api.get(url, headers={"Authorization": "Bearer wrong"}).status_code == 403
    ok = api.get(url, headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200
    assert ok.json()["events"][0]["knowledge"]["living_traitor_team"] == ["p1"]
    audience = api.get(
        f"/api/sessions/{SESSION}/projection/replay?mode=audience&viewer_id=p1",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert audience.status_code == 403


def test_v2_world_and_v1_compatibility(client):
    api, _ = client
    v1 = api.get(f"/api/sessions/{SESSION}/projection/world")
    assert v1.status_code == 200 and v1.json()["schema_version"] == "v1"
    public = api.get(f"/api/sessions/{SESSION}/projection/world/v2")
    assert public.status_code == 200 and public.json()["schema_version"] == "v2"
    private = api.get(
        f"/api/sessions/{SESSION}/projection/world/v2?mode=contestant&viewer_id=p1",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert private.status_code == 200
    assert private.json()["players"][0]["role_visible"] == "traitor"


def test_insecure_or_missing_auth_file_is_503(client):
    api, auth = client
    url = f"/api/sessions/{SESSION}/projection/world/v2?mode=contestant&viewer_id=p1"
    auth.chmod(0o644)
    response = api.get(url, headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 503
    assert TOKEN not in response.text
    auth.unlink()
    assert api.get(url, headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 503


def test_unknown_mode_viewer_and_bad_limit_fail_closed(client):
    api, _ = client
    assert (
        api.get(f"/api/sessions/{SESSION}/projection/replay?mode=admin").status_code
        == 422
    )
    assert api.get(
        f"/api/sessions/{SESSION}/projection/world/v2?mode=contestant"
    ).status_code in {401, 422}
    assert (
        api.get(f"/api/sessions/{SESSION}/projection/replay?limit=0").status_code == 422
    )
