"""Focused RED/GREEN tests for GameMaster World Bible upload retry policy."""

from __future__ import annotations

import errno
import ssl
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.traitorsim.agents import game_master_interactions as gmi
from src.traitorsim.agents.game_master_interactions import GameMasterInteractions
from src.traitorsim.core.game_state import GameState


class AuthConfigError(Exception):
    """Stand-in for non-retryable provider/auth/config failure."""


def _install_client(monkeypatch, upload_side_effect):
    client = MagicMock()
    client.files.upload.side_effect = upload_side_effect
    fake_genai = SimpleNamespace(Client=MagicMock(return_value=client))
    monkeypatch.setattr(gmi, "genai", fake_genai)
    return client


def _make_gm(tmp_path, monkeypatch, *, upload_side_effect, sleep_calls=None, **kwargs):
    bible = tmp_path / "WORLD_BIBLE.md"
    bible.write_text("# bible\n", encoding="utf-8")
    client = _install_client(monkeypatch, upload_side_effect)
    sleeps = sleep_calls if sleep_calls is not None else []

    def sleep_fn(seconds):
        sleeps.append(seconds)

    gm = GameMasterInteractions(
        GameState(),
        api_key="test-key-must-not-appear-in-logs",
        world_bible_path=str(bible),
        sleep_fn=sleep_fn,
        **kwargs,
    )
    return gm, client, sleeps


def test_world_bible_upload_retries_transient_tls_eof_then_succeeds(tmp_path, monkeypatch):
    uploaded = SimpleNamespace(name="files/bible-1", uri="files/bible-1")
    side_effect = [
        ssl.SSLError("UNEXPECTED_EOF_WHILE_READING"),
        ssl.SSLError("UNEXPECTED_EOF_WHILE_READING"),
        uploaded,
    ]
    gm, client, sleeps = _make_gm(tmp_path, monkeypatch, upload_side_effect=side_effect)

    assert gm.world_bible_file is uploaded
    assert client.files.upload.call_count == 3
    assert sleeps == list(gmi.WORLD_BIBLE_UPLOAD_BACKOFF_SECONDS[:2])


def test_world_bible_upload_retries_connection_reset_and_timeout(tmp_path, monkeypatch):
    uploaded = SimpleNamespace(name="files/bible-2", uri="files/bible-2")
    side_effect = [
        ConnectionResetError(errno.ECONNRESET, "Connection reset by peer"),
        TimeoutError("read timed out"),
        uploaded,
    ]
    gm, client, sleeps = _make_gm(tmp_path, monkeypatch, upload_side_effect=side_effect)

    assert gm.world_bible_file is uploaded
    assert client.files.upload.call_count == 3
    assert sleeps == list(gmi.WORLD_BIBLE_UPLOAD_BACKOFF_SECONDS[:2])


def test_world_bible_upload_gives_up_after_three_transient_failures(
    tmp_path, monkeypatch, capsys
):
    side_effect = OSError(errno.ECONNRESET, "Connection reset by peer")
    gm, client, sleeps = _make_gm(
        tmp_path, monkeypatch, upload_side_effect=side_effect
    )

    assert gm.world_bible_file is None
    assert client.files.upload.call_count == 3
    assert len(sleeps) == 2
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert "World Bible" in out
    assert "test-key-must-not-appear-in-logs" not in out
    assert "degraded" in out.lower() or "failed" in out.lower()


def test_world_bible_upload_fails_fast_on_auth_config_errors(tmp_path, monkeypatch):
    gm, client, sleeps = _make_gm(
        tmp_path,
        monkeypatch,
        upload_side_effect=AuthConfigError("invalid api key"),
    )

    assert gm.world_bible_file is None
    assert client.files.upload.call_count == 1
    assert sleeps == []


def test_is_transient_classifier_accepts_only_transport_failures():
    assert gmi.is_transient_world_bible_upload_error(
        ssl.SSLError("UNEXPECTED_EOF_WHILE_READING")
    )
    assert gmi.is_transient_world_bible_upload_error(
        OSError(errno.ECONNRESET, "Connection reset by peer")
    )
    assert gmi.is_transient_world_bible_upload_error(TimeoutError("timeout"))
    assert gmi.is_transient_world_bible_upload_error(
        ConnectionError("connection aborted")
    )
    assert not gmi.is_transient_world_bible_upload_error(
        AuthConfigError("permission denied")
    )
    assert not gmi.is_transient_world_bible_upload_error(ValueError("bad mime"))
    assert not gmi.is_transient_world_bible_upload_error(FileNotFoundError("missing"))
    assert not gmi.is_transient_world_bible_upload_error(
        ssl.SSLCertVerificationError("certificate verify failed")
    )
    assert not gmi.is_transient_world_bible_upload_error(
        ssl.SSLError("unsupported protocol")
    )
