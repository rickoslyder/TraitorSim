"""Game Master narration through the Antigravity CLI (``agy``).

``agy -p`` runs Gemini on the signed-in Google AI plan (AI Ultra) instead of
the metered Gemini API key. One ``agy`` conversation per game keeps narrative
continuity the way the Interactions API's ``previous_interaction_id`` does:
the first turn carries the system instruction and the host-view World Bible,
later turns continue the conversation by id.

The transport never raises: any failure returns ``""`` so the caller can fall
back to the API key, then to the built-in templates.

Environment:
    TRAITORSIM_GM_BACKEND   auto (default): agy if on PATH, else API key.
                            agy: agy first, API key fallback.
                            api: API key only (old behaviour).
    TRAITORSIM_GM_AGY_MODEL agy model id; default derived from the Gemini
                            model and TRAITORSIM_GEMINI_THINKING_LEVEL,
                            e.g. gemini-4-hydrogen-medium.
    TRAITORSIM_GM_AGY_BIN   path to the agy binary (default: found on PATH).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
from typing import Any, Callable, Dict, Optional

AGY_TIMEOUT_SECONDS = 180
# Consecutive failures after which agy is given up for the rest of the game.
AGY_MAX_CONSECUTIVE_FAILURES = 3

_THINKING_TO_EFFORT = {"minimal": "low", "low": "low", "medium": "medium", "high": "high"}


def agy_model_for(gemini_model: str, thinking_level: Optional[str]) -> str:
    override = os.getenv("TRAITORSIM_GM_AGY_MODEL")
    if override:
        return override
    base = (gemini_model or "gemini-4-hydrogen").strip()
    # agy no longer offers pre-4 Gemini ids (gemini-3.8-flash-* is rejected as
    # "not recognized"), so map those to the current Flash-class equivalent.
    if base.startswith(("gemini-3", "gemini-2")):
        base = "gemini-4-hydrogen"
    for suffix in ("-low", "-medium", "-high", "-xhigh"):
        if base.endswith(suffix):
            return base
    effort = _THINKING_TO_EFFORT.get((thinking_level or "medium").lower(), "medium")
    return f"{base}-{effort}"


def resolve_agy_binary() -> Optional[str]:
    backend = os.getenv("TRAITORSIM_GM_BACKEND", "auto").strip().lower()
    if backend == "api":
        return None
    explicit = os.getenv("TRAITORSIM_GM_AGY_BIN")
    if explicit:
        return explicit if os.access(explicit, os.X_OK) else None
    return shutil.which("agy")


Runner = Callable[[list, str, float], "asyncio.Future[tuple[int, bytes, bytes]]"]


async def _run_subprocess(argv: list, cwd: str, timeout: float) -> tuple[int, bytes, bytes]:
    env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, b"", b"timeout"
    return proc.returncode or 0, out, err


class AgyNarrator:
    """One agy conversation per game; ``send`` returns narration or ``""``."""

    def __init__(
        self,
        binary: str,
        model: str,
        system_instruction: Callable[[], str],
        world_bible_text: Optional[str] = None,
        runner: Optional[Callable[..., Any]] = None,
        usage_recorder: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.binary = binary
        self.model = model
        self._system_instruction = system_instruction
        self.world_bible_text = world_bible_text
        self._runner = runner or _run_subprocess
        self._usage_recorder = usage_recorder
        self.conversation_id: Optional[str] = None
        self.failures = 0
        # Empty workspace: narration needs no files, and the agent must not
        # see the repo.
        self._workdir = tempfile.mkdtemp(prefix="traitorsim-gm-agy-")

    @property
    def available(self) -> bool:
        return self.failures < AGY_MAX_CONSECUTIVE_FAILURES

    def _first_turn(self, prompt: str) -> str:
        parts = [
            self._system_instruction(),
            "Answer every message with the requested narration text only, "
            "plain prose, no tools, no files, no headings.",
        ]
        if self.world_bible_text:
            parts.append(
                "<world_bible>\n" + self.world_bible_text.strip() + "\n</world_bible>"
            )
        parts.append(prompt)
        return "\n\n".join(parts)

    async def send(self, prompt: str) -> str:
        if not self.available:
            return ""
        text = prompt if self.conversation_id else self._first_turn(prompt)
        argv = [
            self.binary,
            "-p",
            text,
            "--output-format",
            "json",
            "--model",
            self.model,
            "--disable-slash-commands",
            "--print-timeout",
            f"{AGY_TIMEOUT_SECONDS}s",
        ]
        if self.conversation_id:
            argv += ["--conversation", self.conversation_id]
        started = time.time()
        try:
            rc, out, _err = await self._runner(argv, self._workdir, AGY_TIMEOUT_SECONDS + 30)
            data = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
        except Exception:
            self.failures += 1
            return ""
        response = (data.get("response") or "").strip()
        if rc != 0 or data.get("status") != "SUCCESS" or not response:
            self.failures += 1
            return ""
        self.failures = 0
        self.conversation_id = data.get("conversation_id") or self.conversation_id
        if self._usage_recorder:
            usage = data.get("usage") or {}
            self._usage_recorder(
                {
                    "backend": "agy",
                    "model": self.model,
                    "input": usage.get("input_tokens"),
                    "cached": usage.get("cache_read_tokens"),
                    "output": usage.get("output_tokens"),
                    "thought": usage.get("thinking_tokens"),
                    "duration_ms": int((time.time() - started) * 1000),
                }
            )
        return response
