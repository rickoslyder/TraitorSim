"""F1: play-quality fixes from the seven-game Haiku 5.5 transcript review.

See docs/playtests/2026-11-haiku55-review.md. Offline only: model queries are
monkeypatched or replaced with scripted agents; no provider is called.
"""

from __future__ import annotations

import json
import random

import pytest

from src.traitorsim.agents.player_agent_sdk import (
    TRAITOR_PRIVATE_GUIDANCE,
    PlayerAgentSDK,
)
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.deliberation import (
    KNOWN_OVERUSED_PHRASES,
    find_tool_internals,
    overused_phrases,
    phrases_to_avoid,
    public_record_summary,
    sanitise_public_text,
    speaking_order,
)
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.core.rulesets import resolve_ruleset
from src.traitorsim.mcp import game_tools
from src.traitorsim.mcp.sdk_tools import create_game_tools_for_player
from src.traitorsim.persona.persona_loader import PersonaLoader
from src.traitorsim.world.bible import load_overlay
from src.traitorsim.world.casting import _name_clash_count, name_keys, select_cast
from src.traitorsim.world.decision_briefs import (
    pardon_brief,
    recruitment_offer_brief,
    role_goal_text,
)
from tests.test_us_s5_accomplice_and_pardon_p4f import _nb_engine, _roundtable

PROFILES = ("uk_s3", "uk_s4", "uk_celebrity_s2", "ie_s2", "us_s5_new_blood")
MODES = (
    "standard",
    "sole_traitor_ultimatum",
    "early_recruit_chooses_murder",
    "duel",
    "accomplice_trial",
)


def _config(ruleset_id: str, **kwargs) -> GameConfig:
    if ruleset_id == "uk_s3":
        return GameConfig(enable_event_log=False, voice_mode="disabled", **kwargs)
    return GameConfig.from_ruleset(
        ruleset_id, enable_event_log=False, voice_mode="disabled", **kwargs
    )


# --- 1. recruitment and pardon framing ---------------------------------------


@pytest.mark.parametrize("ruleset_id", PROFILES)
def test_every_role_plays_for_the_prize_money(ruleset_id) -> None:
    mechanics = resolve_ruleset(ruleset_id).mechanics
    faithful = role_goal_text("faithful", mechanics)
    traitor = role_goal_text("traitor", mechanics)
    for text in (faithful, traitor):
        assert "win the prize money" in text
        assert "split" in text  # the profile's finale.prize_split sentence
    assert "banishing every Traitor" in faithful
    # Recruitment is on in every shipped profile: roles can change.
    assert "Roles can change" in faithful
    assert "Traitor win" in faithful


def test_charity_season_says_the_money_goes_to_charity() -> None:
    text = role_goal_text("faithful", resolve_ruleset("uk_celebrity_s2").mechanics)
    assert "charity" in text


@pytest.mark.parametrize("mode", MODES)
def test_recruitment_brief_explains_mode_and_both_outcomes(mode) -> None:
    brief = recruitment_offer_brief(mode, resolve_ruleset("us_s5_new_blood").mechanics)
    assert "If you ACCEPT:" in brief and "If you REFUSE:" in brief
    assert "Traitor win" in brief and "fund" in brief
    assert "Both answers are legitimate" in brief
    # Neutral: no instruction to pick either answer.
    lowered = brief.lower()
    for steer in ("you should accept", "you should refuse", "always accept", "never accept"):
        assert steer not in lowered


def test_ultimatum_brief_states_refusal_is_murder_tonight() -> None:
    brief = recruitment_offer_brief(
        "sole_traitor_ultimatum", resolve_ruleset("uk_s3").mechanics
    )
    assert "Refusing an ultimatum means immediate murder." in brief  # profile prose
    assert "win nothing" in brief
    assert "Shield" in brief  # uk_s3 has Shields; the decline path is Shield-aware


def test_standard_brief_uses_profile_prose_for_refusal() -> None:
    brief = recruitment_offer_brief("standard", resolve_ruleset("uk_s3").mechanics)
    assert "A Faithful who refuses a standard offer stays Faithful." in brief
    assert "A recruit becomes a Traitor the moment they accept." in brief


def _sdk_agent(engine, pid):
    state = engine.game_state
    return PlayerAgentSDK(state.get_player(pid), state, config=engine.config)


@pytest.mark.asyncio
async def test_decide_recruitment_prompt_carries_the_brief(monkeypatch) -> None:
    engine = _nb_engine(day=3)
    agent = _sdk_agent(engine, "p05")
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await agent.decide_recruitment_async("sole_traitor_ultimatum", "d-1", 3)
    prompt = prompts[0]
    assert "decide_recruitment" in prompt and "d-1" in prompt
    assert "Offer type: Ultimatum" in prompt
    assert "If you ACCEPT:" in prompt and "If you REFUSE:" in prompt
    assert "Traitor win" in prompt
    # No other player's role reaches the offer prompt.
    for player in engine.game_state.players:
        if player.id != "p05":
            assert player.id not in prompt


def test_system_prompt_frames_money_and_keeps_secrecy() -> None:
    engine = _nb_engine(day=3)
    faithful = _sdk_agent(engine, "p05")._get_system_prompt()
    traitor = _sdk_agent(engine, "p00")._get_system_prompt()
    assert "You are a FAITHFUL contestant. You are here to win the prize money." in faithful
    assert "Roles can change" in faithful
    assert "You are a TRAITOR. You are here to win the prize money." in traitor
    for prompt in (faithful, traitor):
        assert "Your role is secret" in prompt
        assert "statement IDs" in prompt  # public speech rules
    # Traitor-only craft guidance never reaches a Faithful.
    assert TRAITOR_PRIVATE_GUIDANCE in traitor
    assert "Private Traitor craft" not in faithful
    # Teammates stay Traitor-only knowledge.
    assert "Living Traitor Teammates" in traitor
    assert "Living Traitor Teammates" not in faithful


def test_traitor_guidance_covers_the_review_findings() -> None:
    text = TRAITOR_PRIVATE_GUIDANCE.lower()
    assert "identical bloc" in text
    assert "distanc" in text
    assert "gut feeling" in text
    assert "avoiding suspicion" in text


def test_pardon_brief_states_use_and_cost() -> None:
    brief = pardon_brief("Darren", resolve_ruleset("us_s5_new_blood").mechanics)
    assert brief.startswith("Pardon: the winner of the pardon mission")  # profile prose
    assert "If you USE it: Darren stays" in brief
    assert "If you DO NOT use it: Darren leaves" in brief
    assert "lost for good" in brief


@pytest.mark.parametrize("decision", [True, False])
@pytest.mark.asyncio
async def test_pardon_reasoning_is_stored_host_only(monkeypatch, decision) -> None:
    engine = _nb_engine(day=6)
    state = engine.game_state
    holder = "p05"
    agent = _sdk_agent(engine, holder)
    engine.player_agents[holder] = agent
    engine.grant_pardon(holder_id=holder, day=6)
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)
        tools = {t.name: t for t in create_game_tools_for_player(agent.tool_context)}
        result = await tools["decide_pardon"].handler(
            {
                "day": 6,
                "banished_player_id": "p00",
                "decision": decision,
                "reasoning": "  Rae private pardon reasoning.  ",
            }
        )
        assert "isError" not in result

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await _roundtable(engine, monkeypatch, "p00")

    assert "If you USE it" in prompts[0] and "If you DO NOT use it" in prompts[0]
    record = state.pardon_record
    assert record["holder_reasoning"] == "Rae private pardon reasoning."
    assert record["status"] == ("used" if decision else "declined")
    # Host-only: the reasoning is in the host export, never in public events.
    assert state.to_export_dict()["pardon_record"]["holder_reasoning"]
    assert "Rae private pardon reasoning" not in json.dumps(state.events)
    assert "Rae private pardon reasoning" not in json.dumps(state.public_day_record)


@pytest.mark.asyncio
async def test_silent_pardon_records_no_reasoning(monkeypatch) -> None:
    engine = _nb_engine(day=6, scripts={"p05": {"pardon": None}})
    engine.grant_pardon(holder_id="p05", day=6)
    await _roundtable(engine, monkeypatch, "p00")
    record = engine.game_state.pardon_record
    assert record["decision_status"] == "technical_fallback_banishment_stands"
    assert record["holder_reasoning"] is None


# --- 2. deliberation structure -----------------------------------------------


def test_speaking_order_is_deterministic_per_seed_and_day() -> None:
    ids = [f"p{i:02d}" for i in range(12)]
    assert speaking_order(ids, 7, 3) == speaking_order(list(reversed(ids)), 7, 3)
    assert sorted(speaking_order(ids, 7, 3)) == ids
    days = {tuple(speaking_order(ids, 7, day)) for day in range(1, 11)}
    assert len(days) > 1  # varies by day
    seeds = {tuple(speaking_order(ids, seed, 3)) for seed in range(10)}
    assert len(seeds) > 1  # varies by seed
    # Not ID order by rule: across many seeds the lowest ID opens about 1/12.
    openers = [speaking_order(ids, seed, 2)[0] for seed in range(600)]
    assert openers.count("p00") < 120


def _plain_state(day=3):
    state = GameState(day=day, phase=GamePhase.ROUNDTABLE)
    state.players = [
        Player(f"p{i:02d}", f"Name{i:02d}", Role.TRAITOR if i in (2, 5) else Role.FAITHFUL)
        for i in range(8)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    return state


class _SpyAgent:
    def __init__(self, player, text="Plain public words."):
        self.player = player
        self.text = text
        self.tool_context = {}
        self.calls = []

    async def make_public_roundtable_statement_async(
        self, stage, public_transcript, accusation_statement_ids=None
    ):
        self.calls.append(
            {
                "stage": stage,
                "summary": self.tool_context.get("public_record_summary"),
                "avoid": list(self.tool_context.get("phrases_to_avoid") or []),
            }
        )
        if stage == "defence":
            return {
                "subject_player_id": self.player.id,
                "text": self.text,
                "responds_to_statement_ids": list(accusation_statement_ids or []),
            }
        others = sorted(p.id for p in self.player_alive_others())
        return {
            "subject_player_id": others[0],
            "text": self.text,
            "responds_to_statement_ids": [],
        }

    def player_alive_others(self):
        return [p for p in self._state.alive_players if p.id != self.player.id]


def _engine_with(state, agents, seed=11):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=2,
            enable_event_log=False,
            voice_mode="disabled",
            game_seed=seed,
        )
    )
    engine.game_state = state
    state.game_seed = seed
    for agent in agents:
        agent._state = state
    engine.player_agents = {agent.player.id: agent for agent in agents}
    return engine


@pytest.mark.asyncio
async def test_deliberation_uses_the_seeded_order_reproducibly() -> None:
    orders = []
    for _ in range(2):
        state = _plain_state()
        agents = [_SpyAgent(p) for p in state.players]
        engine = _engine_with(state, agents, seed=11)
        transcript = await engine._run_public_deliberation_async()
        # The opening pass; follow-up exchanges add later accusations.
        orders.append([s["speaker_id"] for s in transcript if s["stage"] == "accusation"][:8])
    expected = speaking_order([f"p{i:02d}" for i in range(8)], 11, 3)
    assert orders[0] == orders[1] == expected
    assert expected != sorted(expected)


def test_engine_records_a_game_seed_at_init(monkeypatch) -> None:
    engine = GameEngineAsync(_config("uk_s3", game_seed=1234))
    engine._initialize_players()
    assert engine.game_state.game_seed == 1234
    assert engine.game_state.to_export_dict()["game_seed"] == 1234
    unseeded = GameEngineAsync(_config("uk_s3"))
    unseeded._initialize_players()
    assert isinstance(unseeded.game_state.game_seed, int)


def _history_state():
    state = _plain_state(day=3)
    state.public_day_record = [
        {"day": 1, "kind": "banishment", "player_id": "p07", "player_name": "Name07",
         "revealed_role": "faithful"},
        {"day": 2, "kind": "murder_revealed", "player_id": "p06", "player_name": "Name06"},
        {"day": 2, "kind": "banishment", "player_id": "p02", "player_name": "Name02",
         "revealed_role": "traitor"},
        {"day": 3, "kind": "murder_revealed", "player_id": "p04", "player_name": "Name04"},
    ]
    for pid in ("p07", "p06", "p02", "p04"):
        state.get_player(pid).alive = False
    state.ballot_round_history = [
        {"day": 2, "round_type": "ordinary", "ballots": [
            {"voter_id": "p00", "target_id": "p02"},
            {"voter_id": "p01", "target_id": "p02"},
            {"voter_id": "p05", "target_id": "p03"},
        ]},
    ]
    return state


def test_public_record_summary_lists_murders_banishments_and_votes() -> None:
    summary = public_record_summary(_history_state())
    assert "Day 1 Round Table: Name07 was banished, revealed as FAITHFUL." in summary
    assert "Day 2 breakfast: Name06 had been murdered." in summary
    assert "Day 2 Round Table: Name02 was banished, revealed as TRAITOR." in summary
    assert "Day 3 breakfast: Name04 had been murdered." in summary
    assert "Name02 <- Name00, Name01 (2)" in summary
    assert "Name03 <- Name05 (1)" in summary


def test_public_record_summary_never_leaks_hidden_roles_or_host_data() -> None:
    state = _history_state()
    # Host-only material that must not reach the summary.
    state.murder_decision_history = [{"secret": "conclave chose Name04 HOSTSECRET"}]
    state.recruitment_history = [{"reasoning": "HOSTSECRET recruit"}]
    state.pardon_record = {"holder_reasoning": "HOSTSECRET pardon"}
    state.seer_private_knowledge = {"p00": [{"note": "HOSTSECRET seer"}]}
    # A silent (unrevealed) banishment must not print a role.
    state.public_day_record.append(
        {"day": 2, "kind": "banishment", "player_id": "p05", "player_name": "Name05"}
    )
    summary = public_record_summary(state)
    assert "HOSTSECRET" not in summary
    assert "Name05 was banished, role not revealed." in summary
    # Only roles revealed in the record appear: p05 is a living-world Traitor
    # in this fixture and must never be labelled.
    revealed = summary.lower().count("revealed as")
    assert revealed == 2
    assert "Name05 was banished, revealed" not in summary
    # Murder victims' roles are not published by breakfast either.
    assert "Name06 had been murdered." in summary
    assert "Name06 had been murdered, " not in summary


@pytest.mark.asyncio
async def test_engine_public_day_record_is_role_safe(monkeypatch) -> None:
    # A real Round Table with a hidden-role banishment (New Blood reveal stop
    # is not reached here, so this one reveals) plus a pardon and a murder.
    engine = _nb_engine(day=4)
    state = engine.game_state
    await _roundtable(engine, monkeypatch, "p03")
    entries = [e for e in state.public_day_record if e["kind"] == "banishment"]
    assert entries == [
        {"day": 4, "kind": "banishment", "player_id": "p03", "player_name": "P03",
         "revealed_role": "faithful"}
    ]
    assert set(entries[0]) <= {"day", "kind", "player_id", "player_name", "revealed_role"}


@pytest.mark.asyncio
async def test_unrevealed_banishment_records_no_role(monkeypatch) -> None:
    engine = _nb_engine(day=4)
    state = engine.game_state
    # Force the reveal stop (e.g. New Blood's last banishment before the end).
    monkeypatch.setattr(
        type(engine._active_ruleset()), "round_table_reveals_role", lambda self, alive: False
    )
    await _roundtable(engine, monkeypatch, "p00")  # a Traitor
    entry = [e for e in state.public_day_record if e["kind"] == "banishment"][0]
    assert entry["player_id"] == "p00" and "revealed_role" not in entry
    assert "traitor" not in json.dumps(state.public_day_record).lower()


@pytest.mark.asyncio
async def test_speakers_receive_summary_and_phrases_and_context_is_cleared() -> None:
    state = _history_state()
    living = [p for p in state.players if p.alive]
    agents = [_SpyAgent(p, text="Fair challenge, and you still haven't answered.") for p in living]
    engine = _engine_with(state, agents)
    await engine._run_public_deliberation_async()
    first = next(a for a in agents if a.calls and a.calls[0]["stage"] == "accusation")
    assert "Name02 was banished, revealed as TRAITOR." in first.calls[0]["summary"]
    for agent in agents:
        for call in agent.calls:
            assert call["summary"] == first.calls[0]["summary"]
            for tic in KNOWN_OVERUSED_PHRASES:
                assert tic in call["avoid"]
        assert "public_record_summary" not in agent.tool_context
        assert "phrases_to_avoid" not in agent.tool_context
    # Later speakers see today's repeats called out.
    later = [a.calls[0]["avoid"] for a in agents if a.calls][-1]
    assert any("you still haven't" in phrase for phrase in later)


@pytest.mark.asyncio
async def test_statement_prompt_includes_record_rules_and_phrases(monkeypatch) -> None:
    engine = _nb_engine(day=3)
    agent = _sdk_agent(engine, "p03")
    agent.tool_context["public_record_summary"] = "Day 2 breakfast: P07 had been murdered."
    agent.tool_context["phrases_to_avoid"] = ["fair challenge"]
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)

    monkeypatch.setattr(agent, "_query_with_fallback", fake_query)
    await agent.make_public_roundtable_statement_async("accusation", [], [])
    prompt = prompts[0]
    assert "Day 2 breakfast: P07 had been murdered." in prompt
    assert '"fair challenge"' in prompt
    assert "suspicion scores" in prompt and "statement IDs" in prompt


@pytest.mark.parametrize(
    "text,issue",
    [
        ("I'm holding my suspicion at 0.55 on Ben.", "suspicion_score"),
        ("Your suspicion score on me is unfair.", "suspicion_score"),
        ("Trust level .7 is where I am.", "suspicion_score"),
        ("Your line at 003 came before Ryan's at 004.", "statement_id"),
        ("See roundtable-day-3-statement-002 for that.", "statement_id"),
        ("As statement 4 said, he dodged.", "statement_id"),
    ],
)
def test_tool_internals_are_detected(text, issue) -> None:
    assert issue in find_tool_internals(text)


@pytest.mark.parametrize(
    "text",
    [
        "Ben voted for Cy on day 2 and then defended her.",
        "We lost £2.50 of the pot on that mission, and 10.5 seconds on the clock.",
        "Three of us voted the same way two days running.",
        "I'm voting with the majority to avoid drawing suspicion onto myself.",
        "My number 1 suspect is Ada.",
    ],
)
def test_ordinary_speech_is_not_flagged(text) -> None:
    assert find_tool_internals(text) == []


def test_sanitiser_strips_internals_and_keeps_meaning() -> None:
    out = sanitise_public_text("I'm holding my suspicion at 0.55 on Ben; your line at 003 was odd.")
    assert find_tool_internals(out) == []
    assert "Ben" in out and "0.55" not in out and "003" not in out


def _statement_context(state, speaker="p01"):
    state.phase = GamePhase.ROUNDTABLE
    return {
        "player_id": speaker,
        "player": state.get_player(speaker),
        "game_state": state,
        "active_roundtable_stage": "accusation",
        "public_roundtable_transcript": [],
        "required_response_statement_ids": [],
    }


def test_public_tool_rejects_internals_once_then_accepts() -> None:
    state = _plain_state()
    context = _statement_context(state)
    args = {"stage": "accusation", "subject_player_id": "p03",
            "text": "Holding Name03 at 0.6 suspicion.", "responds_to_statement_ids": []}
    first = game_tools.make_public_roundtable_statement(args, context)
    assert first.get("isError") is True and "tool internals" in first["content"][0]["text"]
    assert "roundtable_statement_result" not in context
    second = game_tools.make_public_roundtable_statement(args, context)
    assert "isError" not in second
    assert context["roundtable_statement_result"]["text"] == args["text"]


class _InternalsAgent(_SpyAgent):
    """Always quotes internals, even after the tool's one rejection."""


@pytest.mark.asyncio
async def test_engine_sanitises_statements_that_still_quote_internals() -> None:
    state = _plain_state()
    agents = [_InternalsAgent(p, text="Holding suspicion at 0.55; your line at 003.") for p in state.players]
    engine = _engine_with(state, agents)
    transcript = await engine._run_public_deliberation_async()
    for statement in transcript:
        assert find_tool_internals(statement["text"]) == []
        assert "0.55" not in statement["text"] and "003" not in statement["text"]


@pytest.mark.asyncio
async def test_vote_explanations_are_sanitised() -> None:
    state = _plain_state()

    class Voter:
        def __init__(self, player):
            self.player = player
            self.tool_context = {}

        async def cast_vote_async(self):
            ballot = self.tool_context["active_ballot_round"]
            target = ballot["allowed_target_ids"][0]
            self.tool_context["vote_result"] = {
                "target": target,
                "reasoning": "My suspicion score is 0.8 after statement 3.",
                "round_id": ballot["round_id"],
            }
            return target

    agents = [Voter(p) for p in state.players]
    engine = GameEngineAsync(
        GameConfig(total_players=8, num_traitors=2, enable_event_log=False, voice_mode="disabled")
    )
    engine.game_state = state
    engine.player_agents = {a.player.id: a for a in agents}
    await engine._collect_votes_parallel_async(round_type="ordinary")
    for explanation in engine._latest_vote_explanations.values():
        assert find_tool_internals(explanation) == []
        assert "0.8" not in explanation


def test_overused_phrases_finds_openers_and_4grams() -> None:
    texts = [
        "Fair challenge, and you still haven't explained your vote.",
        "Fair challenge, but and you still haven't named anyone.",
        "Ben voted with Cy twice.",
    ]
    phrases = overused_phrases(texts)
    assert "fair challenge" in phrases
    assert any("you still haven't" in p for p in phrases)
    assert all("ben voted" not in p for p in phrases)
    assert set(KNOWN_OVERUSED_PHRASES) <= set(phrases_to_avoid([]))


# --- 3. casting --------------------------------------------------------------


def test_name_keys_ignore_titles_and_nicknames_and_split_double_barrels() -> None:
    assert name_keys("Dr. Rowan Ashworth-Pemberton") == ("rowan", frozenset({"ashworth", "pemberton"}))
    assert name_keys("Charles 'Charlie' Whitmore") == ("charles", frozenset({"whitmore"}))
    assert name_keys("Gemma") == ("gemma", frozenset())


@pytest.mark.parametrize("ruleset_id", PROFILES)
def test_shipped_library_casts_never_repeat_first_names_or_surnames(ruleset_id) -> None:
    library = PersonaLoader("data/personas/library").personas
    active = resolve_ruleset(ruleset_id)
    size = active.mechanics["roster"]["size"]
    for seed in range(40):
        cast, _ = select_cast(library, active, load_overlay(active), size, rng=random.Random(seed))
        assert len(cast) == size
        firsts = [name_keys(p["name"])[0] for p in cast]
        assert len(firsts) == len(set(firsts)), (seed, firsts)
        surnames = [part for p in cast for part in name_keys(p["name"])[1]]
        assert len(surnames) == len(set(surnames)), (seed, surnames)


def test_casting_relaxes_unique_names_only_when_the_library_runs_short(caplog) -> None:
    library = [
        {"skeleton_id": f"g{i}", "name": f"Gemma Surname{i}", "archetype": f"a{i}",
         "demographics": {"location": "London"}, "backstory": ""}
        for i in range(4)
    ]
    active = resolve_ruleset("uk_s3")
    cast, _ = select_cast(library, active, load_overlay(active), 4, rng=random.Random(1))
    assert len(cast) == 4  # still fills the roster
    assert _name_clash_count(cast) == 3
    assert any("repeats" in r.message for r in caplog.records)


def test_public_record_summary_whole_game_track_record() -> None:
    summary = public_record_summary(_history_state())
    assert "Voting record vs revealed roles" in summary
    assert "Name00: voted for revealed Traitors 1, for revealed Faithfuls 0, elsewhere when a Traitor went 0" in summary
    assert "Name05: voted for revealed Traitors 0, for revealed Faithfuls 0, elsewhere when a Traitor went 1" in summary
    # Dead players and unrevealed roles never appear in the record.
    assert "Name02:" not in summary
