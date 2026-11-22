"""P4b: Ireland S2 night-one recruit who picks the murder, and the dagger second tie.

Deterministic scripted-engine tests; no provider is ever called. Mechanic
sources: traitorsim-research/season-rules-2026-11/ie-s02.yaml. Details the
YAML is silent on are ``inferred`` detail claims in the ie_s2 profile.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter

import pytest

from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import (
    FinaleStatus,
    GameState,
    Player,
    RecruitmentMode,
    RecruitmentStatus,
    ShieldGrantRequest,
    ShieldVisibility,
    TrustMatrix,
)
from src.traitorsim.core.ruleset_profiles import compute_fidelity
from src.traitorsim.core.rulesets import list_rulesets, load_profile, resolve_ruleset
from src.traitorsim.events import EventBus
from src.traitorsim.events.replay import capture_knowledge_snapshot, project_knowledge
from src.traitorsim.mcp.game_tools import cast_vote, get_game_state

EARLY = RecruitmentMode.EARLY_RECRUIT_CHOOSES_MURDER.value
INFERRED_DETAILS = {
    "recruitment.modes:early_recruit_shortlist_size",
    "recruitment.modes:early_recruit_decline",
    "recruitment.modes:early_recruit_invalid_choice_fallback",
    "banishment.tie_second:dagger_holder_pool",
    "banishment.tie_second:dagger_holder_draw",
    "banishment.tie_second:dagger_decision",
}


class QuietGM:
    async def announce_game_start_async(self, *a, **k):
        return "start"

    async def describe_mission_async(self, *a, **k):
        return "mission"

    async def announce_mission_result_async(self, *a, **k):
        return "result"

    async def announce_murder_async(self, *a, **k):
        return "murdered"

    async def announce_banishment_async(self, *a, **k):
        return "banished"

    async def announce_finale_async(self, *a, **k):
        return "finale"


class ScriptedAgent:
    """Records every call; answers from per-kind scripts or a policy."""

    def __init__(self, player, *, murder=(), recruit=None, votes=(), vote_policy=None):
        self.player = player
        self.tool_context = {}
        self.murder = list(murder)
        self.recruit = recruit
        self.votes = list(votes)
        self.vote_policy = vote_policy
        self.murder_calls = []
        self.vote_calls = []
        self.last_murder_reasoning = ""

    async def choose_murder_victim_async(self, allowed_target_ids=None, prior_proposals=None):
        self.murder_calls.append(
            {"allowed": list(allowed_target_ids or []), "prior": list(prior_proposals or [])}
        )
        if self.murder:
            choice = self.murder.pop(0)
        else:
            choice = sorted(allowed_target_ids)[0] if allowed_target_ids else None
        self.last_murder_reasoning = f"{self.player.id} private murder reasoning"
        return choice

    async def decide_recruitment_async(self, mode, directive_id, night):
        if self.recruit is None:
            return None
        return {
            "directive_id": directive_id,
            "mode": mode,
            "decision": self.recruit,
            "reasoning": "private recruitment reasoning",
        }

    async def cast_vote_async(self):
        ballot = dict(self.tool_context["active_ballot_round"])
        self.vote_calls.append(ballot)
        if self.votes:
            target = self.votes.pop(0)
        elif self.vote_policy is not None:
            target = self.vote_policy(self.player.id, ballot)
        else:
            return None
        self.tool_context["vote_result"] = {
            "target": target,
            "reasoning": f"{self.player.id} public reason",
            "round_id": ballot["round_id"],
        }
        return target

    async def make_public_roundtable_statement_async(self, *a, **k):
        return None

    async def reflect_on_day_async(self, events):
        return None

    async def decide_finale_end_banish_async(self, finale_round, allowed_options):
        return {"decision": "end", "explanation": "End."}

    async def cast_finale_banishment_vote_async(self, *a, **k):
        return None


def _state(count=8, traitors=3, day=1):
    state = GameState(day=day)
    state.players = [
        Player(id=f"p{i:02d}", name=f"P{i:02d}", role=Role.TRAITOR if i < traitors else Role.FAITHFUL)
        for i in range(count)
    ]
    state.trust_matrix = TrustMatrix([p.id for p in state.players])
    return state


def _engine(state, ruleset_id="ie_s2", scripts=None, **config):
    if ruleset_id == "uk_s3":
        engine = GameEngineAsync(GameConfig(enable_event_log=False, voice_mode="disabled", **config))
    else:
        engine = GameEngineAsync(
            GameConfig.from_ruleset(ruleset_id, enable_event_log=False, voice_mode="disabled", **config)
        )
    engine.game_state = state
    engine.gm = QuietGM()
    scripts = scripts or {}
    engine.player_agents = {
        p.id: ScriptedAgent(p, **scripts.get(p.id, {})) for p in state.players if p.alive
    }
    return engine


async def _night_one(engine, target="p03"):
    engine.game_state.phase = GamePhase.TURRET
    engine.schedule_recruitment_directive(night=1, mode=EARLY, target_player_id=target)
    await engine._run_turret_phase_async()


# --- registry, profile and listing --------------------------------------------


def test_ie_s2_runs_approximate_with_inferred_details_as_gaps() -> None:
    active = resolve_ruleset("ie_s2")
    assert active.early_recruit_enabled is True
    assert active.tie_second == "dagger_chest"
    assert active.fidelity_label == "approximate"
    fidelity = load_profile("ie_s2")["fidelity"]
    gaps = {g["parameter"]: g["reason"] for g in fidelity["gaps"]}
    for detail in INFERRED_DETAILS:
        assert gaps[detail] == "confidence inferred"
    # The sourced mechanics themselves are rules; only their silent details are gaps.
    assert {"recruitment.modes", "banishment.tie_second"} <= set(fidelity["rules"])
    assert not any(reason == "unsupported by engine" for reason in gaps.values())


def test_detail_claims_never_count_as_rules_and_need_a_registered_parent() -> None:
    from importlib import resources

    profile = json.loads(
        resources.files("src.traitorsim.rulesets").joinpath("ie_s2.json").read_text(encoding="utf-8")
    )
    for claim in profile["provenance"]:
        if claim["claim"] == "banishment.tie_second:dagger_holder_pool":
            claim["confidence"] = "official"
    fidelity = compute_fidelity(profile)
    gap_names = {g["parameter"] for g in fidelity["gaps"]}
    assert "banishment.tie_second:dagger_holder_pool" not in gap_names
    assert not any(":" in rule for rule in fidelity["rules"])
    from src.traitorsim.core.rulesets import RulesetError, validate_ruleset

    profile["provenance"].append(
        {"claim": "banishment.not_a_param:x", "source_url": "https://e.org/x", "confidence": "inferred"}
    )
    with pytest.raises(RulesetError, match="unregistered parameter"):
        validate_ruleset(profile)


def test_other_profiles_reasons_are_unchanged() -> None:
    suffix = ": registered vocabulary that the engine cannot execute"
    expected = {
        "uk_s3": [],
        "uk_celebrity_s2": ["unsupported value 'duel' for mechanics.recruitment.modes[2]" + suffix],
        "uk_s4": [
            "unsupported value 'shortlist' for mechanics.murder.mode" + suffix,
            "unsupported value 'shortlist_only' for mechanics.murder.pool" + suffix,
            "unsupported value 'secret_traitor' for mechanics.twists.enabled[0]" + suffix,
        ],
        "us_s5_new_blood": [
            "unsupported value 'traitor_banish_bonus' for mechanics.prize.adjustments[0]" + suffix,
            "unsupported value 'accomplice_trial' for mechanics.recruitment.modes[2]" + suffix,
            "unsupported value 'last_banishment_before_endgame' for "
            "mechanics.banishment.role_reveal_stops_at" + suffix,
            "unsupported value 'pardon' for mechanics.banishment.override" + suffix,
        ],
        "ie_s2": [],
    }
    listed = {e["id"]: e for e in list_rulesets()}
    assert {k: v["reasons"] for k, v in listed.items()} == expected
    assert listed["ie_s2"]["status"] == "runnable"
    assert listed["ie_s2"]["fidelity"] == "approximate"


# --- early recruit chooses the murder ------------------------------------------


@pytest.mark.asyncio
async def test_recruit_alone_picks_the_murder_from_the_originals_shortlist() -> None:
    state = _state()
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p05"]},
            "p01": {"murder": ["p06"]},
            "p02": {"murder": ["p07"]},
            "p03": {"recruit": True, "murder": ["p06"]},
        },
    )
    await _night_one(engine)

    recruit = state.get_player("p03")
    assert recruit.role is Role.TRAITOR and recruit.was_recruited
    assert not state.get_player("p06").alive
    assert state.pending_murder_reveal_player_id == "p06"
    decision = state.murder_decision_history[-1]
    assert decision["shortlist_ids"] == ["p05", "p06", "p07"]
    assert decision["chooser_id"] == "p03"
    assert decision["living_traitor_proposer_ids"] == ["p00", "p01", "p02"]
    assert decision["resolution_method"] == "early_recruit_choice_from_shortlist"
    history = state.recruitment_history[-1]
    assert history["night_path"] == "early_recruit_chooses_murder"
    assert history["murder_resolution"] is decision
    assert state.recruitment_directives[0].status is RecruitmentStatus.RESOLVED
    # Recruit was handed only the shortlist, never who proposed what.
    agents = engine.player_agents
    assert agents["p03"].murder_calls == [{"allowed": ["p05", "p06", "p07"], "prior": []}]
    # Each original nominates a distinct legal Faithful (recruit already excluded).
    assert agents["p00"].murder_calls[0]["allowed"] == ["p04", "p05", "p06", "p07"]
    assert agents["p01"].murder_calls[0]["allowed"] == ["p04", "p06", "p07"]
    assert agents["p02"].murder_calls[0]["allowed"] == ["p04", "p07"]
    for pid in ("p04", "p05", "p07"):
        assert agents[pid].murder_calls == []
    # Exactly one murder that night.
    assert [p.id for p in state.players if not p.alive] == ["p06"]


@pytest.mark.parametrize(
    "bad_choice",
    ["p04", "p00", "p03", "ghost", None],  # not shortlisted, a Traitor, self, unknown, none
)
@pytest.mark.asyncio
async def test_recruit_choice_outside_the_shortlist_is_replaced_by_a_shortlist_fallback(
    bad_choice,
) -> None:
    state = _state()
    state.get_player("p07").stats["social_influence"] = 0.9
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p05"]},
            "p01": {"murder": ["p06"]},
            "p02": {"murder": ["p07"]},
            "p03": {"recruit": True, "murder": [bad_choice]},
        },
    )
    await _night_one(engine)
    decision = state.murder_decision_history[-1]
    assert decision["chooser_choice"]["status"] in {"invalid", "missing"}
    assert decision["resolution_method"].startswith("early_recruit_invalid_fallback")
    assert decision["selected_target_id"] == "p07"  # highest influence on the shortlist
    assert not state.get_player("p07").alive
    if bad_choice in {"p04", "p00", "p03"}:
        assert state.get_player(bad_choice).alive


@pytest.mark.asyncio
async def test_invalid_original_nomination_is_replaced_by_a_legal_distinct_name() -> None:
    state = _state()
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p01"]},  # a Traitor: illegal -> fallback p04
            "p01": {"murder": ["p03"]},  # the recruit, now a Traitor -> fallback p05
            "p02": {"murder": ["p05"]},  # already shortlisted: duplicates are illegal
            "p03": {"recruit": True, "murder": ["p06"]},
        },
    )
    await _night_one(engine)
    decision = state.murder_decision_history[-1]
    assert [p["status"] for p in decision["proposals"]] == ["invalid", "invalid", "invalid"]
    shortlist = decision["shortlist_ids"]
    assert shortlist == ["p04", "p05", "p06"]
    assert all(state.get_player(pid).role is Role.FAITHFUL for pid in shortlist)
    assert decision["selected_target_id"] == "p06"
    assert not state.get_player("p06").alive


@pytest.mark.asyncio
async def test_shield_on_the_recruits_choice_blocks_the_murder() -> None:
    state = _state()
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p05"]},
            "p01": {"murder": ["p06"]},
            "p02": {"murder": ["p07"]},
            "p03": {"recruit": True, "murder": ["p06"]},
        },
    )
    state.apply_shield_grants(
        [ShieldGrantRequest("p06", 1, ShieldVisibility.PRIVATE)],
        awarded_day=1,
        maximum_holders=23,
    )
    await _night_one(engine)
    assert all(p.alive for p in state.players)
    assert state.pending_murder_reveal_player_id is None
    assert state.murder_decision_history[-1]["shield_resolution"]


@pytest.mark.asyncio
async def test_declined_early_offer_keeps_faithful_and_originals_murder_normally() -> None:
    state = _state()
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p05"]},
            "p01": {"murder": ["p05"]},
            "p02": {"murder": ["p06"]},
            "p03": {"recruit": False},
        },
    )
    await _night_one(engine)
    assert state.get_player("p03").role is Role.FAITHFUL
    assert not state.get_player("p05").alive
    history = state.recruitment_history[-1]
    assert history["night_path"] == "early_recruit_declined_ordinary_murder"
    assert engine.player_agents["p03"].murder_calls == []


def test_early_offer_is_night_one_only_and_needs_the_ruleset_mode() -> None:
    ie = _engine(_state(day=1))
    with pytest.raises(ValueError, match="night-one"):
        ie.schedule_recruitment_directive(night=2, mode=EARLY, target_player_id="p03")
    with pytest.raises(ValueError, match="must be Faithful"):
        ie.schedule_recruitment_directive(night=1, mode=EARLY, target_player_id="p00")
    uk = _engine(_state(day=1), ruleset_id="uk_s3")
    with pytest.raises(ValueError, match="not enabled by the active ruleset"):
        uk.schedule_recruitment_directive(night=1, mode=EARLY, target_player_id="p03")
    assert uk.game_state.recruitment_directives == []


@pytest.mark.asyncio
async def test_early_directive_on_a_later_night_is_rejected_at_runtime() -> None:
    state = _state(day=1)
    engine = _engine(state)
    directive = engine.schedule_recruitment_directive(night=1, mode=EARLY, target_player_id="p03")
    # Forge the stored directive onto night 2 (bypassing scheduling validation).
    directive.night = 2
    directive.directive_id = f"recruitment-night-002-{EARLY}-p03"
    state.day = 2
    state.phase = GamePhase.TURRET
    with pytest.raises(ValueError, match="night one"):
        await engine._run_turret_phase_async()
    assert directive.status is RecruitmentStatus.REJECTED
    assert state.get_player("p03").role is Role.FAITHFUL
    assert all(p.alive for p in state.players)


@pytest.mark.asyncio
async def test_recruits_choice_never_reaches_faithful_views() -> None:
    state = _state()
    engine = _engine(
        state,
        scripts={
            "p00": {"murder": ["p05"]},
            "p01": {"murder": ["p06"]},
            "p02": {"murder": ["p07"]},
            "p03": {"recruit": True, "murder": ["p06"]},
        },
    )
    await _night_one(engine)
    state.phase = GamePhase.BREAKFAST
    await engine._run_breakfast_phase_async()
    assert "p06" in state.publicly_revealed_role_ids  # breakfast publication intact

    secrets = ("shortlist", "chooser", "private murder reasoning", "private recruitment")
    for viewer in ("p04", "p05", "p07"):  # living Faithfuls
        text = get_game_state({}, {"game_state": state, "player_id": viewer})["content"][0]["text"]
        payload = json.loads(text)
        assert payload["private_knowledge"]["own_role"]["role"] == "faithful"
        assert "living_traitor_teammates" not in payload["private_knowledge"]
        for secret in secrets:
            assert secret not in text
        view = project_knowledge(capture_knowledge_snapshot(state), mode="contestant", viewer_id=viewer)
        roles = {item["id"]: item["role_visible"] for item in view["roster"]}
        assert roles["p03"] is None  # the recruit stays hidden
        assert "living_traitor_team" not in view
        assert engine.player_agents[viewer].murder_calls == []
        assert not {"allowed_murder_target_ids", "prior_murder_proposals"} & set(
            engine.player_agents[viewer].tool_context
        )
    public = project_knowledge(capture_knowledge_snapshot(state), mode="public")
    assert {i["id"]: i["role_visible"] for i in public["roster"]}["p03"] is None
    # The recruit and originals do share the team view.
    team = project_knowledge(capture_knowledge_snapshot(state), mode="traitor_team", viewer_id="p00")
    assert team["living_traitor_team"] == ["p00", "p01", "p02", "p03"]
    recruitment_events = [e for e in state.events if e["type"] == "RECRUITMENT"]
    assert [e["data"] for e in recruitment_events] == [{"visibility": "public_safe"}]


# --- dagger second tie ---------------------------------------------------------


def _tie_engine(ruleset_id="ie_s2", *, votes):
    state = _state(count=6, traitors=1, day=5)
    state.phase = GamePhase.ROUNDTABLE
    engine = _engine(state, ruleset_id=ruleset_id, scripts={pid: {"votes": v} for pid, v in votes.items()})
    return engine


# Ordinary 2-2 tie between p04/p05 (p02, p03 split), runoff 2-2 again among
# p00..p03, dagger to the drawn holder.
TIE_VOTES = {
    "p00": ["p04", "p04"],
    "p01": ["p05", "p05"],
    "p02": ["p04", "p04"],
    "p03": ["p05", "p05"],
    "p04": ["p05"],
    "p05": ["p04"],
}


async def _resolve(engine):
    ballots = await engine._collect_votes_parallel_async(round_type="ordinary")
    return await engine._resolve_vote_tie_async(Counter(ballots.values()), ballots)


@pytest.mark.asyncio
async def test_dagger_holder_is_a_non_tied_player_and_decides_among_the_tied() -> None:
    engine = _tie_engine(votes={k: list(v) for k, v in TIE_VOTES.items()})
    state = engine.game_state
    probe = await _resolve(_tie_engine(votes={k: list(v) for k, v in TIE_VOTES.items()}))
    holder = probe[2]["draw"]["selected_id"]
    choice = "p05"
    for pid, agent in engine.player_agents.items():
        agent.votes = list(TIE_VOTES[pid]) + ([choice] if pid == holder else [])

    banished, final_votes, info = await _resolve(engine)
    assert info["resolution_type"] == "dagger_chest_holder_decides"
    assert info["random_resolution"] is False  # nobody was drawn for banishment
    draw = info["draw"]
    assert draw["candidate_order"] == ["p00", "p01", "p02", "p03"]
    assert draw["selected_id"] == holder in draw["candidate_order"]
    assert banished == choice
    rounds = [r for r in state.ballot_round_history if r["day"] == 5]
    assert [r["round_type"] for r in rounds] == ["ordinary", "runoff", "dagger"]
    dagger = rounds[-1]
    assert dagger["eligible_voter_ids"] == [holder]
    assert dagger["eligible_target_ids"] == ["p04", "p05"]
    assert dagger["ballots"] == [{"voter_id": holder, "target_id": choice}]
    # The tied players never receive a dagger ballot.
    for pid in ("p04", "p05"):
        assert all(call["round_id"] != "dagger" for call in engine.player_agents[pid].vote_calls)
    # Reproducible draw evidence (SHA-256 over the recorded canonical input).
    canonical = {
        "purpose": "dagger_chest_holder",
        "ruleset_id": "ie_s2",
        "ruleset_version": resolve_ruleset("ie_s2").version,
        "day": 5,
        "initial_ballots": [[b["voter_id"], b["target_id"]] for b in rounds[0]["ballots"]],
        "runoff_ballots": [[b["voter_id"], b["target_id"]] for b in rounds[1]["ballots"]],
        "still_tied_ids": ["p04", "p05"],
        "holder_pool": ["p00", "p01", "p02", "p03"],
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()
    assert draw["digest"] == digest
    assert draw["selected_index"] == int(digest, 16) % 4


@pytest.mark.parametrize("bad", ["p00", "p01", "p02", "p03", "ghost", None])
@pytest.mark.asyncio
async def test_dagger_choice_outside_the_tied_set_gets_an_eligible_fallback(bad) -> None:
    engine = _tie_engine(votes={k: list(v) for k, v in TIE_VOTES.items()})
    for pid, agent in engine.player_agents.items():
        agent.votes = list(TIE_VOTES[pid]) + [bad]
    banished, _, info = await _resolve(engine)
    assert banished in {"p04", "p05"}
    assert banished == "p04"  # documented fallback: first eligible tied ID
    holder = info["draw"]["selected_id"]
    dagger = engine.game_state.ballot_round_history[-1]
    assert dagger["ballots"] == [{"voter_id": holder, "target_id": "p04"}]
    assert "fallback" in dagger["public_explanations"][0]["explanation"]


@pytest.mark.asyncio
async def test_dagger_targets_only_players_still_tied_after_the_runoff() -> None:
    state = _state(count=7, traitors=1, day=5)
    state.phase = GamePhase.ROUNDTABLE
    # Ordinary three-way tie p04/p05/p06 (2 each). Runoff voters p00..p03
    # split p04/p05 2-2, so p06 drops out before the dagger.
    # Ordinary: p04 <- p00, p06; p05 <- p01, p04; p06 <- p02, p05; p00 <- p03.
    # Runoff (p00..p03 vote): p04 2, p05 2, p06 0.
    votes = {
        "p00": ["p04", "p04"], "p01": ["p05", "p05"], "p02": ["p06", "p04"],
        "p03": ["p00", "p05"], "p04": ["p05"], "p05": ["p06"], "p06": ["p04"],
    }
    engine = _engine(state, scripts={k: {"votes": v} for k, v in votes.items()})
    for agent in engine.player_agents.values():
        agent.votes.append("p06")  # the holder tries the eliminated-from-tie p06
    banished, _, info = await _resolve(engine)
    assert info["initial_tied_ids"] == ["p04", "p05", "p06"]
    assert info["runoff_still_tied_ids"] == ["p04", "p05"]
    assert info["draw"]["candidate_order"] == ["p00", "p01", "p02", "p03"]
    assert banished in {"p04", "p05"}
    assert engine.game_state.ballot_round_history[-1]["eligible_target_ids"] == ["p04", "p05"]


@pytest.mark.asyncio
async def test_runoff_with_a_unique_leader_uses_no_dagger() -> None:
    votes = {k: list(v) for k, v in TIE_VOTES.items()}
    votes["p03"] = ["p05", "p04"]  # runoff 3-1 for p04
    engine = _tie_engine(votes=votes)
    banished, _, info = await _resolve(engine)
    assert banished == "p04"
    assert info["resolution_type"] == "unique_runoff_leader"
    assert "draw" not in info
    assert [r["round_type"] for r in engine.game_state.ballot_round_history] == ["ordinary", "runoff"]


def test_mcp_dagger_ballot_admits_only_the_tied_targets() -> None:
    state = _state(count=6, traitors=1, day=5)
    state.phase = GamePhase.ROUNDTABLE
    holder = state.get_player("p01")
    context = {
        "player": holder,
        "player_id": "p01",
        "game_state": state,
        "active_ballot_round": {
            "round_id": "dagger",
            "eligible": True,
            "allowed_target_ids": ["p04", "p05"],
        },
    }
    bad = cast_vote({"target_player_id": "p02", "reasoning": "x"}, context)
    assert bad["isError"] is True and "vote_result" not in context
    ok = cast_vote({"target_player_id": "p05", "reasoning": "Dagger."}, context)
    assert "isError" not in ok
    assert context["vote_result"] == {"target": "p05", "reasoning": "Dagger.", "round_id": "dagger"}


@pytest.mark.asyncio
async def test_uk_s3_second_deadlock_still_uses_the_deterministic_draw() -> None:
    engine = _tie_engine("uk_s3", votes={k: list(v) for k, v in TIE_VOTES.items()})
    banished, _, info = await _resolve(engine)
    assert info["resolution_type"] == "deterministic_recorded_random_draw"
    assert info["random_resolution"] is True
    assert info["draw"]["candidate_order"] == ["p04", "p05"]
    assert banished == info["draw"]["selected_id"]
    assert [r["round_type"] for r in engine.game_state.ballot_round_history] == ["ordinary", "runoff"]
    assert resolve_ruleset("uk_s3").tie_second == "random_among_tied"
    assert resolve_ruleset("uk_s3").early_recruit_enabled is False


# --- full scripted ie_s2 game ---------------------------------------------------


def _full_game_policy(engine):
    """Highest-ID target normally; at four alive, a 2-2 tie twice, then the dagger."""

    def policy(voter, ballot):
        alive = sorted(p.id for p in engine.game_state.alive_players)
        allowed = ballot["allowed_target_ids"]
        if len(alive) == 4:
            a, b, c, d = alive
            plan = {
                "ordinary": {a: c, b: d, c: d, d: c},
                "runoff": {a: c, b: d},
                "dagger": {a: d, b: d},
            }
            target = plan[ballot["round_id"]].get(voter)
            if target in allowed:
                return target
        return max(allowed)

    return policy


@pytest.mark.asyncio
async def test_full_scripted_ie_s2_game_recruits_night_one_and_enters_the_fire_at_three(
    tmp_path, monkeypatch
) -> None:
    import src.traitorsim.core.game_engine_async as engine_module

    def forbidden(*a, **k):
        raise AssertionError("no provider/agent backend may be created")

    monkeypatch.setattr(engine_module, "create_player_backend", forbidden)
    config = GameConfig.from_ruleset("ie_s2", voice_mode="disabled", max_days=20)
    bus = EventBus(session_id="ie_s2_p4b", base_dir=tmp_path)
    engine = GameEngineAsync(config, event_bus=bus)
    state = _state(count=23, traitors=3, day=1)
    engine.game_state = state
    engine.gm = QuietGM()
    policy = _full_game_policy(engine)
    engine.player_agents = {
        p.id: ScriptedAgent(p, vote_policy=policy, recruit=(p.id == "p03")) for p in state.players
    }
    engine.schedule_recruitment_directive(night=1, mode=EARLY, target_player_id="p03")

    result = await engine.run_game_async()

    # Night one: recruit plus murder, chosen by the recruit from the shortlist.
    night_one = state.murder_decision_history[0]
    assert night_one["day"] == 1 and night_one["chooser_id"] == "p03"
    assert night_one["selected_target_id"] in night_one["shortlist_ids"]
    assert len(night_one["shortlist_ids"]) == 3
    assert state.get_player("p03").was_recruited
    assert state.recruitment_history[0]["night_path"] == "early_recruit_chooses_murder"
    # A dagger second tie decided the last Round Table before the fire.
    dagger_rounds = [r for r in state.ballot_round_history if r["round_type"] == "dagger"]
    assert len(dagger_rounds) == 1
    assert dagger_rounds[0]["resolution"]["resolution_type"] == "dagger_chest_holder_decides"
    # Fire entered at exactly three.
    transition = state.no_murder_final_transition
    assert transition.target_roster == 3 and transition.target_match is True
    assert len(transition.surviving_roster_ids) == 3
    assert state.finale.initial_roster_ids == transition.surviving_roster_ids
    assert state.finale.status is FinaleStatus.ENDED
    assert state.finale.terminal_condition == "unanimous_end"
    assert result == "TRAITOR"
    assert state.prize_award["currency"] == "EUR"
    assert state.prize_award["recipient_role"] == "traitor"
    # EventBus validation accepted the dagger round and every murder reveal.
    records = bus.read_canonical()
    published = [
        r["public_payload"]["ballot_round"]["round_type"]
        for r in records
        if r["type"] == "ballot_round_published"
    ]
    assert "dagger" in published
    murdered = [r for r in records if r["type"] == "player_murdered"]
    assert len(murdered) == len(state.murdered_players)
    public_text = json.dumps([r["public_payload"] for r in records])
    for secret in ("shortlist", "chooser", "private murder reasoning", "private recruitment"):
        assert secret not in public_text
    assert any(r["type"] == "game_ended" for r in records)
