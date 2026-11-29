"""Plain-language briefs for private player decisions, built from the ruleset.

The seven-game review (docs/playtests/2026-11-haiku55-review.md) found that
recruitment targets were told only a mode string, and that the system prompt
stated a single Faithful goal, so accepting an offer read as betraying the
only goal the player had. These briefs tell the player what a decision does
and what each answer costs, using the shipped mechanics prose
(``world.mechanics_prose``) wherever a sentence exists, plus the engine's
own resolution paths (``GameEngineAsync._resolve_recruitment_directive_async``
and ``_offer_pardon_async``) where the profile has no sentence.

They present both answers neutrally. Nothing here sets an acceptance rate or
an outcome; the engine still validates and applies every answer. A brief goes
only to the player the decision belongs to (the offer target, the pardon
holder), so it may describe that player's own mode even where the season
brief keeps the mode host-only; it never names other players' roles.
"""

from __future__ import annotations

import functools
from typing import Any, List, Mapping, Optional, Sequence

from ..core.rulesets import resolve_ruleset
from .mechanics_prose import param_texts, recruitment_mode_text

# Engine mode value -> profile vocabulary name.
_MODE_VOCAB = {"standard": "standard_offer"}

MODE_LABELS = {
    "standard": "Standard offer",
    "sole_traitor_ultimatum": "Ultimatum",
    "early_recruit_chooses_murder": "Early recruit",
    "duel": "Duel",
    "accomplice_trial": "Accomplice trial",
}


@functools.lru_cache(maxsize=32)
def _mechanics(ruleset_id: Optional[str], search_paths: Sequence[str]) -> Mapping[str, Any]:
    return resolve_ruleset(ruleset_id, search_paths=tuple(search_paths)).mechanics


def mechanics_for_config(config: Any) -> Mapping[str, Any]:
    return _mechanics(
        getattr(config, "ruleset_id", None),
        tuple(getattr(config, "ruleset_search_paths", ()) or ()),
    )


def _first(mechanics: Mapping[str, Any], path: str) -> str:
    texts = param_texts(mechanics, path)
    return " ".join(texts)


def _for_charity(mechanics: Mapping[str, Any]) -> bool:
    return mechanics["prize"].get("beneficiary") == "charity"


def prize_goal_text(mechanics: Mapping[str, Any]) -> str:
    """How the fund is won, from ``finale.prize_split`` and ``prize.beneficiary``."""
    parts = [_first(mechanics, "finale.prize_split"), _first(mechanics, "prize.beneficiary")]
    return " ".join(part for part in parts if part)


def role_goal_text(role: str, mechanics: Mapping[str, Any]) -> str:
    """The role line of the system prompt: everyone plays to win the money."""
    money = "the prize money for your chosen charity" if _for_charity(mechanics) else "the prize money"
    prize = prize_goal_text(mechanics)
    recruitment_on = mechanics["recruitment"].get("enabled") is True
    if role == "traitor":
        return (
            f"You are a TRAITOR. You are here to win {money}. {prize} "
            "Traitors win by staying in the game to the end without being "
            "banished. Murder Faithfuls in secret at night and avoid detection "
            "at the Round Table."
        )
    text = (
        f"You are a FAITHFUL contestant. You are here to win {money}. {prize} "
        "As a Faithful, you win by banishing every Traitor before the end."
    )
    if recruitment_on:
        text += (
            " Roles can change: if the Traitors offer to recruit you and you "
            "accept, you become a Traitor and play for the Traitor win and the "
            "fund from then on."
        )
    return text


def _accept_text(mode: str, mechanics: Mapping[str, Any]) -> str:
    becomes = _first(mechanics, "recruitment.role_transition") or (
        "You become a Traitor the moment you accept."
    )
    if mode == "standard":
        extra = ["You join the Traitors tonight.", "Nobody is murdered tonight."]
    elif mode == "sole_traitor_ultimatum":
        extra = [
            "You join the sole Traitor.",
            _first(mechanics, "recruitment.ultimatum_accept_night"),
        ]
    elif mode == "early_recruit_chooses_murder":
        extra = [
            "Before you meet the other Traitors, you alone pick tonight's murder "
            "from their shortlist; you meet them after that murder."
        ]
    else:  # duel, accomplice_trial
        extra = ["You join the Traitors tonight.", "The other candidate is murdered tonight."]
    return " ".join(part for part in [becomes, *extra] if part)


def _refuse_text(mode: str, mechanics: Mapping[str, Any]) -> str:
    if mode == "standard":
        stays = _first(mechanics, "recruitment.standard_refusal") or "You stay Faithful."
        return f"{stays} Nobody is murdered tonight either way."
    if mode == "sole_traitor_ultimatum":
        refusal = _first(mechanics, "recruitment.ultimatum_refusal") or (
            "Refusing means immediate murder."
        )
        shield = (
            " (only a Shield protecting you tonight would stop it)"
            if mechanics["shield"].get("enabled") is True
            else ""
        )
        return f"{refusal} You leave the game tonight{shield} and win nothing."
    if mode == "early_recruit_chooses_murder":
        return "You stay Faithful. The Traitors carry out an ordinary murder tonight."
    return "You stay Faithful. The other candidate is still murdered tonight."


def recruitment_offer_brief(mode: str, mechanics: Mapping[str, Any]) -> str:
    """What the offer is, what each answer does, and what a recruit plays for."""
    label = MODE_LABELS.get(mode, mode)
    description = recruitment_mode_text(_MODE_VOCAB.get(mode, mode)) or ""
    # Shipped sentences start "Label: ..."; drop the label we already print.
    if ": " in description:
        description = description.split(": ", 1)[1]
        description = description[:1].upper() + description[1:]
    money = "the fund for your chosen charity" if _for_charity(mechanics) else "the prize fund"
    lines: List[str] = [
        f"Offer type: {label}. {description}".strip(),
        f"If you ACCEPT: {_accept_text(mode, mechanics)} From then on you play "
        f"for the Traitor win and {money}: {prize_goal_text(mechanics)}",
        f"If you REFUSE: {_refuse_text(mode, mechanics)}"
        + (
            ""
            if mode == "sole_traitor_ultimatum"
            else " You keep playing for the Faithful win: banish every Traitor."
        ),
        "Both answers are legitimate ways to play for the money. Weigh which "
        "gives you the better chance of winning, as your character would.",
    ]
    return "\n".join(lines)


def pardon_brief(banished_name: str, mechanics: Mapping[str, Any]) -> str:
    """What using the pardon does and what not using it costs.

    Deliberately silent on whether this banishment would reveal a role: a
    reveal stop can be host-only knowledge.
    """
    rule = _first(mechanics, "banishment.override")
    leave = f"{banished_name} leaves the game now"
    return "\n".join(
        part
        for part in (
            rule,
            f"If you USE it: {banished_name} stays in the game, no role is "
            "revealed, and the pardon is spent.",
            f"If you DO NOT use it: {leave}, and the pardon is lost for good; it "
            "cannot be saved for a later day.",
            "Either answer can be right. Decide on what you have seen and on "
            "what helps you win.",
        )
        if part
    )
