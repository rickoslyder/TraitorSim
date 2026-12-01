"""MCP tools for TraitorSim game actions.

These tools provide structured interfaces for player agents to interact with the game,
replacing fragile regex-based extraction with reliable tool calls.
"""

import json
from typing import Any, Dict, Optional

from ..core.deliberation import (
    BALLOT_WORD_LIMIT,
    find_tool_internals,
    turn_word_limit,
    word_count,
)
from ..core.enums import GamePhase
from ..core.game_state import (
    FinaleActionAuthority,
    FinaleActionKind,
    FinaleActionSubround,
)
from ..events.replay import (
    PUBLIC_STATEMENT_TEXT_MAX_LENGTH,
    is_valid_public_statement_text,
)

MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH = PUBLIC_STATEMENT_TEXT_MAX_LENGTH
# Ballot reasons are one or two spoken sentences; they keep the old cap.
MAX_VOTE_REASONING_LENGTH = 500
MAX_PRIVATE_RECRUITMENT_REASONING_LENGTH = 500


def _tool_error(message: str) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": f"Error: {message}"}],
        "isError": True,
    }


def _finale_reject(context: Dict[str, Any], message: str) -> Dict[str, Any]:
    """Poison and consume any host/advisory capability on a failed call."""
    if isinstance(context, dict):
        state = context.get("game_state")
        finale = getattr(state, "finale", None)
        if finale is not None:
            finale.active_action_authority = None
        context.pop("active_finale_action", None)
        context.pop("finale_action_result", None)
        context["finale_action_invalid"] = True
    return _tool_error(message)


def _validate_finale_caller(context: Dict[str, Any], kind: FinaleActionKind) -> Any:
    """Match the host capability, then independently derive its legal shape."""
    if not isinstance(context, dict):
        return None
    state = context.get("game_state")
    player = context.get("player")
    advisory = context.get("active_finale_action")
    finale = getattr(state, "finale", None)
    authority = getattr(finale, "active_action_authority", None)
    if (
        state is None
        or player is None
        or not isinstance(advisory, dict)
        or not isinstance(authority, FinaleActionAuthority)
        or advisory != authority.to_context_dict()
        or "finale_action_result" in context
        or context.get("finale_action_invalid") is True
    ):
        return None
    roster_ids = getattr(finale, "initial_roster_ids", None)
    if (
        not isinstance(roster_ids, list)
        or roster_ids != sorted(set(roster_ids))
        or not roster_ids
    ):
        return None
    all_living_ids = sorted(item.id for item in state.alive_players)
    living_ids = sorted(item for item in all_living_ids if item in roster_ids)
    if living_ids != all_living_ids:
        return None
    if (
        getattr(state.phase, "value", state.phase) != "final_firepit"
        or getattr(getattr(finale, "status", None), "value", None) != "active"
        or authority.day != state.day
        or authority.finale_round != getattr(finale, "round_number", None)
        or authority.kind is not kind
        or context.get("player_id") != player.id
        or authority.eligible_voter_id != player.id
        or state.get_player(player.id) is not player
        or not player.alive
        or authority.action_id
        != FinaleActionAuthority.stable_id(
            authority.day,
            authority.finale_round,
            authority.kind,
            authority.subround,
            authority.eligible_voter_id,
        )
    ):
        return None
    if kind is FinaleActionKind.DECISION:
        if (
            authority.subround is not FinaleActionSubround.DECISION
            or authority.allowed_options != ("end", "banish")
            or authority.allowed_target_ids
        ):
            return None
    elif authority.subround is FinaleActionSubround.INITIAL:
        expected_targets = tuple(item for item in living_ids if item != player.id)
        if (
            authority.allowed_options
            or authority.allowed_target_ids != expected_targets
        ):
            return None
    elif authority.subround is FinaleActionSubround.RUNOFF:
        initial_rounds = [
            record
            for record in finale.banishment_rounds
            if isinstance(record, dict)
            and record.get("day") == state.day
            and record.get("finale_round") == finale.round_number
            and record.get("subround") == "initial"
        ]
        if len(initial_rounds) != 1:
            return None
        leaders = initial_rounds[0].get("highest_tied_ids")
        if (
            not isinstance(leaders, list)
            or len(leaders) < 2
            or leaders != sorted(set(leaders))
            or any(item not in living_ids for item in leaders)
        ):
            return None
        expected_voters = sorted(set(living_ids).difference(leaders))
        if (
            player.id not in expected_voters
            or authority.allowed_options
            or authority.allowed_target_ids != tuple(leaders)
        ):
            return None
    else:
        return None
    return authority


def submit_finale_decision(
    args: Dict[str, Any], context: Dict[str, Any]
) -> Dict[str, Any]:
    """Record exactly one End/Banish action matching current finale authority."""
    active = _validate_finale_caller(context, FinaleActionKind.DECISION)
    if active is None or not isinstance(args, dict):
        return _finale_reject(context, "No matching active finale decision")
    if args.get("finale_round") != active.finale_round:
        return _finale_reject(context, "Finale round is stale or forged")
    decision = args.get("decision")
    if active.allowed_options != ("end", "banish") or decision not in {
        "end",
        "banish",
    }:
        return _finale_reject(context, "Decision must be exactly end or banish")
    explanation = args.get("explanation")
    if (
        not isinstance(explanation, str)
        or not explanation.strip()
        or len(explanation.strip()) > 500
    ):
        return _finale_reject(context, "Public explanation must be 1-500 characters")
    if (
        "finale_action_result" in context
        or context.get("finale_action_invalid") is True
    ):
        return _finale_reject(context, "Finale action is duplicate or invalidated")
    context["finale_action_result"] = {
        "finale_round": args["finale_round"],
        "decision": decision,
        "explanation": explanation.strip(),
    }
    context.pop("active_finale_action", None)
    context["game_state"].finale.active_action_authority = None
    return {"content": [{"type": "text", "text": "Finale decision recorded."}]}


def cast_finale_banishment_vote(
    args: Dict[str, Any], context: Dict[str, Any]
) -> Dict[str, Any]:
    """Record one strictly scoped private final-firepit ballot."""
    active = _validate_finale_caller(context, FinaleActionKind.BANISHMENT)
    if active is None or not isinstance(args, dict):
        return _finale_reject(context, "No matching active finale ballot")
    if (args.get("finale_round"), args.get("subround")) != (
        active.finale_round,
        active.subround.value,
    ):
        return _finale_reject(context, "Finale ballot round is stale or forged")
    allowed = active.allowed_target_ids
    target = args.get("target_player_id")
    state_target = context["game_state"].get_player(target)
    if (
        target not in allowed
        or target == context.get("player_id")
        or state_target is None
        or not state_target.alive
    ):
        return _finale_reject(context, "Finale ballot target is not eligible")
    explanation = args.get("explanation")
    if (
        not isinstance(explanation, str)
        or not explanation.strip()
        or len(explanation.strip()) > 500
    ):
        return _finale_reject(context, "Public explanation must be 1-500 characters")
    if (
        "finale_action_result" in context
        or context.get("finale_action_invalid") is True
    ):
        return _finale_reject(context, "Finale action is duplicate or invalidated")
    context["finale_action_result"] = {
        "finale_round": args["finale_round"],
        "subround": args["subround"],
        "target_player_id": target,
        "explanation": explanation.strip(),
    }
    context.pop("active_finale_action", None)
    context["game_state"].finale.active_action_authority = None
    return {"content": [{"type": "text", "text": "Finale ballot recorded."}]}


def choose_seer_target(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Record one target advisory only when it exactly matches host authority."""

    def reject(message: str) -> Dict[str, Any]:
        # Any invalid/repeated call during an interaction poisons the advisory.
        # A later valid-looking call cannot repair it.
        if isinstance(context, dict) and isinstance(
            context.get("active_seer_directive"), dict
        ):
            context.pop("seer_target_result", None)
            context["seer_action_invalid"] = True
        return _tool_error(message)

    if not isinstance(args, dict) or not isinstance(context, dict):
        return _tool_error("Malformed Seer action")
    state = context.get("game_state")
    player = context.get("player")
    caller_id = context.get("player_id")
    active = context.get("active_seer_directive")
    if state is None or player is None or not isinstance(active, dict):
        return _tool_error("No active Seer interaction")
    if getattr(state.phase, "value", state.phase) != "round_table":
        return reject("Seer interaction is not at the post-banishment boundary")

    directive_id = args.get("directive_id")
    if directive_id != active.get("directive_id"):
        return reject("Seer directive ID is stale or incorrect")
    matching = [
        directive
        for directive in getattr(state, "seer_directives", [])
        if getattr(directive, "directive_id", None) == directive_id
    ]
    if len(matching) != 1:
        return reject("Exactly one authoritative Seer directive is required")
    directive = matching[0]
    holder_id = directive.candidate_id
    status = getattr(getattr(directive, "status", None), "value", None)
    if (
        directive.day != state.day
        or status != "candidate_selected"
        or not isinstance(holder_id, str)
        or directive.selected_target_id is not None
        or directive.private_reveal_result is not None
    ):
        return reject("Authoritative Seer directive is not eligible")

    expected_allowed = sorted(
        candidate.id for candidate in state.alive_players if candidate.id != holder_id
    )
    expected_active = {
        "directive_id": directive.directive_id,
        "day": directive.day,
        "holder_id": holder_id,
        "allowed_target_ids": expected_allowed,
    }
    if active != expected_active:
        return reject("Active Seer context does not match host authority")
    if (
        caller_id != holder_id
        or player.id != caller_id
        or state.get_player(caller_id) is not player
        or not player.alive
        or not player.has_seer
        or state.seer_holder != player.name
    ):
        return reject("Only the vested authoritative holder may act")
    allowed = active.get("allowed_target_ids")
    if allowed != expected_allowed or not allowed:
        return reject("Seer target authority is malformed")

    target_id = args.get("target_player_id")
    target = state.get_player(target_id) if isinstance(target_id, str) else None
    if (
        target is None
        or not target.alive
        or target_id == caller_id
        or target_id not in allowed
    ):
        return reject("Seer target must be another eligible living contestant")
    if "seer_target_result" in context:
        return reject("Seer action has already been submitted")
    if context.get("seer_action_invalid") is True:
        return reject("Seer action was invalidated")
    context["seer_target_result"] = {
        "directive_id": directive.directive_id,
        "holder_id": holder_id,
        "target_player_id": target_id,
    }
    return {"content": [{"type": "text", "text": "Private Seer target recorded."}]}


def decide_recruitment(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Record one private advisory response to an active recruitment offer."""
    if not isinstance(args, dict) or not isinstance(context, dict):
        return _tool_error("Malformed recruitment action")
    player_id = context.get("player_id")
    player = context.get("player")
    game_state = context.get("game_state")
    offer = context.get("active_recruitment_offer")
    if player is None or game_state is None or not isinstance(offer, dict):
        return _tool_error("No active recruitment offer")
    phase = getattr(game_state.phase, "value", game_state.phase)
    if phase != "turret":
        return _tool_error("No active recruitment night phase")
    if offer.get("night") != game_state.day:
        return _tool_error("Recruitment offer is not for the current night")
    if player.id != player_id or player_id != offer.get("target_player_id"):
        return _tool_error("Only the authoritative offer target may decide")
    if game_state.get_player(player_id) is not player:
        return _tool_error("Recruitment caller does not match authoritative state")
    if not player.alive or getattr(player.role, "value", player.role) != "faithful":
        return _tool_error("Recruitment target must be a living Faithful")
    directive_id = args.get("directive_id")
    mode = args.get("mode")
    if directive_id != offer.get("directive_id"):
        return _tool_error("Directive ID does not match the active offer")
    if mode != offer.get("mode") or mode not in {
        "standard",
        "sole_traitor_ultimatum",
        "early_recruit_chooses_murder",
        "duel",
        "accomplice_trial",
    }:
        return _tool_error("Recruitment mode does not match the active offer")
    decision = args.get("decision")
    if not isinstance(decision, bool):
        return _tool_error("Recruitment decision must be a boolean")
    reasoning = args.get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip():
        return _tool_error("Recruitment reasoning must be non-empty")
    reasoning = reasoning.strip()
    if len(reasoning) > MAX_PRIVATE_RECRUITMENT_REASONING_LENGTH:
        return _tool_error("Recruitment reasoning must be at most 500 characters")
    if "recruitment_decision_result" in context:
        return _tool_error("Recruitment decision has already been recorded")
    context["recruitment_decision_result"] = {
        "directive_id": directive_id,
        "mode": mode,
        "decision": decision,
        "reasoning": reasoning,
    }
    return {"content": [{"type": "text", "text": "Private decision recorded."}]}


def decide_pardon(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Record the holder's single advisory answer to the active pardon offer.

    The offer in ``active_pardon_offer`` must match ``GameState.pardon_record``
    (granted, today, this holder, this banished candidate). The engine applies
    the answer; this tool never mutates the record. Any invalid or repeated call
    poisons the advisory so the banishment stands.
    """

    def reject(message: str) -> Dict[str, Any]:
        if isinstance(context, dict) and isinstance(
            context.get("active_pardon_offer"), dict
        ):
            context.pop("pardon_decision_result", None)
            context["pardon_action_invalid"] = True
        return _tool_error(message)

    if not isinstance(args, dict) or not isinstance(context, dict):
        return _tool_error("Malformed pardon action")
    offer = context.get("active_pardon_offer")
    player = context.get("player")
    player_id = context.get("player_id")
    state = context.get("game_state")
    if not isinstance(offer, dict) or player is None or state is None:
        return _tool_error("No active pardon offer")
    if "pardon_decision_result" in context or context.get("pardon_action_invalid"):
        return reject("Pardon decision has already been submitted")
    phase = getattr(state.phase, "value", state.phase)
    if phase != GamePhase.ROUNDTABLE.value:
        return reject("No active Round Table")
    record = getattr(state, "pardon_record", None)
    if (
        not isinstance(record, dict)
        or record.get("status") != "granted"
        or record.get("day") != state.day
        or offer.get("day") != state.day
        or record.get("banished_candidate_id") != offer.get("banished_player_id")
    ):
        return reject("Pardon offer does not match authoritative state")
    if (
        player.id != player_id
        or player_id != record.get("holder_id")
        or state.get_player(player_id) is not player
        or not player.alive
    ):
        return reject("Only the living pardon holder may decide")
    if isinstance(args.get("day"), bool) or args.get("day") != offer["day"]:
        return reject("Day does not match the active pardon offer")
    if args.get("banished_player_id") != offer["banished_player_id"]:
        return reject("Player does not match the active pardon offer")
    decision = args.get("decision")
    if not isinstance(decision, bool):
        return reject("Pardon decision must be a boolean")
    reasoning = args.get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip():
        return reject("Pardon reasoning must be non-empty")
    reasoning = reasoning.strip()
    if len(reasoning) > MAX_PRIVATE_RECRUITMENT_REASONING_LENGTH:
        return reject("Pardon reasoning must be at most 500 characters")
    context["pardon_decision_result"] = {
        "day": offer["day"],
        "banished_player_id": offer["banished_player_id"],
        "decision": decision,
        "reasoning": reasoning,
    }
    return {"content": [{"type": "text", "text": "Private pardon decision recorded."}]}


# Context flag: the caller's public text was already rejected once for
# quoting tool internals. The engine clears it with each request.
PUBLIC_INTERNALS_REJECTED = "public_internals_rejected"


# Set when public text has already been refused once for its length.
PUBLIC_LENGTH_REJECTED = "public_length_rejected"


MAX_SHIELD_TELL = 3


def decide_shield_disclosure(
    args: Dict[str, Any], context: Dict[str, Any]
) -> Dict[str, Any]:
    """Record the holder's single answer on what to do with a private Shield.

    The engine places the offer in ``active_shield_offer`` and applies the
    answer; any invalid or repeated call poisons it so the Shield stays secret.
    """

    def reject(message: str) -> Dict[str, Any]:
        if isinstance(context, dict) and isinstance(
            context.get("active_shield_offer"), dict
        ):
            context.pop("shield_disclosure_result", None)
            context["shield_disclosure_invalid"] = True
        return _tool_error(message)

    if not isinstance(args, dict) or not isinstance(context, dict):
        return _tool_error("Malformed Shield disclosure")
    offer = context.get("active_shield_offer")
    player = context.get("player")
    player_id = context.get("player_id")
    state = context.get("game_state")
    if not isinstance(offer, dict) or player is None or state is None:
        return _tool_error("No active Shield decision")
    if "shield_disclosure_result" in context or context.get(
        "shield_disclosure_invalid"
    ):
        return reject("Shield decision has already been submitted")
    grant = next(
        (
            g
            for g in getattr(state, "shield_grants", [])
            if g.grant_id == offer.get("grant_id")
        ),
        None,
    )
    if (
        grant is None
        or grant.holder_id != player_id
        or getattr(grant.status, "value", None) != "pending"
        or getattr(grant.visibility, "value", None) != "private"
        or player.id != player_id
        or not player.alive
    ):
        return reject("Only the holder of a secret Shield may decide")
    if args.get("grant_id") != offer.get("grant_id"):
        return reject("Shield does not match the active decision")
    mode = args.get("mode")
    if mode not in {"keep_secret", "tell", "announce"}:
        return reject("mode must be keep_secret, tell or announce")
    told = args.get("told_player_ids", [])
    if not isinstance(told, list) or not all(isinstance(t, str) for t in told):
        return reject("told_player_ids must be a list of player IDs")
    if mode == "tell":
        if not told or len(told) > MAX_SHIELD_TELL or len(set(told)) != len(told):
            return reject(f"Tell between 1 and {MAX_SHIELD_TELL} different players")
        for target in told:
            other = state.get_player(target)
            if other is None or not other.alive or target == player_id:
                return reject("You can only tell other living players")
    elif told:
        return reject("told_player_ids is only used with mode tell")
    reasoning = args.get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip():
        return reject("Shield reasoning must be non-empty")
    reasoning = reasoning.strip()
    if len(reasoning) > MAX_PRIVATE_RECRUITMENT_REASONING_LENGTH:
        return reject("Shield reasoning must be at most 500 characters")
    context["shield_disclosure_result"] = {
        "grant_id": offer["grant_id"],
        "mode": mode,
        "told_player_ids": list(told) if mode == "tell" else [],
        "reasoning": reasoning,
    }
    return {"content": [{"type": "text", "text": "Shield decision recorded."}]}


def _reject_over_length_once(
    text: str, limit: int, context: Dict[str, Any], what: str
) -> Optional[Dict[str, Any]]:
    """Refuse public text over ``limit`` words once; accept the retry as is."""
    words = word_count(text)
    if words <= limit or context.get(PUBLIC_LENGTH_REJECTED):
        return None
    context[PUBLIC_LENGTH_REJECTED] = True
    return _tool_error(
        f"That {what} is {words} words; at the table it would be about "
        f"{limit} at most. Call the tool again with the same choice, said "
        "the way a contestant would say it out loud, shorter."
    )


def _reject_tool_internals_once(
    text: str, context: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Return one tool error for public text that quotes tool internals.

    The first offending submission is refused with an explanation so the model
    rewrites it; a second is accepted and the engine strips what remains.
    """
    issues = find_tool_internals(text)
    if not issues or context.get(PUBLIC_INTERNALS_REJECTED):
        return None
    context[PUBLIC_INTERNALS_REJECTED] = True
    labels = {
        "statement_id": "statement IDs or sequence numbers (e.g. 003)",
        "suspicion_score": "suspicion or trust scores (e.g. 0.55)",
    }
    return _tool_error(
        "Public words must not quote tool internals: "
        + ", ".join(labels.get(i, i) for i in issues)
        + ". Call the tool again with the same choice, speaking as a person: "
        "refer to earlier remarks by who said what."
    )


def make_public_roundtable_statement(
    args: Dict[str, Any], context: Dict[str, Any]
) -> Dict[str, Any]:
    """Submit one structured statement during the active public deliberation.

    The engine owns the active stage and transcript.  The caller can only submit
    a statement matching that context; this action fails closed at all other
    times.
    """
    player_id = context.get("player_id")
    player = context.get("player")
    game_state = context.get("game_state")
    active_stage = context.get("active_roundtable_stage")
    transcript = context.get("public_roundtable_transcript")

    if not player_id or player is None or game_state is None:
        return _tool_error("Player or game state not available")
    phase = getattr(game_state.phase, "value", game_state.phase)
    if phase != "round_table" or active_stage not in {"accusation", "defence"}:
        return _tool_error("No active Round Table public deliberation")
    if not isinstance(transcript, list):
        return _tool_error("No authoritative public transcript is active")
    if player.id != player_id or not player.alive:
        return _tool_error("Speaker identity is not eligible")

    stage = args.get("stage")
    if stage != active_stage:
        return _tool_error(f"Statement must match the active {active_stage} stage")
    raw_text = args.get("text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        return _tool_error("Public statement text must be non-empty")
    text = raw_text.strip()
    if len(text) > MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH:
        return _tool_error(
            f"Public statement text must be at most {MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH} characters"
        )
    # Fail closed on C0 controls / DEL so producers never emit non-canonical text.
    if not is_valid_public_statement_text(
        text, max_length=MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH
    ):
        return _tool_error(
            "Public statement text must not contain control characters"
        )

    subject_id = args.get("subject_player_id")
    subject = game_state.get_player(subject_id) if isinstance(subject_id, str) else None
    if subject is None or not subject.alive:
        return _tool_error("Statement subject must be a living contestant")

    response_ids = args.get("responds_to_statement_ids", [])
    if isinstance(response_ids, str):
        # Tolerate one level of JSON encoding ("[]", '["s1"]'); the decoded
        # value must still be a list of strings and passes the same checks.
        try:
            response_ids = json.loads(response_ids)
        except ValueError:
            pass
    if not isinstance(response_ids, list) or not all(
        isinstance(statement_id, str) for statement_id in response_ids
    ):
        return _tool_error("Response references must be a list of statement IDs")

    if active_stage == "accusation":
        if subject_id == player_id:
            return _tool_error("An accusation must identify another living contestant")
        if response_ids:
            return _tool_error(
                "An accusation cannot contain defence response references"
            )
    else:
        if subject_id != player_id:
            return _tool_error(
                "A defence must identify the defending speaker as subject"
            )
        required_ids = context.get("required_response_statement_ids")
        if not isinstance(required_ids, list) or not required_ids:
            return _tool_error("No accusations are active for this defence")
        matching_ids = {
            statement.get("statement_id")
            for statement in transcript
            if statement.get("stage") == "accusation"
            and statement.get("subject_id") == player_id
        }
        if set(response_ids) != set(required_ids) or not set(response_ids).issubset(
            matching_ids
        ):
            return _tool_error(
                "Defence must reference all active accusations against the speaker"
            )

    rejected = _reject_tool_internals_once(text, context)
    if rejected is not None:
        return rejected
    budget = context.get("statement_word_budget")
    if isinstance(budget, int) and budget > 0:
        rejected = _reject_over_length_once(
            text, turn_word_limit(budget), context, active_stage
        )
        if rejected is not None:
            return rejected

    context["roundtable_statement_result"] = {
        "subject_player_id": subject_id,
        "text": text,
        "responds_to_statement_ids": list(response_ids),
    }
    return {
        "content": [
            {
                "type": "text",
                "text": f"Public {active_stage} recorded for {subject.name}.",
            }
        ]
    }


def get_game_state(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Get current game information (day, phase, alive players, prize pot).

    Tool for agents to query the current state of the game.

    Args:
        args: Empty dict (no parameters needed)
        context: Game context containing game_state

    Returns:
        Tool result with game state JSON
    """
    game_state = context.get("game_state")

    if not game_state:
        return {
            "content": [{"type": "text", "text": "Error: Game state not available"}],
            "isError": True,
        }

    state_info = {
        "day": game_state.day,
        "phase": (
            game_state.phase.value
            if hasattr(game_state.phase, "value")
            else str(game_state.phase)
        ),
        "alive_players": [
            {"id": p.id, "name": p.name} for p in game_state.alive_players
        ],
        "prize_pot": float(game_state.prize_pot),
        "last_murder_victim": game_state.last_murder_victim,
        "recent_banishments": (
            game_state.banished_players[-3:] if game_state.banished_players else []
        ),
        "public_shield_grants": game_state.public_shield_grants(),
        "published_ballot_rounds": game_state.ballot_round_history,
        "finale": {
            "status": game_state.finale.status.value,
            "entry_day": game_state.finale.entry_day,
            "initial_roster_ids": list(game_state.finale.initial_roster_ids),
            "round_number": game_state.finale.round_number,
            "decision_rounds": game_state.finale.decision_rounds,
            "banishment_rounds": game_state.finale.banishment_rounds,
            "banished_player_ids": game_state.finale.banished_player_ids,
            "terminal_condition": game_state.finale.terminal_condition,
            "winner": (
                game_state.finale.winner.value
                if game_state.finale.winner is not None
                else None
            ),
            "unresolved_reason": game_state.finale.unresolved_reason,
        },
        "private_knowledge": game_state.private_knowledge_for(
            context.get("player_id", "")
        ),
    }

    return {"content": [{"type": "text", "text": json.dumps(state_info, indent=2)}]}


def get_my_suspicions(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Read your current suspicion scores for all other players.

    Tool for agents to query their trust matrix scores.

    Args:
        args: Empty dict (no parameters needed)
        context: Game context containing player_id, game_state

    Returns:
        Tool result with suspicion scores JSON
    """
    player_id = context.get("player_id")
    game_state = context.get("game_state")

    if not player_id or not game_state:
        return {
            "content": [
                {"type": "text", "text": "Error: Player ID or game state not available"}
            ],
            "isError": True,
        }

    suspicions = {}
    for other_player in game_state.alive_players:
        if other_player.id != player_id:
            score = game_state.trust_matrix.get_suspicion(player_id, other_player.id)
            suspicions[other_player.id] = {
                "name": other_player.name,
                "suspicion": float(score),
                "alive": other_player.alive,
            }

    return {"content": [{"type": "text", "text": json.dumps(suspicions, indent=2)}]}


def cast_vote(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Submit your vote to banish a player at Round Table.

    This is the primary decision-making tool for Round Table voting.

    Args:
        args: {
            "target_player_id": str - ID of player to vote for (e.g., 'player_03')
            "reasoning": str - What you say aloud with your vote: name, one reason (1-2 short sentences)
        }
        context: Game context containing player_id, game_state

    Returns:
        Tool result confirming vote or error
    """
    target_id = args.get("target_player_id")
    reasoning = args.get("reasoning")

    player_id = context.get("player_id")
    game_state = context.get("game_state")

    if not target_id:
        return {
            "content": [
                {"type": "text", "text": "Error: target_player_id is required"}
            ],
            "isError": True,
        }

    if not isinstance(reasoning, str) or not reasoning.strip():
        return _tool_error("Vote reasoning must be non-empty public text")
    reasoning = reasoning.strip()
    if len(reasoning) > MAX_VOTE_REASONING_LENGTH:
        return _tool_error(
            f"Vote reasoning must be at most {MAX_VOTE_REASONING_LENGTH} characters"
        )

    if not player_id or not game_state:
        return {
            "content": [
                {"type": "text", "text": "Error: Player ID or game state not available"}
            ],
            "isError": True,
        }

    caller = game_state.get_player(player_id)
    context_player = context.get("player")
    ballot = context.get("active_ballot_round")
    if (
        caller is None
        or context_player is not caller
        or not caller.alive
        or game_state.phase != GamePhase.ROUNDTABLE
    ):
        return _tool_error("Vote caller is not an authoritative eligible contestant")
    if not isinstance(ballot, dict):
        return _tool_error("No authoritative ballot round is active")
    round_id = ballot.get("round_id")
    if round_id not in {"ordinary", "runoff", "dagger"}:
        return _tool_error("Active ballot round ID is invalid")
    if ballot.get("eligible") is not True:
        return _tool_error("Caller is not eligible in the active ballot round")
    allowed = ballot.get("allowed_target_ids")
    if not isinstance(allowed, list) or not all(
        isinstance(pid, str) for pid in allowed
    ):
        return _tool_error("Active ballot target authority is malformed")
    if "vote_result" in context:
        # A second action invalidates the advisory so the engine supplies exactly
        # one deterministic fallback ballot for this otherwise eligible voter.
        context.pop("vote_result", None)
        context["ballot_action_invalid"] = True
        return _tool_error("A ballot has already been submitted in this round")
    if context.get("ballot_action_invalid") is True:
        return _tool_error("The ballot action was invalidated for this round")

    # The engine-injected set is authoritative; alive/self checks remain explicit.
    valid_targets = sorted(set(allowed))
    target = game_state.get_player(target_id) if isinstance(target_id, str) else None

    if (
        target is None
        or not target.alive
        or target_id == player_id
        or target_id not in valid_targets
    ):
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Error: {target_id} is not a valid vote target. Must be one of: {valid_targets}",
                }
            ],
            "isError": True,
        }

    rejected = _reject_tool_internals_once(reasoning, context)
    if rejected is not None:
        return rejected
    rejected = _reject_over_length_once(
        reasoning, BALLOT_WORD_LIMIT, context, "vote explanation"
    )
    if rejected is not None:
        return rejected

    # Store vote in context (will be collected by game engine)
    context["vote_result"] = {
        "target": target_id,
        "reasoning": reasoning,
        "round_id": round_id,
    }

    target_player = game_state.get_player(target_id)
    target_name = target_player.name if target_player else target_id

    return {
        "content": [
            {
                "type": "text",
                "text": f"Vote recorded: {target_name} ({target_id}). Reasoning: {reasoning}",
            }
        ]
    }


def choose_murder_victim(
    args: Dict[str, Any], context: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Choose which Faithful to murder tonight (Traitors only).

    This tool is only available to Traitor players during the Turret phase.

    Args:
        args: {
            "victim_player_id": str - ID of Faithful player to murder
            "reasoning": str - Strategic reasoning for this choice
        }
        context: Game context containing player, game_state

    Returns:
        Tool result confirming murder choice or error
    """
    victim_id = args.get("victim_player_id")
    reasoning = args.get("reasoning", "No reasoning provided")

    player = context.get("player")
    game_state = context.get("game_state")

    if not victim_id:
        return {
            "content": [
                {"type": "text", "text": "Error: victim_player_id is required"}
            ],
            "isError": True,
        }

    if not player or not game_state:
        return {
            "content": [
                {"type": "text", "text": "Error: Player or game state not available"}
            ],
            "isError": True,
        }

    # Verify caller is a traitor
    if player.role.value != "traitor":
        return {
            "content": [
                {"type": "text", "text": "Error: Only Traitors can use this tool."}
            ],
            "isError": True,
        }

    faithful_ids = [p.id for p in game_state.alive_faithful]
    allowed_target_ids = context.get("allowed_murder_target_ids")
    concealed = set(getattr(game_state, "concealed_traitor_ids", []) or [])

    # The active allowed set is checked first, and error text only ever echoes
    # it: the alive-Faithful list would expose a concealed Secret Traitor to
    # the regular Traitors by subtraction.
    if allowed_target_ids is not None:
        allowed = sorted(allowed_target_ids)
        if victim_id not in allowed_target_ids or victim_id not in faithful_ids:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            f"Error: {victim_id} is outside the active allowed-target set. "
                            f"Must be one of: {allowed}"
                        ),
                    }
                ],
                "isError": True,
            }
    elif (concealed and player.id not in concealed) or player.id in (
        getattr(game_state, "unmet_recruit_ids", None) or []
    ):
        # Every murder while she is concealed (or while an IE recruit has not
        # met the team) runs with an allowed set; without one, refuse
        # uniformly so probing cannot tell a hidden Traitor from a Faithful.
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Error: {victim_id} is not a valid murder target. No murder is open to you now.",
                }
            ],
            "isError": True,
        }
    elif victim_id not in faithful_ids:
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Error: {victim_id} is not a valid murder target. Must be an alive Faithful: {faithful_ids}",
                }
            ],
            "isError": True,
        }

    # Store murder choice in context
    context["murder_choice"] = {"victim": victim_id, "reasoning": reasoning}

    victim_player = game_state.get_player(victim_id)
    victim_name = victim_player.name if victim_player else victim_id

    return {
        "content": [
            {
                "type": "text",
                "text": f"Murder target selected: {victim_name} ({victim_id}). Reasoning: {reasoning}",
            }
        ]
    }


def update_suspicion(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Update your suspicion score for another player.

    Tool for agents to maintain their trust matrix with structured reasoning.

    Args:
        args: {
            "player_id": str - ID of player to update suspicion for
            "new_score": float - New suspicion score (0.0=trust, 1.0=certain traitor)
            "reason": str - Why you updated this score
        }
        context: Game context containing player_id (observer), game_state, memory_manager

    Returns:
        Tool result confirming update
    """
    suspect_id = args.get("player_id")
    new_score = args.get("new_score")
    reason = args.get("reason", "No reason provided")

    observer_id = context.get("player_id")
    game_state = context.get("game_state")
    memory_manager = context.get("memory_manager")

    if suspect_id is None or new_score is None:
        return {
            "content": [
                {"type": "text", "text": "Error: player_id and new_score are required"}
            ],
            "isError": True,
        }

    if not observer_id or not game_state:
        return {
            "content": [
                {
                    "type": "text",
                    "text": "Error: Observer ID or game state not available",
                }
            ],
            "isError": True,
        }

    # Validate score type and range
    if isinstance(new_score, bool):
        new_score = None
    try:
        new_score = float(new_score)
    except (TypeError, ValueError):
        return _tool_error("new_score must be a number between 0.0 and 1.0")
    if not (0.0 <= new_score <= 1.0):
        return {
            "content": [
                {"type": "text", "text": "Error: new_score must be between 0.0 and 1.0"}
            ],
            "isError": True,
        }

    # Get current score
    old_score = game_state.trust_matrix.get_suspicion(observer_id, suspect_id)
    delta = new_score - old_score

    # Update trust matrix
    game_state.trust_matrix.update_suspicion(observer_id, suspect_id, delta)

    # Update memory file if available
    suspect = game_state.get_player(suspect_id)
    if memory_manager and suspect:
        memory_manager.update_suspicion(suspect_id, suspect.name, new_score, reason)

    suspect_name = suspect.name if suspect else suspect_id

    return {
        "content": [
            {
                "type": "text",
                "text": f"Updated suspicion of {suspect_name}: {old_score:.2f} → {new_score:.2f}. Reason: {reason}",
            }
        ]
    }


def get_player_info(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Query stats and publicly known information about a player.

    Tool for agents to learn about other players (role only revealed if dead).

    Args:
        args: {
            "player_id": str - ID of player to query
        }
        context: Game context containing game_state

    Returns:
        Tool result with player information JSON
    """
    target_id = args.get("player_id")
    game_state = context.get("game_state")

    if not target_id:
        return {
            "content": [{"type": "text", "text": "Error: player_id is required"}],
            "isError": True,
        }

    if not game_state:
        return {
            "content": [{"type": "text", "text": "Error: Game state not available"}],
            "isError": True,
        }

    player = game_state.get_player(target_id)

    if not player:
        return {
            "content": [
                {"type": "text", "text": f"Error: Player {target_id} not found."}
            ],
            "isError": True,
        }

    # Build info (don't reveal role unless dead)
    info = {
        "id": player.id,
        "name": player.name,
        "alive": player.alive,
        "stats": {
            "intellect": float(player.stats.get("intellect", 0.5)),
            "dexterity": float(player.stats.get("dexterity", 0.5)),
            "social_influence": float(player.stats.get("social_influence", 0.5)),
        },
    }

    # Dead roles are visible only through explicit public reveal authority.
    if not player.alive and player.id in game_state.publicly_revealed_role_ids:
        info["role"] = player.role.value
    elif player.alive:
        info["role"] = "Unknown (alive)"
    else:
        info["role"] = "Unknown"

    return {"content": [{"type": "text", "text": json.dumps(info, indent=2)}]}


# Tool metadata for SDK registration
TOOL_DEFINITIONS = {
    "submit_finale_decision": {
        "function": submit_finale_decision,
        "description": "Submit the active final-firepit End/Banish decision",
        "parameters": {
            "type": "object",
            "properties": {
                "finale_round": {"type": "integer"},
                "decision": {"type": "string", "enum": ["end", "banish"]},
                "explanation": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["finale_round", "decision", "explanation"],
        },
    },
    "cast_finale_banishment_vote": {
        "function": cast_finale_banishment_vote,
        "description": "Submit the active final-firepit banishment ballot",
        "parameters": {
            "type": "object",
            "properties": {
                "finale_round": {"type": "integer"},
                "subround": {"type": "string", "enum": ["initial", "runoff"]},
                "target_player_id": {"type": "string"},
                "explanation": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["finale_round", "subround", "target_player_id", "explanation"],
        },
    },
    "choose_seer_target": {
        "function": choose_seer_target,
        "description": "Privately select the eligible target for the active Seer use",
        "parameters": {
            "type": "object",
            "properties": {
                "directive_id": {"type": "string"},
                "target_player_id": {"type": "string"},
            },
            "required": ["directive_id", "target_player_id"],
        },
    },
    "decide_recruitment": {
        "function": decide_recruitment,
        "description": "Privately accept or decline the active recruitment offer",
        "parameters": {
            "type": "object",
            "properties": {
                "directive_id": {"type": "string"},
                "mode": {
                    "type": "string",
                    "enum": [
                        "standard",
                        "sole_traitor_ultimatum",
                        "early_recruit_chooses_murder",
                        "duel",
                        "accomplice_trial",
                    ],
                },
                "decision": {"type": "boolean"},
                "reasoning": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["directive_id", "mode", "decision", "reasoning"],
        },
    },
    "decide_pardon": {
        "function": decide_pardon,
        "description": "Privately use or decline your pardon on today's banishment",
        "parameters": {
            "type": "object",
            "properties": {
                "day": {"type": "integer"},
                "banished_player_id": {"type": "string"},
                "decision": {"type": "boolean"},
                "reasoning": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["day", "banished_player_id", "decision", "reasoning"],
        },
    },
    "decide_shield_disclosure": {
        "function": decide_shield_disclosure,
        "description": "Decide whether to keep your secret Shield quiet, tell a few players, or announce it",
        "parameters": {
            "type": "object",
            "properties": {
                "grant_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["keep_secret", "tell", "announce"]},
                "told_player_ids": {"type": "array", "items": {"type": "string"}},
                "reasoning": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["grant_id", "mode", "reasoning"],
        },
    },
    "make_public_roundtable_statement": {
        "function": make_public_roundtable_statement,
        "description": "Make the requested public Round Table accusation or defence",
        "parameters": {
            "type": "object",
            "properties": {
                "stage": {"type": "string", "enum": ["accusation", "defence"]},
                "subject_player_id": {"type": "string"},
                "text": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH,
                },
                "responds_to_statement_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": (
                        "Defence only: every accusation statement ID being answered. "
                        "Omit or pass [] for an accusation."
                    ),
                },
            },
            "required": ["stage", "subject_player_id", "text"],
        },
    },
    "get_game_state": {
        "function": get_game_state,
        "description": "Get current game information (day, phase, alive players, prize pot)",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "get_my_suspicions": {
        "function": get_my_suspicions,
        "description": "Read your current suspicion scores for all other players",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "cast_vote": {
        "function": cast_vote,
        "description": "Submit your vote to banish a player at Round Table",
        "parameters": {
            "type": "object",
            "properties": {
                "target_player_id": {
                    "type": "string",
                    "description": "ID of player to vote for (e.g., 'player_03')",
                },
                "reasoning": {
                    "type": "string",
                    "description": "What you say aloud with your vote: the name and one reason, 1-2 short sentences",
                },
            },
            "required": ["target_player_id", "reasoning"],
        },
    },
    "choose_murder_victim": {
        "function": choose_murder_victim,
        "description": "Choose which Faithful to murder tonight (Traitors only)",
        "parameters": {
            "type": "object",
            "properties": {
                "victim_player_id": {
                    "type": "string",
                    "description": "ID of Faithful player to murder",
                },
                "reasoning": {
                    "type": "string",
                    "description": "Strategic reasoning for this choice",
                },
            },
            "required": ["victim_player_id", "reasoning"],
        },
    },
    "update_suspicion": {
        "function": update_suspicion,
        "description": "Update your suspicion score for another player",
        "parameters": {
            "type": "object",
            "properties": {
                "player_id": {
                    "type": "string",
                    "description": "ID of player to update suspicion for",
                },
                "new_score": {
                    "type": "number",
                    "minimum": 0.0,
                    "maximum": 1.0,
                    "description": "New suspicion score (0.0=trust, 1.0=certain traitor)",
                },
                "reason": {
                    "type": "string",
                    "description": "Why you updated this score",
                },
            },
            "required": ["player_id", "new_score", "reason"],
        },
    },
    "get_player_info": {
        "function": get_player_info,
        "description": "Query stats and publicly known information about a player",
        "parameters": {
            "type": "object",
            "properties": {
                "player_id": {"type": "string", "description": "ID of player to query"}
            },
            "required": ["player_id"],
        },
    },
}
