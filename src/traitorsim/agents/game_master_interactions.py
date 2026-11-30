"""Gemini Game Master using Interactions API for TraitorSim.

This module implements the Game Master using Google's Interactions API with
server-side state management (previous_interaction_id) for 55-day conversation persistence.

Voice Integration:
    The Game Master can optionally emit voice events for narrator announcements.
    Pass a VoiceEmitter to enable voice synthesis for dramatic narration.

    Example:
        from traitorsim.voice import create_voice_emitter, VoiceMode

        voice_emitter = create_voice_emitter(mode=VoiceMode.EPISODE)
        gm = GameMasterInteractions(game_state, voice_emitter=voice_emitter)
"""

import errno
import os
import ssl
import tempfile
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, TYPE_CHECKING

from google import genai

from ..core.config import CHARITY_FINALE_INSTRUCTION, DEFAULT_GEMINI_MODEL
from ..core.game_state import GameState
from ..world.brand_leaks import check_text
from .gm_agy_transport import AgyNarrator, agy_model_for, resolve_agy_binary

# Type checking import to avoid circular dependency
if TYPE_CHECKING:
    from ..voice.voice_emitter import VoiceEmitter

# Bounded, deterministic World Bible upload retry policy (tests inject sleep_fn).
WORLD_BIBLE_UPLOAD_MAX_ATTEMPTS = 3
WORLD_BIBLE_UPLOAD_BACKOFF_SECONDS: Sequence[float] = (0.5, 1.5)

_RETRYABLE_ERRNOS = frozenset(
    {
        errno.ECONNRESET,
        errno.ECONNABORTED,
        errno.EPIPE,
        errno.ETIMEDOUT,
        errno.ECONNREFUSED,
        errno.ENETUNREACH,
        errno.EHOSTUNREACH,
        getattr(errno, "EAGAIN", -1),
        getattr(errno, "EWOULDBLOCK", -1),
    }
)
_RETRYABLE_MESSAGE_MARKERS = (
    "unexpected_eof",
    "connection reset",
    "connection aborted",
    "broken pipe",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "connection refused",
    "network is unreachable",
)


def is_transient_world_bible_upload_error(exc: BaseException) -> bool:
    """True only for retryable transport/TLS failures during file upload."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    if isinstance(exc, (ssl.SSLEOFError, ssl.SSLWantReadError, ssl.SSLWantWriteError)):
        return True
    if isinstance(exc, ssl.SSLError):
        message = str(exc).casefold()
        return any(
            marker in message
            for marker in (
                "unexpected_eof",
                "eof occurred in violation of protocol",
                "connection reset",
                "connection aborted",
                "timed out",
            )
        )
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, ConnectionError):
        return True
    # Non-transport OSError subclasses must fail closed / fail fast.
    if isinstance(
        exc,
        (
            FileNotFoundError,
            PermissionError,
            IsADirectoryError,
            NotADirectoryError,
            InterruptedError,
        ),
    ):
        return False
    if isinstance(exc, OSError):
        err_no = getattr(exc, "errno", None)
        if err_no in _RETRYABLE_ERRNOS:
            return True
        message = str(exc).casefold()
        return any(marker in message for marker in _RETRYABLE_MESSAGE_MARKERS)
    return False


def _safe_error_text(exc: BaseException) -> str:
    """Render an exception for logs without echoing secrets/credentials."""
    name = type(exc).__name__
    message = " ".join(str(exc).split())
    lowered = message.casefold()
    for marker in (
        "api_key",
        "apikey",
        "authorization",
        "bearer ",
        "credential",
        "password",
        "secret",
        "token",
    ):
        if marker in lowered:
            return name
    if len(message) > 240:
        message = message[:240] + "..."
    return f"{name}: {message}" if message else name


def _record_gm_usage(model: str, usage: Any) -> None:
    """Append token usage to TRAITORSIM_GM_USAGE_LOG (JSONL) when set; never raises."""
    path = os.getenv("TRAITORSIM_GM_USAGE_LOG")
    if not path or usage is None:
        return
    try:
        import json

        row = {
            "ts": time.time(),
            "model": model,
            "input": getattr(usage, "total_input_tokens", None),
            "cached": getattr(usage, "total_cached_tokens", None),
            "output": getattr(usage, "total_output_tokens", None),
            "thought": getattr(usage, "total_thought_tokens", None),
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except Exception:
        pass


def _record_gm_usage_row(row: Dict[str, Any]) -> None:
    """Append one pre-built usage row to TRAITORSIM_GM_USAGE_LOG; never raises."""
    path = os.getenv("TRAITORSIM_GM_USAGE_LOG")
    if not path:
        return
    try:
        import json

        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time(), **row}) + "\n")
    except Exception:
        pass


class GameMasterInteractions:
    """Gemini Game Master with Interactions API for server-side state.

    Uses Google's Interactions API to maintain full game transcript on the server
    for 55 days (paid tier), enabling narrative continuity without manual history management.
    """

    def __init__(
        self,
        game_state: GameState,
        api_key: Optional[str] = None,
        model_name: str = DEFAULT_GEMINI_MODEL,
        world_bible_path: str = "WORLD_BIBLE.md",
        voice_emitter: Optional["VoiceEmitter"] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        world_bible_text: Optional[str] = None,
        world_overlay: Optional[Mapping[str, Any]] = None,
    ):
        """Initialize Game Master with Interactions API.

        Args:
            game_state: Current game state (shared reference)
            api_key: Gemini API key (or from GEMINI_API_KEY env var)
            model_name: Gemini model to use
            world_bible_path: Path to World Bible file for lore grounding
                (ignored when ``world_bible_text`` is given)
            voice_emitter: Optional VoiceEmitter for narrator voice synthesis
            sleep_fn: Optional sleep callable for upload backoff (tests inject)
            world_bible_text: Per-game composed World Bible (host view); see
                ``traitorsim.world.bible.compose_gm_bible``
            world_overlay: Season presentation overlay for the system
                instruction (location, brand examples)
        """
        self.game_state = game_state
        self.model_name = model_name
        self.voice_emitter = voice_emitter
        self._sleep_fn = sleep_fn or time.sleep
        self.world_bible_text = world_bible_text
        self.world_overlay = world_overlay

        # Configure Gemini client
        api_key = api_key or os.getenv("GEMINI_API_KEY")
        if api_key:
            self.client = genai.Client(api_key=api_key)
            # Track interaction ID for server-side state
            self.current_interaction_id: Optional[str] = None
            if world_bible_text is not None:
                self.world_bible_file = self._upload_world_bible_text(world_bible_text)
            else:
                self.world_bible_file = self._upload_world_bible(world_bible_path)
        else:
            print("Warning: No GEMINI_API_KEY found. GM narratives will be basic.")
            self.client = None
            self.current_interaction_id = None
            self.world_bible_file = None

        # Preferred narration path: the Antigravity CLI on the signed-in
        # Google AI plan. The API key above is the fallback, the built-in
        # templates the last resort.
        self.agy: Optional[AgyNarrator] = None
        agy_binary = resolve_agy_binary()
        if agy_binary:
            self.agy = AgyNarrator(
                agy_binary,
                agy_model_for(model_name, os.getenv("TRAITORSIM_GEMINI_THINKING_LEVEL")),
                self._get_system_instruction,
                world_bible_text=self._bible_text_for_agy(world_bible_text, world_bible_path),
                usage_recorder=_record_gm_usage_row,
            )
            print(f"GM narration: agy ({self.agy.model}), API key fallback: {bool(self.client)}")

    @staticmethod
    def _bible_text_for_agy(text: Optional[str], path: str) -> Optional[str]:
        if text is not None:
            return text
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return None

    @property
    def has_llm(self) -> bool:
        """True when some model can narrate (agy or API key)."""
        return bool(self.client) or bool(self.agy and self.agy.available)

    def _upload_world_bible_text(self, text: str) -> Any:
        """Upload a composed per-game World Bible through the same retry path."""
        handle = tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix="-world-bible.md", delete=False
        )
        try:
            with handle:
                handle.write(text)
            return self._upload_world_bible(handle.name)
        finally:
            try:
                os.unlink(handle.name)
            except OSError:
                pass

    def _upload_world_bible(self, world_bible_path: str) -> Any:
        """Upload World Bible with bounded retries on transient transport failures."""
        if not os.path.exists(world_bible_path):
            print(f"Warning: World Bible not found at {world_bible_path}")
            return None

        mime_type = (
            "text/markdown" if world_bible_path.endswith(".md") else "text/plain"
        )
        last_error: Optional[BaseException] = None
        attempts = WORLD_BIBLE_UPLOAD_MAX_ATTEMPTS
        for attempt in range(1, attempts + 1):
            try:
                uploaded = self.client.files.upload(
                    file=world_bible_path,
                    config={"mime_type": mime_type},
                )
                print(
                    "✓ World Bible uploaded for lore grounding: "
                    f"{getattr(uploaded, 'name', 'ok')}"
                )
                return uploaded
            except Exception as exc:
                last_error = exc
                if not is_transient_world_bible_upload_error(exc):
                    print(
                        "Warning: World Bible upload failed with non-retryable error "
                        f"({_safe_error_text(exc)}); continuing degraded without lore file."
                    )
                    return None
                if attempt >= attempts:
                    break
                delay = WORLD_BIBLE_UPLOAD_BACKOFF_SECONDS[
                    min(attempt - 1, len(WORLD_BIBLE_UPLOAD_BACKOFF_SECONDS) - 1)
                ]
                print(
                    "Warning: transient World Bible upload failure "
                    f"(attempt {attempt}/{attempts}, {_safe_error_text(exc)}); "
                    f"retrying in {delay}s"
                )
                self._sleep_fn(delay)

        print(
            "Warning: World Bible upload failed after "
            f"{attempts} attempts "
            f"({_safe_error_text(last_error) if last_error else 'unknown error'}); "
            "continuing degraded without lore file."
        )
        return None

    def _get_system_instruction(self) -> str:
        """Generate system instruction for Game Master role.

        Returns:
            System instruction string
        """
        world_bible_note = ""
        if self.world_bible_file:
            overlay = self.world_overlay or {}
            location = overlay.get("location") or {}
            brands = overlay.get("gm_brand_examples")
            if brands is None:
                brands = ["Highland Spring Co.", "Cairngorm Coffee", "ScotNet"]
            place = (
                f"{location['name']} {location.get('in_phrase') or ''}".strip()
                if location.get("name")
                else "Ardross Castle in the Scottish Highlands"
            )
            brand_line = (
                f"- Reference in-universe brands ({', '.join(brands)}, etc.)\n"
                if brands
                else "- Use the World Bible's in-universe setting details\n"
            )
            world_bible_note = (
                "\n**World Bible Grounding**:\n"
                "- Use the World Bible document to ensure lore consistency\n"
                f"{brand_line}"
                "- Avoid real-world brands (Starbucks, Facebook, etc.)\n"
                f"- Reference {place} as the filming location\n"
                "- Maintain consistency with the show's fictional history and cultural context\n"
                "- Its mechanics section is generated from the active ruleset and is "
                "authoritative; never reveal host-only lines or hidden roles to contestants\n"
            )

        return f"""You are the **Game Master** for "The Traitors", narrating a dramatic reality TV show.

**Your Role**:
- Generate dramatic, TV-style announcements for each game phase
- Build tension and suspense in your narration
- Reference past events to create narrative continuity
- Use evocative language that captures the show's atmosphere
- Keep announcements concise (2-4 sentences) but impactful
{world_bible_note}
**Tone**: Mysterious, dramatic, suspenseful - like a reality TV host creating maximum drama.

**Style Examples**:
- Breakfast: "As dawn breaks over the castle, a chilling discovery awaits. Last night, the Traitors struck again..."
- Round Table: "The tension is palpable as the contestants gather. Tonight, one player's fate will be sealed..."
- Turret: "Under cover of darkness, the Traitors convene to select their next victim..."

Generate only the narration requested. Do not add meta-commentary or explanations."""

    async def _emit_narrator_voice(
        self,
        text: str,
        event_type: str = "narrator",
        phase: str = "unknown",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Emit a narrator voice event if voice emitter is configured.

        Args:
            text: Narration text to synthesize
            event_type: Type of narrator event (narrator, narrator_dramatic, narrator_whisper)
            phase: Current game phase for context
            metadata: Additional event metadata
        """
        if not self.voice_emitter or not text:
            return

        try:
            # Import here to avoid circular dependency at module level
            from ..voice.voice_emitter import VoiceEvent, VoiceEventType, EmotionHint

            # Map event type string to enum
            type_map = {
                "narrator": VoiceEventType.NARRATOR,
                "narrator_dramatic": VoiceEventType.NARRATOR_DRAMATIC,
                "narrator_whisper": VoiceEventType.NARRATOR_WHISPER,
            }
            voice_event_type = type_map.get(event_type, VoiceEventType.NARRATOR)

            # Infer emotion from event type
            emotion_map = {
                "narrator_dramatic": EmotionHint.DRAMATIC,
                "narrator_whisper": EmotionHint.CONSPIRATORIAL,
            }
            emotion = emotion_map.get(event_type, EmotionHint.NEUTRAL)

            event = VoiceEvent(
                event_type=voice_event_type,
                text=text,
                speaker_id="narrator",
                speaker_name="The Host",
                emotion=emotion,
                day=self.game_state.day,
                phase=phase,
                priority=2,  # Narrator events are high priority
                metadata=metadata or {},
            )

            await self.voice_emitter.emit(event)

        except Exception as e:
            # Voice emission should never break game logic
            print(f"Warning: Failed to emit narrator voice: {e}")

    async def _send_message_async(self, prompt: str) -> str:
        """Send message via Interactions API with server-side state.

        Args:
            prompt: Prompt to send

        Returns:
            Model's response text
        """
        if self.agy is not None and self.agy.available:
            text = await self.agy.send(prompt)
            if text:
                check_text(text, "gm narration")
                return text
            print(f"GM narration: agy call failed ({self.agy.failures} in a row), trying fallback")
        if not self.client:
            return ""

        try:
            # Build input - include World Bible as document on first turn
            if not self.current_interaction_id and self.world_bible_file:
                # First turn: include World Bible document for context
                input_content = [
                    {"type": "document", "uri": self.world_bible_file.uri},
                    {"type": "text", "text": prompt}
                ]
            else:
                input_content = prompt

            # Create interaction with previous_interaction_id for continuity
            create_kwargs: Dict[str, Any] = dict(
                model=self.model_name,
                input=input_content,
                previous_interaction_id=self.current_interaction_id,
                system_instruction=self._get_system_instruction() if not self.current_interaction_id else None,
            )
            thinking_level = os.getenv("TRAITORSIM_GEMINI_THINKING_LEVEL")
            if thinking_level:
                create_kwargs["generation_config"] = {"thinking_level": thinking_level}
            interaction = self.client.interactions.create(**create_kwargs)
            _record_gm_usage(self.model_name, getattr(interaction, "usage", None))

            # Update interaction ID for next turn
            self.current_interaction_id = interaction.id

            # Extract response text (google-genai v2+ uses output_text)
            text = ""
            if hasattr(interaction, 'outputs'):
                # Legacy SDK (google-generativeai < 1.0)
                if interaction.outputs:
                    text = interaction.outputs[-1].text.strip()
            elif interaction.output_text is not None:
                text = interaction.output_text.strip()
            # Non-fatal: log real-brand leaks in narration, never alter it.
            check_text(text, "gm narration")
            return text

        except Exception as e:
            print(f"Error in Interactions API call: {e}")
            import traceback
            traceback.print_exc()
            return ""

    async def announce_game_start_async(
        self, players: List[str], traitors: List[str], faithful: List[str]
    ) -> str:
        """Generate game start announcement.

        Args:
            players: List of all player names
            traitors: List of traitor names (for GM context only)
            faithful: List of faithful names (for GM context only)

        Returns:
            Opening narration
        """
        if not self.has_llm:
            return self._fallback_game_start(players)

        prompt = f"""Generate the opening announcement for "The Traitors" game.

**Context**:
- {len(players)} contestants have arrived
- {len(traitors)} Traitors among them: {', '.join(traitors)}
- {len(faithful)} innocent Faithfuls
- Prize pot starts at $0, grows with successful missions

Create a dramatic opening narration (2-3 sentences) welcoming contestants and hinting at the betrayal to come."""

        response = await self._send_message_async(prompt)
        result = response if response else self._fallback_game_start(players)

        # Emit narrator voice event
        await self._emit_narrator_voice(
            text=result,
            event_type="narrator_dramatic",
            phase="init",
            metadata={"player_count": len(players), "traitor_count": len(traitors)},
        )

        return result

    async def announce_murder_async(self, victim_name: str, day: int) -> str:
        """Generate murder announcement for Breakfast phase.

        Args:
            victim_name: Name of murdered player
            day: Current day number

        Returns:
            Breakfast narration revealing the murder
        """
        if not self.has_llm:
            return self._fallback_murder(victim_name, day)

        prompt = f"""Generate the Breakfast phase announcement for Day {day}.

**Event**: {victim_name} was murdered by the Traitors last night.

Create a dramatic reveal (2-3 sentences) announcing this death to the remaining contestants."""

        response = await self._send_message_async(prompt)
        result = response if response else self._fallback_murder(victim_name, day)

        # Emit narrator voice event (somber/dramatic for murder)
        await self._emit_narrator_voice(
            text=result,
            event_type="narrator_dramatic",
            phase="breakfast",
            metadata={"victim": victim_name, "day": day},
        )

        return result

    async def describe_mission_async(
        self, mission_type: str, difficulty: float, day: int
    ) -> str:
        """Generate mission description.

        Args:
            mission_type: Type of mission (e.g., "Skill Check")
            difficulty: Mission difficulty (0.0-1.0)
            day: Current day number

        Returns:
            Mission phase narration
        """
        if not self.has_llm:
            return self._fallback_mission(mission_type, difficulty)

        difficulty_desc = (
            "extremely difficult"
            if difficulty > 0.7
            else "challenging"
            if difficulty > 0.5
            else "moderate"
        )

        prompt = f"""Generate the Mission phase announcement for Day {day}.

**Mission Details**:
- Type: {mission_type}
- Difficulty: {difficulty_desc}

Create a dramatic mission briefing (2-3 sentences) building tension around this challenge."""

        response = await self._send_message_async(prompt)
        result = response if response else self._fallback_mission(mission_type, difficulty)

        # Emit narrator voice event
        await self._emit_narrator_voice(
            text=result,
            event_type="narrator",
            phase="mission",
            metadata={"mission_type": mission_type, "difficulty": difficulty},
        )

        return result

    async def announce_mission_result_async(
        self, success_rate: float, earnings: float, day: int
    ) -> str:
        """Generate mission result announcement.

        Args:
            success_rate: Percentage of players who succeeded (0.0-1.0)
            earnings: Amount added to prize pot
            day: Current day number

        Returns:
            Mission result narration
        """
        if not self.has_llm:
            return self._fallback_mission_result(success_rate, earnings)

        result = "succeeded" if success_rate >= 0.5 else "failed"

        prompt = f"""Generate the mission result announcement for Day {day}.

**Result**:
- Performance: {success_rate:.0%} success rate
- Outcome: Mission {result}
- Earnings: ${earnings:,.0f} added to prize pot

Create a dramatic announcement (2-3 sentences) revealing these results."""

        response = await self._send_message_async(prompt)
        result = response if response else self._fallback_mission_result(success_rate, earnings)

        # Emit narrator voice event
        await self._emit_narrator_voice(
            text=result,
            event_type="narrator",
            phase="mission",
            metadata={"success_rate": success_rate, "earnings": earnings},
        )

        return result

    async def announce_banishment_async(
        self, banished_name: str, role: str, votes: Dict[str, int], day: int,
        banished_id: Optional[str] = None
    ) -> str:
        """Generate banishment announcement for Round Table.

        Args:
            banished_name: Name of banished player
            role: Revealed role ("traitor" or "faithful")
            votes: Vote counts per player (keyed by player_id)
            day: Current day number
            banished_id: Optional player ID for vote count lookup

        Returns:
            Round Table narration with vote reveal
        """
        if not self.has_llm:
            return self._fallback_banishment(banished_name, role)

        # Get vote count - votes dict is keyed by player_id, not name
        vote_count = votes.get(banished_id, 0) if banished_id else max(votes.values()) if votes else 0

        prompt = f"""Generate the Round Table banishment announcement for Day {day}.

**Result**:
- Banished: {banished_name}
- Revealed role: {role.upper()}
- Vote count: {vote_count} votes

Create a dramatic announcement (2-3 sentences) revealing the banishment and their true role."""

        response = await self._send_message_async(prompt)
        result = response if response else self._fallback_banishment(banished_name, role)

        # Emit narrator voice event (dramatic reveal)
        await self._emit_narrator_voice(
            text=result,
            event_type="narrator_dramatic",
            phase="roundtable",
            metadata={"banished": banished_name, "role": role, "votes": votes},
        )

        return result

    async def announce_finale_async(
        self, winner: str, survivors: List[str], *, beneficiary: str = "personal"
    ) -> str:
        """Generate finale announcement.

        Args:
            winner: Winning team ("FAITHFUL" or "TRAITOR")
            survivors: List of surviving player names
            beneficiary: ``personal`` or ``charity`` (prize goes to charity)

        Returns:
            Finale narration
        """
        if not self.has_llm:
            return self._fallback_finale(winner, survivors, beneficiary=beneficiary)

        prompt = f"""Generate the finale announcement for "The Traitors".

**Outcome**:
- Winners: {winner}S
- Survivors: {', '.join(survivors)}

Create a dramatic finale narration (3-4 sentences) wrapping up the game and declaring the victors."""
        if beneficiary == "charity":
            prompt += CHARITY_FINALE_INSTRUCTION

        response = await self._send_message_async(prompt)
        result = response if response else self._fallback_finale(winner, survivors, beneficiary=beneficiary)

        # Emit narrator voice event (triumphant finale)
        await self._emit_narrator_voice(
            text=result,
            event_type="narrator_dramatic",
            phase="finale",
            metadata={"winner": winner, "survivors": survivors},
        )

        return result

    # Fallback methods for when Gemini API is unavailable

    def _fallback_game_start(self, players: List[str]) -> str:
        """Fallback game start message."""
        return f"Welcome to The Traitors. {len(players)} contestants enter the castle, but betrayal lurks within..."

    def _fallback_murder(self, victim_name: str, day: int) -> str:
        """Fallback murder announcement."""
        return f"Day {day} - Breakfast: {victim_name} has been murdered by the Traitors."

    def _fallback_mission(self, mission_type: str, difficulty: float) -> str:
        """Fallback mission description."""
        return f"Today's mission: {mission_type}. Will the team work together, or will the Traitors sabotage?"

    def _fallback_mission_result(self, success_rate: float, earnings: float) -> str:
        """Fallback mission result."""
        result = "succeeded" if success_rate >= 0.5 else "failed"
        return f"The mission has {result}. ${earnings:,.0f} added to the prize pot."

    def _fallback_banishment(self, banished_name: str, role: str) -> str:
        """Fallback banishment announcement."""
        return f"{banished_name} has been banished. They were a {role.upper()}."

    def _fallback_finale(
        self, winner: str, survivors: List[str], *, beneficiary: str = "personal"
    ) -> str:
        """Fallback finale announcement."""
        if beneficiary == "charity":
            return (
                f"The game is over. The {winner}S have won the prize pot for their "
                f"chosen charities! Survivors: {', '.join(survivors)}"
            )
        return f"The game is over. The {winner}S have won! Survivors: {', '.join(survivors)}"

    # Synchronous wrappers for backward compatibility

    def announce_game_start(
        self, players: List[str], traitors: List[str], faithful: List[str]
    ) -> str:
        """Synchronous version of announce_game_start_async."""
        import asyncio

        return asyncio.run(self.announce_game_start_async(players, traitors, faithful))

    def announce_murder(self, victim_name: str, day: int) -> str:
        """Synchronous version of announce_murder_async."""
        import asyncio

        return asyncio.run(self.announce_murder_async(victim_name, day))

    def describe_mission(self, mission_type: str, difficulty: float, day: int) -> str:
        """Synchronous version of describe_mission_async."""
        import asyncio

        return asyncio.run(self.describe_mission_async(mission_type, difficulty, day))

    def announce_mission_result(
        self, success_rate: float, earnings: float, day: int
    ) -> str:
        """Synchronous version of announce_mission_result_async."""
        import asyncio

        return asyncio.run(
            self.announce_mission_result_async(success_rate, earnings, day)
        )

    def announce_banishment(
        self, banished_name: str, role: str, votes: Dict[str, int], day: int
    ) -> str:
        """Synchronous version of announce_banishment_async."""
        import asyncio

        return asyncio.run(
            self.announce_banishment_async(banished_name, role, votes, day)
        )

    def announce_finale(self, winner: str, survivors: List[str]) -> str:
        """Synchronous version of announce_finale_async."""
        import asyncio

        return asyncio.run(self.announce_finale_async(winner, survivors))
