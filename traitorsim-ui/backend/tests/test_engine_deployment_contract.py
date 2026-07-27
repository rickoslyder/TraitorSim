"""Deployment contract tests for the container-owned engine root."""

import importlib
from pathlib import Path

from app.routers import projection, runner

UI_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = UI_ROOT / "docker-compose.prod.yml"
DOCKERFILE_PATH = UI_ROOT / "backend" / "Dockerfile"


def test_production_compose_mounts_only_explicit_engine_subpaths() -> None:
    compose = COMPOSE_PATH.read_text()
    expected_read_only = {
        "../src:/app/engine/src:ro",
        "../WORLD_BIBLE.md:/app/engine/WORLD_BIBLE.md:ro",
        "../data/personas:/app/engine/data/personas:ro",
        "../data/training:/app/engine/data/training:ro",
    }
    expected_writable = {
        "../data/sessions:/app/engine/data/sessions",
        "../data/memories:/app/engine/data/memories",
        "../data/games:/app/engine/data/games",
        "../data/reports:/app/engine/data/reports",
        "../data/reports:/app/reports",
    }

    for mount in expected_read_only | expected_writable:
        assert mount in compose
    assert "/app/traitorsim" not in compose
    assert "../:/app/" not in compose
    assert "TRAITORSIM_ENGINE_ROOT=/app/engine" in compose
    assert "PYTHONPATH=/app/engine:/app" in compose
    assert "SESSIONS_DIR=/app/engine/data/sessions" in compose
    assert "TRAITORSIM_SESSIONS_DIR=/app/engine/data/sessions" in compose
    assert "REPORTS_DIR=/app/reports" in compose
    assert "TRAITORSIM_REPORTS_DIR=/app/reports" in compose


def test_backend_image_owns_traversable_engine_mount_targets() -> None:
    dockerfile = DOCKERFILE_PATH.read_text()
    required_targets = (
        "/app/engine/src",
        "/app/engine/data/personas",
        "/app/engine/data/training",
        "/app/engine/data/sessions",
        "/app/engine/data/memories",
        "/app/engine/data/games",
        "/app/engine/data/reports",
    )

    for target in required_targets:
        assert target in dockerfile
    assert "chown -R gamerunner:gamerunner /app/engine" in dockerfile
    assert "chmod" not in dockerfile
    assert "chmod" not in COMPOSE_PATH.read_text()
    assert "chown" not in COMPOSE_PATH.read_text()


def test_shared_discovery_selects_env_root_and_is_used_by_both_routers(
    tmp_path, monkeypatch
) -> None:
    engine_root = tmp_path / "engine"
    (engine_root / "src" / "traitorsim").mkdir(parents=True)
    monkeypatch.setenv("TRAITORSIM_ENGINE_ROOT", str(engine_root))
    engine_paths = importlib.import_module("app.engine_paths")

    assert engine_paths.discover_engine_root() == engine_root

    runner_source = Path(runner.__file__).read_text()
    projection_source = Path(projection.__file__).read_text()
    for source in (runner_source, projection_source):
        assert "from app.engine_paths import" in source
        assert "/app/traitorsim" not in source


def test_projection_candidates_and_data_dirs_follow_shared_configuration(
    tmp_path, monkeypatch
) -> None:
    engine_root = tmp_path / "engine"
    (engine_root / "src" / "traitorsim").mkdir(parents=True)
    reports = tmp_path / "api-reports"
    sessions = engine_root / "data" / "sessions"
    monkeypatch.setenv("TRAITORSIM_ENGINE_ROOT", str(engine_root))
    monkeypatch.setenv("REPORTS_DIR", str(reports))
    monkeypatch.setenv("TRAITORSIM_SESSIONS_DIR", str(sessions))
    engine_paths = importlib.import_module("app.engine_paths")

    assert engine_root in engine_paths.engine_root_candidates()
    assert projection._resolve_data_dirs() == (reports, sessions)
