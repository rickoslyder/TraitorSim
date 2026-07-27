"""MCP tools for TraitorSim game actions.

These tools provide structured interfaces for player agents to interact with the game,
replacing fragile regex-based extraction with reliable tool calls.
"""

import json
from typing import Dict, Any

from ..core.enums import GamePhase

MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH = 500
MAX_PRIVATE_RECRUITMENT_REASONING_LENGTH = 500


def _tool_error(message: str) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": f"Error: {message}"}],
        "isError": True,
    }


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
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return _tool_error("Public statement text must be non-empty")
    text = text.strip()
    if len(text) > MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH:
        return _tool_error(
            f"Public statement text must be at most {MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH} characters"
        )

    subject_id = args.get("subject_player_id")
    subject = game_state.get_player(subject_id) if isinstance(subject_id, str) else None
    if subject is None or not subject.alive:
        return _tool_error("Statement subject must be a living contestant")

    response_ids = args.get("responds_to_statement_ids", [])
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
            "reasoning": str - Brief explanation of your vote (1-2 sentences)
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
    if len(reasoning) > MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH:
        return _tool_error(
            f"Vote reasoning must be at most {MAX_PUBLIC_ROUNDTABLE_TEXT_LENGTH} characters"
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
    if round_id not in {"ordinary", "runoff"}:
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

    # Validate target is Faithful
    faithful_ids = [p.id for p in game_state.alive_faithful]

    if victim_id not in faithful_ids:
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Error: {victim_id} is not a valid murder target. Must be an alive Faithful: {faithful_ids}",
                }
            ],
            "isError": True,
        }

    allowed_target_ids = context.get("allowed_murder_target_ids")
    if allowed_target_ids is not None and victim_id not in allowed_target_ids:
        allowed = sorted(allowed_target_ids)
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

    # Validate score range
    new_score = float(new_score)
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

    # Only show role if banished/murdered
    if not player.alive:
        info["role"] = player.role.value
    else:
        info["role"] = "Unknown (alive)"

    return {"content": [{"type": "text", "text": json.dumps(info, indent=2)}]}


# Tool metadata for SDK registration
TOOL_DEFINITIONS = {
    "decide_recruitment": {
        "function": decide_recruitment,
        "description": "Privately accept or decline the active recruitment offer",
        "parameters": {
            "type": "object",
            "properties": {
                "directive_id": {"type": "string"},
                "mode": {
                    "type": "string",
                    "enum": ["standard", "sole_traitor_ultimatum"],
                },
                "decision": {"type": "boolean"},
                "reasoning": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["directive_id", "mode", "decision", "reasoning"],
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
                },
            },
            "required": [
                "stage",
                "subject_player_id",
                "text",
                "responds_to_statement_ids",
            ],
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
                    "description": "Brief explanation of your vote (1-2 sentences)",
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
