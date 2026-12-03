"""Game configuration dataclass.

Based on comprehensive research of The Traitors Wiki (Dec 2025).
Supports UK, US, Australia, Canada, and other international rule variants.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence, Tuple

from .rulesets import RulesetError, load_ruleset, to_profile


DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"

# Finale narration rule for ``prize.beneficiary: charity`` profiles.
CHARITY_FINALE_INSTRUCTION = (
    "\n\nThe prize pot is played for charity: the winners take it for the "
    "charities they chose, not for themselves. Say so, and never describe it "
    "as personal winnings or money they keep."
)


@dataclass
class GameConfig:
    """Configuration for game rules and setup.

    Rule variants based on actual show mechanics:
    - UK: 22-25 players, 3 Traitors, Vote to End, Seer power (S3+), no Dagger
    - US: 20-23 players, 3-4 Traitors, Vote to End, Seer power (S3+), no Dagger
    - Australia: 20-24 players, 3-4 Traitors, enhanced Shield (also blocks banishment)
    - Canada: 20 players, 3 Traitors, Dagger available, Ultimatum recruitment
    """

    # ===========================================
    # PLAYER SETUP
    # ===========================================
    total_players: int = 22  # UK standard: 22-25, US: 20-23
    num_traitors: int = 3  # UK always 3, US 3-4 (we default to UK standard)

    # ===========================================
    # RULE SET PRESETS
    # ===========================================
    # "uk" = UK rules (no Dagger, Seer available, standard Shield)
    # "us" = US rules (similar to UK)
    # "australia" = Enhanced Shield (blocks murder AND banishment)
    # "canada" = Dagger available, standard rules
    # "custom" = Use individual settings below
    rule_set: str = "uk"

    # ===========================================
    # RECRUITMENT MECHANICS
    # ===========================================
    enable_recruitment: bool = True  # Traitor recruitment when traitor banished
    # "standard" = Faithful can decline (night wasted if declined)
    # "ultimatum" = Join or be murdered immediately (UK Series 1+)
    # "blackmail" = Forced recruitment, no choice (Norway)
    recruitment_type: str = "standard"
    # Host-only director recruitment policy for profiles whose
    # ``recruitment.trigger`` is ``director_triggered`` (inferred; see
    # docs/rulesets.md "Director recruitment policy"). False restores the
    # explicit-scheduling-only behaviour.
    director_recruitment_policy: bool = True
    # D1 host-only director boundary policies (docs/rulesets.md "Director
    # boundary policies (D1)"). Each fires at most once per game, only when
    # the active profile enables the mechanic and nothing explicit already
    # scheduled it; False restores the explicit-call-only behaviour.
    director_sole_traitor_ultimatum_policy: bool = True  # uk_s3 ultimatum
    director_early_recruit_policy: bool = True  # ie_s2 night-one recruit
    director_duel_policy: bool = True  # uk_celebrity_s2 night-one duel
    director_accomplice_trial_policy: bool = True  # us_s5 night-3 trial
    director_pardon_policy: bool = True  # us_s5 day-8 pardon mission
    director_secret_traitor_power_end_policy: bool = True  # uk_s4 day 4
    director_seer_policy: bool = True  # uk_s3 Seer before the final four

    # ===========================================
    # SHIELD MECHANICS
    # ===========================================
    enable_shields: bool = True  # Shield protects from murder
    shield_visibility: str = "secret"  # "secret" or "public"
    # Shield power scope:
    # "murder_only" = Standard (UK/US/most versions) - only blocks murder
    # "murder_and_banishment" = Australia variant - blocks both
    shield_power: str = "murder_only"

    # ===========================================
    # DAGGER MECHANICS (based on actual show research)
    # ===========================================
    # IMPORTANT: UK and US versions do NOT use the Dagger!
    # Dagger is used in: Canada, France, Netherlands, Norway, etc.
    # "never" = No dagger (UK/US accurate - they use Seer instead)
    # "rare" = Offered on specific days as Shield OR Dagger choice (Canada style)
    # "every_mission" = Unrealistic legacy behavior
    dagger_mode: str = "never"  # Changed to "never" for UK/US accuracy
    dagger_mission_days: Tuple[int, ...] = (4, 8)  # Only if dagger_mode="rare"

    # ===========================================
    # SEER POWER (UK Series 3+, US Season 3+)
    # ===========================================
    # Allows one player to confirm another's true role (Traitor/Faithful)
    # The authoritative engine requires an explicit director directive.
    enable_seer: bool = True  # UK/US use Seer instead of Dagger
    # Explicit production/director plan. None means no Seer directive.
    seer_mission_day: Optional[int] = None
    # Deprecated compatibility input; GameEngineAsync deliberately ignores it.
    seer_available_day: int = 8
    # "mission_winner" = Top mission performer wins Seer
    # "auction" = Players bid prize money for Seer
    seer_acquisition: str = "mission_winner"

    # ===========================================
    # DEATH LIST / ON TRIAL MECHANIC
    # ===========================================
    # Traitors pre-select 3-4 murder candidates, restricting their choices
    # Used when "Traitors have been too efficient at murdering"
    enable_death_list: bool = False  # Optional mechanic

    # ===========================================
    # MISSION SETTINGS
    # ===========================================
    mission_base_reward: float = 10000.0  # UK: £2,000-10,000, US: $5,000-30,000
    mission_difficulty: float = (
        0.3  # Lower = easier (0.5 was too hard, caused ~25% success)
    )
    # Missions v1 calibration (aired survey: 94/97 missions succeed, median
    # pot share 83%, Shields in ~52% of episodes, usually one).
    mission_bank_floor: float = 0.5  # share banked = floor + slope * avg score
    mission_bank_slope: float = 0.8
    mission_failure_rate: float = 0.03  # whole-mission flop, banks nothing
    mission_shield_rate: float = 0.52  # chance a mission awards one Shield
    enable_dramatic_entry: bool = True  # Breakfast order tells

    # ===========================================
    # VOTING / BANISHMENT
    # ===========================================
    # "revote" = Standard - revote with only tied players eligible (UK/US)
    # "random" = Random selection if tie persists
    # "countback" = Cumulative season votes determine winner
    tie_break_method: str = "revote"

    # ===========================================
    # ENDGAME MECHANICS
    # ===========================================
    # "vote_to_end" = UK/US standard - unanimous vote required to end
    # "traitors_dilemma" = Australia S2 - Share/Steal between Traitors
    # "prisoners_dilemma" = Netherlands original - all finalists Share/Steal
    end_game_type: str = "vote_to_end"
    final_player_count: int = 4  # Game can end when this many remain

    # 2025 Rule Change: Eliminated endgame players don't reveal their role
    # Forces remaining players to rely on intuition
    endgame_reveal_roles: bool = False  # False = 2025 rules, True = classic

    # ===========================================
    # AI CONFIGURATION
    # ===========================================
    gemini_model: str = field(
        default_factory=lambda: os.getenv("TRAITORSIM_GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
    )
    claude_model: str = "claude-sonnet-4-5-20250929"

    # ===========================================
    # PLAYER AGENT BACKEND
    # ===========================================
    # "claude_sdk" = existing Claude Agent SDK players (default)
    # "concordia" = optional Concordia cognition backend (Python 3.12+ extra)
    agent_backend: str = "claude_sdk"

    # ===========================================
    # AGENT MODEL PROVIDER (Claude Agent SDK)
    # ===========================================
    # Player agents can use Anthropic Claude or Z.AI GLM-4.7 (Claude-compatible API)
    # "auto" = Try Anthropic first, fallback to Z.AI on failure (default, most resilient)
    # "anthropic" = Use Claude models via Anthropic API only
    # "zai" = Use GLM-4.7 via Z.AI API only (claude-compatible drop-in)
    agent_model_provider: str = "auto"

    # Model to use for player agents (overrides claude_model for agents)
    # For Z.AI: "GLM-4.7" (maps to claude-opus-4), "GLM-4.5-Air" (maps to claude-haiku)
    agent_model: str = "claude-sonnet-4-5-20250929"

    # Enable automatic fallback to Z.AI GLM if Anthropic fails
    # Only used when agent_model_provider="anthropic"
    agent_fallback_enabled: bool = False

    # Z.AI API configuration (only needed if using zai provider or fallback)
    zai_api_key: Optional[str] = None
    zai_base_url: str = "https://api.z.ai/api/anthropic"

    # ===========================================
    # VOICE INTEGRATION
    # ===========================================
    # "disabled" = No voice generation (default for development)
    # "episode" = Generate audio episode files post-game
    # "hitl" = Human-in-the-loop real-time voice (requires Deepgram + ElevenLabs)
    voice_mode: str = "disabled"
    voice_output_dir: str = "output/voice"
    # ElevenLabs voice IDs for character TTS (mapped per persona)
    elevenlabs_voice_map: Optional[dict] = None

    # ===========================================
    # PERSONA GENERATION
    # ===========================================
    personality_generation: str = "archetype"
    persona_library_path: str = "data/personas/library"
    # None (default): the engine composes a per-game World Bible for the
    # selected ruleset (traitorsim.world.bible). A path overrides it with a
    # static file, e.g. the generated uk_s3 WORLD_BIBLE.md.
    world_bible_path: Optional[str] = None

    # ===========================================
    # LOGGING
    # ===========================================
    verbose: bool = True
    save_transcripts: bool = True
    # Emit typed GameEvents to data/sessions/{session_id}/events.jsonl and
    # keep a world_snapshot.json in sync (consumed by the projection API)
    enable_event_log: bool = True

    # ===========================================
    # API SETTINGS
    # ===========================================
    gemini_api_key: Optional[str] = None
    anthropic_api_key: Optional[str] = None

    # ===========================================
    # SAFETY LIMITS
    # ===========================================
    max_days: int = 20  # Typical season is 10-12 days
    # Seed for engine-owned deliberation structure (per-day speaking order).
    # None: drawn once from the process RNG at engine start and kept on
    # GameState.game_seed, so a game is reproducible from its recorded seed.
    game_seed: Optional[int] = None

    # Legacy and synthetic direct constructors intentionally leave this unset;
    # the engine then runs the default ``uk_s3`` ruleset.
    ruleset_id: Optional[str] = None
    # Extra directories for non-bundled (e.g. test fixture) profiles. Bundled
    # profiles always win over these.
    ruleset_search_paths: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validate the explicit director plan without inferring one."""
        day = self.seer_mission_day
        if day is None:
            return
        if not isinstance(day, int) or isinstance(day, bool):
            raise TypeError("Seer mission day must be an integer or None")
        if day < 1 or day > self.max_days:
            raise ValueError(
                f"Seer mission day must be within configured game days 1-{self.max_days}"
            )

    @classmethod
    def from_ruleset(
        cls,
        ruleset_id: str,
        *,
        total_players: Optional[int] = None,
        num_traitors: Optional[int] = None,
        ruleset_search_paths: Sequence[str | Path] = (),
        **settings: Any,
    ) -> "GameConfig":
        """Build a config whose roster is derived from a validated ruleset contract."""
        contract = load_ruleset(ruleset_id, search_paths=ruleset_search_paths)
        roster = to_profile(contract)["mechanics"]["roster"]
        contract_players = roster["size"]
        contract_traitors = roster["initial_traitors"]

        if total_players is not None and total_players != contract_players:
            raise RulesetError(
                f"players override {total_players} does not match "
                f"{ruleset_id} roster {contract_players}"
            )
        if num_traitors is not None and num_traitors != contract_traitors:
            raise RulesetError(
                f"traitors override {num_traitors} does not match "
                f"{ruleset_id} roster {contract_traitors}"
            )

        return cls(
            total_players=contract_players,
            num_traitors=contract_traitors,
            ruleset_id=contract["identity"]["id"],
            ruleset_search_paths=tuple(str(path) for path in ruleset_search_paths),
            **settings,
        )
