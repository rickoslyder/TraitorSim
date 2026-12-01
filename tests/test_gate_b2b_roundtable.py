"""Focused deterministic Gate B2b tests for public Round Table mechanics."""

import json
from unittest.mock import AsyncMock

import pytest

from src.traitorsim.agents.player_agent_sdk import PlayerAgentSDK
from src.traitorsim.core.deliberation import MAX_EXCHANGES
from src.traitorsim.core.config import GameConfig
from src.traitorsim.core.enums import GamePhase, Role
from src.traitorsim.core.game_engine_async import GameEngineAsync
from src.traitorsim.core.game_state import GameState, Player, TrustMatrix
from src.traitorsim.mcp.game_tools import make_public_roundtable_statement
from src.traitorsim.mcp.server import GameToolServer


class FakePublicAgent:
    def __init__(self, player, subjects=None, texts=None, votes=None, error_stages=()):
        self.player = player
        self.subjects = list(subjects or [])
        self.texts = list(texts or [])
        self.votes = list(votes or [])
        self.error_stages = set(error_stages)
        self.statement_calls = []
        self.vote_calls = []
        self.tool_context = {}

    async def make_public_roundtable_statement_async(
        self, stage, public_transcript, accusation_statement_ids=None
    ):
        self.statement_calls.append(
            {
                "stage": stage,
                "transcript": [dict(item) for item in public_transcript],
                "accusation_statement_ids": list(accusation_statement_ids or []),
            }
        )
        if stage in self.error_stages:
            raise RuntimeError("private fake failure must not become public")
        subject = self.subjects.pop(0) if self.subjects else self.player.id
        text = self.texts.pop(0) if self.texts else "A measured public observation."
        return {
            "subject_player_id": subject,
            "text": text,
            "responds_to_statement_ids": list(accusation_statement_ids or []),
        }

    async def cast_vote_async(self):
        self.vote_calls.append(
            [dict(item) for item in self.tool_context["public_roundtable_transcript"]]
        )
        target, reasoning = self.votes.pop(0)
        self.tool_context["vote_result"] = {"target": target, "reasoning": reasoning}
        return target

    async def reflect_on_day_async(self, _events):
        return None


def make_state() -> GameState:
    state = GameState(day=3, phase=GamePhase.SOCIAL)
    state.players = [
        Player(id="p03", name="Cy", role=Role.FAITHFUL),
        Player(id="p01", name="Ada", role=Role.TRAITOR),
        Player(id="dead", name="Drew", role=Role.FAITHFUL, alive=False),
        Player(id="p02", name="Ben", role=Role.FAITHFUL),
    ]
    state.trust_matrix = TrustMatrix([player.id for player in state.players])
    return state


def make_engine(state, agents):
    engine = GameEngineAsync(
        GameConfig(
            total_players=len(state.players),
            num_traitors=1,
            enable_event_log=False,
            voice_mode="disabled",
        )
    )
    engine.game_state = state
    # Seed 4 happens to give day 3 the speaking order p01, p02, p03, so these
    # transcript-shape tests keep readable expectations. The seeded order
    # itself is covered in tests/test_f1_play_quality.py.
    state.game_seed = 4
    engine.player_agents = {agent.player.id: agent for agent in agents}
    return engine


@pytest.mark.asyncio
async def test_public_accusation_then_distinct_defence_passes_are_stable_and_shared():
    state = make_state()
    agents = {
        "p01": FakePublicAgent(
            state.get_player("p01"), ["p02"], ["Ben's account changed."]
        ),
        "p02": FakePublicAgent(
            state.get_player("p02"),
            ["p03", "p02"],
            ["Cy was evasive.", "I answered consistently."],
        ),
        "p03": FakePublicAgent(
            state.get_player("p03"),
            ["p02", "p03"],
            ["I share Ada's concern.", "My answers are on the record."],
        ),
        "dead": FakePublicAgent(state.get_player("dead"), ["p01"]),
    }
    engine = make_engine(state, agents.values())

    transcript = await engine._run_public_deliberation_async()

    assert [
        call["stage"]
        for pid in ("p01", "p02", "p03")
        for call in agents[pid].statement_calls[:1]
    ] == [
        "accusation",
        "accusation",
        "accusation",
    ]
    assert [item["speaker_id"] for item in transcript[:3]] == ["p01", "p02", "p03"]
    assert [item["speaker_id"] for item in transcript[3:5]] == ["p02", "p03"]
    # Then seeded back-and-forth exchanges: accuser presses, accused answers.
    exchanges = transcript[5:]
    assert len(exchanges) % 2 == 0 and len(exchanges) <= 2 * MAX_EXCHANGES
    for press, reply in zip(exchanges[::2], exchanges[1::2]):
        assert press["stage"] == "accusation" and reply["stage"] == "defence"
        assert reply["speaker_id"] == press["subject_id"]
        assert reply["responds_to_statement_ids"] == [press["statement_id"]]
    assert agents["dead"].statement_calls == []
    assert agents["p01"].statement_calls[0]["transcript"] == []
    assert len(agents["p02"].statement_calls[0]["transcript"]) == 1
    assert len(agents["p03"].statement_calls[0]["transcript"]) == 2
    p02_accusations = [
        item["statement_id"] for item in transcript[:3] if item["subject_id"] == "p02"
    ]
    assert (
        agents["p02"].statement_calls[1]["accusation_statement_ids"] == p02_accusations
    )
    assert agents["p02"].statement_calls[1]["transcript"] == transcript[:3]
    assert agents["p03"].statement_calls[1]["transcript"] == transcript[:4]

    assert [item["sequence_index"] for item in transcript] == list(range(1, len(transcript) + 1))
    assert [item["statement_id"] for item in transcript[:5]] == [
        "roundtable-day-3-statement-001",
        "roundtable-day-3-statement-002",
        "roundtable-day-3-statement-003",
        "roundtable-day-3-statement-004",
        "roundtable-day-3-statement-005",
    ]
    assert transcript[3]["responds_to_statement_ids"] == p02_accusations
    assert set(transcript[0]) == {
        "statement_id",
        "day",
        "sequence_index",
        "stage",
        "speaker_id",
        "speaker_name",
        "subject_id",
        "subject_name",
        "text",
        "responds_to_statement_ids",
    }
    assert state.roundtable_statement_history == transcript


@pytest.mark.asyncio
async def test_ballots_wait_for_deliberation_and_receive_complete_transcript_and_cleanup():
    state = make_state()
    order = []
    agents = []
    for player in state.alive_players:
        agent = FakePublicAgent(player, ["p02" if player.id != "p02" else "p03"])
        agents.append(agent)
    engine = make_engine(state, agents)

    original_deliberation = engine._run_public_deliberation_async

    async def deliberation():
        order.append("deliberation-start")
        result = await original_deliberation()
        order.append("deliberation-complete")
        return result

    async def no_votes(_allowed_targets=None, **_kwargs):
        order.append("ballots")
        assert len(state.roundtable_statement_history) >= 5
        for agent in agents:
            assert (
                agent.tool_context["public_roundtable_transcript"]
                == state.roundtable_statement_history
            )
        return {}

    engine._run_public_deliberation_async = deliberation
    engine._collect_votes_parallel_async = no_votes

    await engine._run_roundtable_phase_async()

    assert order == ["deliberation-start", "deliberation-complete", "ballots"]
    for agent in agents:
        assert "public_roundtable_transcript" not in agent.tool_context
        assert "active_roundtable_stage" not in agent.tool_context


@pytest.mark.asyncio
async def test_invalid_or_error_statements_get_deterministic_role_neutral_fallbacks():
    state = make_state()
    state.trust_matrix.update_suspicion("p01", "p03", 0.4)
    agents = [
        FakePublicAgent(state.get_player("p01"), error_stages={"accusation"}),
        FakePublicAgent(state.get_player("p02"), ["not-alive-or-real"]),
        FakePublicAgent(state.get_player("p03"), ["p01"]),
    ]
    engine = make_engine(state, agents)

    transcript = await engine._run_public_deliberation_async()

    assert transcript[0]["subject_id"] == "p03"
    assert (
        transcript[0]["text"]
        == "I am concerned about Cy based on my observations so far."
    )
    assert transcript[1]["subject_id"] == "p01"
    public_json = json.dumps(transcript).lower()
    assert "private fake failure" not in public_json
    assert "role" not in public_json
    assert "teammate" not in public_json
    assert "murder" not in public_json


def active_tool_context(state, speaker_id="p01", stage="accusation", transcript=None):
    state.phase = GamePhase.ROUNDTABLE
    return {
        "player_id": speaker_id,
        "player": state.get_player(speaker_id),
        "game_state": state,
        "active_roundtable_stage": stage,
        "public_roundtable_transcript": list(transcript or []),
        "required_response_statement_ids": [],
    }


def assert_tool_error(result):
    assert result.get("isError") is True


def test_public_statement_action_is_registered_with_mcp_server():
    server = GameToolServer()
    assert "make_public_roundtable_statement" in server.get_tool_names()
    assert "decide_recruitment" in server.get_tool_names()
    assert "decide_pardon" in server.get_tool_names()
    assert len(server.get_tool_names()) == 13
    assert "choose_seer_target" in server.get_tool_names()


def test_public_statement_tool_fails_closed_and_validates_stage_subject_text_and_responses():
    state = make_state()
    context = {
        "player_id": "p01",
        "player": state.get_player("p01"),
        "game_state": state,
    }
    valid_accusation = {
        "stage": "accusation",
        "subject_player_id": "p02",
        "text": "I am concerned by Ben's changing account.",
        "responds_to_statement_ids": [],
    }

    assert_tool_error(make_public_roundtable_statement(valid_accusation, context))
    context = active_tool_context(state)
    wrong_speaker_context = active_tool_context(state)
    wrong_speaker_context["player"] = state.get_player("p02")
    assert_tool_error(
        make_public_roundtable_statement(valid_accusation, wrong_speaker_context)
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "stage": "defence"}, context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "subject_player_id": "p01"}, context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "subject_player_id": "dead"}, context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement({**valid_accusation, "text": "   "}, context)
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "text": "x" * 1201}, context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "text": "line\nbreak"}, context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "text": "has\ttab"}, context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_accusation, "text": "del\x7fchar"}, context
        )
    )

    accepted = make_public_roundtable_statement(valid_accusation, context)
    assert accepted.get("isError") is not True
    assert context["roundtable_statement_result"]["subject_player_id"] == "p02"

    accusation = {
        "statement_id": "roundtable-day-3-statement-001",
        "day": 3,
        "sequence_index": 1,
        "stage": "accusation",
        "speaker_id": "p02",
        "speaker_name": "Ben",
        "subject_id": "p01",
        "subject_name": "Ada",
        "text": "Ada's story changed.",
        "responds_to_statement_ids": [],
    }
    defence_context = active_tool_context(
        state, stage="defence", transcript=[accusation]
    )
    defence_context["required_response_statement_ids"] = [accusation["statement_id"]]
    valid_defence = {
        "stage": "defence",
        "subject_player_id": "p01",
        "text": "My account has been consistent.",
        "responds_to_statement_ids": [accusation["statement_id"]],
    }
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_defence, "subject_player_id": "p02"}, defence_context
        )
    )
    assert_tool_error(
        make_public_roundtable_statement(
            {**valid_defence, "responds_to_statement_ids": ["made-up"]}, defence_context
        )
    )
    assert (
        make_public_roundtable_statement(valid_defence, defence_context).get("isError")
        is not True
    )


@pytest.mark.asyncio
async def test_vote_reasons_are_public_final_ordered_and_legacy_history_stays_plain():
    state = make_state()
    agents = [
        FakePublicAgent(
            state.get_player("p03"), votes=[("p02", "Ben avoided the question.")]
        ),
        FakePublicAgent(
            state.get_player("p01"), votes=[("p02", "Ben's account changed.")]
        ),
        FakePublicAgent(
            state.get_player("p02"), votes=[("p01", "Ada led the accusation.")]
        ),
    ]
    engine = make_engine(state, agents)
    transcript = [{"statement_id": "public-1", "text": "Public debate"}]
    state.roundtable_statement_history = transcript
    for agent in agents:
        agent.tool_context["public_roundtable_transcript"] = transcript

    votes = await engine._collect_votes_parallel_async()
    engine._record_public_vote_explanations(votes, is_revote=False)

    assert [entry["voter_id"] for entry in state.vote_explanation_history] == [
        "p01",
        "p02",
        "p03",
    ]
    assert state.vote_explanation_history[0]["explanation"] == "Ben's account changed."
    assert all(agent.vote_calls == [transcript] for agent in agents)
    state.vote_history.append(votes.copy())
    assert all(set(record) == {"p01", "p02", "p03"} for record in state.vote_history)
    assert all(isinstance(target, str) for target in state.vote_history[0].values())


@pytest.mark.asyncio
async def test_fallback_vote_reason_is_explicit_role_neutral_and_revote_replaces_stale_reason():
    state = make_state()
    agents = [
        FakePublicAgent(
            state.get_player("p01"),
            votes=[("p02", "initial target"), ("p03", "changed after debate")],
        ),
        FakePublicAgent(
            state.get_player("p02"),
            votes=[("invalid", "secret stale reason"), ("p03", "final reason two")],
        ),
        FakePublicAgent(
            state.get_player("p03"),
            votes=[("p01", "initial three"), ("p01", "final reason three")],
        ),
    ]
    engine = make_engine(state, agents)
    for agent in agents:
        agent.tool_context["public_roundtable_transcript"] = []

    await engine._collect_votes_parallel_async()
    assert "fallback" in engine._latest_vote_explanations["p02"].lower()
    assert "secret stale reason" not in engine._latest_vote_explanations["p02"]
    revote = await engine._collect_votes_parallel_async({"p01", "p03"})
    engine._record_public_vote_explanations(revote, is_revote=True)

    assert [
        (entry["voter_id"], entry["target_id"])
        for entry in state.vote_explanation_history
    ] == [("p02", "p03")]
    assert state.vote_explanation_history[0]["explanation"] == "final reason two"
    assert all(entry["is_revote"] is True for entry in state.vote_explanation_history)
    assert "initial target" not in json.dumps(state.vote_explanation_history)
    assert len(agents[0].vote_calls) == len(agents[2].vote_calls) == 1


@pytest.mark.asyncio
async def test_agent_statement_and_vote_prompts_use_public_context_then_clear_ephemeral_state():
    state = make_state()
    agent = PlayerAgentSDK(state.get_player("p01"), state)
    prompts = []

    async def fake_query(prompt):
        prompts.append(prompt)
        if "Make your requested public Round Table" in prompt:
            agent.tool_context["roundtable_statement_result"] = {
                "subject_player_id": "p02",
                "text": "A public concern.",
                "responds_to_statement_ids": [],
            }
        else:
            agent.tool_context["vote_result"] = {
                "target": "p02",
                "reasoning": "Public reason",
            }
        return None

    agent._query_with_fallback = fake_query
    agent._emit_confessional = AsyncMock()
    transcript = [{"statement_id": "s1", "text": "Shared words"}]
    result = await agent.make_public_roundtable_statement_async(
        "accusation", transcript
    )
    assert result["text"] == "A public concern."
    assert "Shared words" in prompts[0]
    assert "active_roundtable_stage" not in agent.tool_context
    assert "public_roundtable_transcript" not in agent.tool_context

    agent.tool_context["public_roundtable_transcript"] = transcript
    published_rounds = [
        {
            "round_type": "ordinary",
            "ballots": [{"voter_id": "p02", "target_id": "p01"}],
            "tally": {"p01": 1},
            "public_explanations": [
                {"voter_id": "p02", "explanation": "Shared ballot reason"}
            ],
        }
    ]
    agent.tool_context["public_ballot_rounds"] = published_rounds
    agent._emit_confessional = AsyncMock()
    assert await agent.cast_vote_async() == "p02"
    assert "Shared words" in prompts[1]
    assert json.dumps(published_rounds, ensure_ascii=True) in prompts[1]


def test_host_export_json_serializes_public_histories_without_hidden_structured_fields():
    state = make_state()
    state.roundtable_statement_history = [
        {
            "statement_id": "roundtable-day-3-statement-001",
            "day": 3,
            "sequence_index": 1,
            "stage": "accusation",
            "speaker_id": "p01",
            "speaker_name": "Ada",
            "subject_id": "p02",
            "subject_name": "Ben",
            "text": "I am concerned about Ben.",
            "responds_to_statement_ids": [],
        }
    ]
    state.vote_explanation_history = [
        {
            "day": 3,
            "sequence_index": 1,
            "voter_id": "p01",
            "voter_name": "Ada",
            "target_id": "p02",
            "target_name": "Ben",
            "explanation": "Ben did not answer the concern.",
            "is_revote": False,
        }
    ]

    exported = state.to_export_dict()
    encoded = json.dumps(exported)
    assert (
        exported["roundtable_statement_history"] == state.roundtable_statement_history
    )
    assert exported["vote_explanation_history"] == state.vote_explanation_history
    public = json.dumps(
        {
            "statements": exported["roundtable_statement_history"],
            "votes": exported["vote_explanation_history"],
        }
    ).lower()
    assert all(
        term not in public
        for term in (
            "role",
            "teammate",
            "murder",
            "private_knowledge",
            "prompt",
            "provider",
        )
    )
    assert encoded


@pytest.mark.asyncio
async def test_full_ballot_reveal_logs_and_emits_final_public_explanations():
    state = make_state()
    agents = [
        FakePublicAgent(
            state.get_player("p01"),
            subjects=["p02", "p01"],
            texts=["Ben changed his account.", "My account is consistent."],
            votes=[("p02", "Ben did not resolve the inconsistency.")],
        ),
        FakePublicAgent(
            state.get_player("p02"),
            subjects=["p01", "p02"],
            texts=["Ada is directing the table.", "I answered the concern."],
            votes=[("p01", "Ada drove the accusation too strongly.")],
        ),
        FakePublicAgent(
            state.get_player("p03"),
            subjects=["p02"],
            texts=["Ben's explanation was unclear."],
            votes=[("p02", "Ben's public defence did not persuade me.")],
        ),
    ]
    engine = make_engine(state, agents)

    class FakeGM:
        async def announce_banishment_async(self, *_args, **_kwargs):
            return "Public banishment announcement"

    class CapturingLogger:
        def __init__(self):
            self.lines = []

        def info(self, text):
            self.lines.append(str(text))

        def warning(self, text):
            self.lines.append(str(text))

        def error(self, text):
            self.lines.append(str(text))

    events = []
    engine.gm = FakeGM()
    engine.logger = CapturingLogger()
    engine._emit_event = lambda event_type, payload=None: events.append(
        (event_type.value, payload or {})
    )

    await engine._run_roundtable_phase_async()

    vote_payload = next(
        payload for event, payload in events if event == "vote_completed"
    )
    reveals = vote_payload["public_vote_explanations"]
    assert [entry["voter_id"] for entry in reveals] == ["p01", "p02", "p03"]
    assert reveals == state.vote_explanation_history
    assert any(
        "Ada voted for Ben: Ben did not resolve the inconsistency." in line
        for line in engine.logger.lines
    )
    assert any(
        "Cy voted for Ben: Ben's public defence did not persuade me." in line
        for line in engine.logger.lines
    )
    assert state.vote_history == [{"p01": "p02", "p02": "p01", "p03": "p02"}]
