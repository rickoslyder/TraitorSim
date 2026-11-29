"""Mechanics prose generated from the active ruleset profile (layer c).

Nothing here is hand-maintained season prose: each sentence is a template keyed
by one executed ``primitive.param`` value, so the text always matches the
profile the engine runs. Every fact carries a visibility:

* ``public``: format knowledge a contestant may hold before play starts.
* ``host``: host/GM-only knowledge (hidden twists, Traitor counts, reveal stop
  points, engine identifiers). Never shown to player agents.

A value with no template is still rendered (host-only, ``path: value``) and
reported in ``untemplated`` so a test can require full coverage of shipped
profiles.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from ..core.ruleset_profiles import executed_parameters

PUBLIC = "public"
HOST = "host"

CURRENCY_SYMBOLS = {
    "GBP": "£",
    "EUR": "€",
    "USD": "$",
    "AUD": "A$",
    "NZD": "NZ$",
    "CAD": "C$",
}

SECTION_TITLES = {
    "roster": "Cast and roles",
    "prize": "Prize fund",
    "missions": "Missions",
    "shield": "Shields",
    "dagger": "Dagger",
    "murder": "Murder",
    "recruitment": "Recruitment",
    "banishment": "Round Table and banishment",
    "seer": "Seer",
    "early_traitor_depletion": "When Traitors run low",
    "finale": "Finale",
    "lifecycle": "Phase order",
    "twists": "Twists",
}


@dataclass(frozen=True)
class MechanicsFact:
    section: str
    path: str
    visibility: str
    text: str


# (visibility, text), a list of them, or None (nothing to say).
Entry = Optional[Union[Tuple[str, str], List[Tuple[str, str]]]]

_SCALAR: Dict[str, Dict[Any, Entry]] = {
    "roster.late_arrivals": {
        "none": (PUBLIC, "No late arrivals join the cast."),
        "resolved_before_active_roster": (
            HOST,
            "Opening late-arrival twists (such as the train) are resolved before "
            "the active roster starts.",
        ),
    },
    "roster.traitor_count_disclosed": {
        False: (PUBLIC, "Contestants are never told how many Traitors there are."),
    },
    "prize.beneficiary": {
        "personal": (PUBLIC, "The winners take the fund as personal winnings."),
        "charity": (
            PUBLIC,
            "The fund goes to the winners' chosen charities, never to them personally.",
        ),
    },
    "shield.enabled": {
        True: (PUBLIC, "Shields can be won."),
        False: (PUBLIC, "There are no Shields this season."),
    },
    "shield.source": {"mission": (PUBLIC, "Shields are won at missions.")},
    "shield.protects": {
        "murder_only": (
            PUBLIC,
            "A Shield protects its holder from murder only, never from banishment.",
        )
    },
    "shield.duration": {
        "designated_murder_cycle": (PUBLIC, "A Shield lasts for one murder night.")
    },
    "shield.visibility": {
        "per_grant": (
            PUBLIC,
            "Each Shield is awarded publicly or privately; a private holder may "
            "keep it secret.",
        )
    },
    "shield.transferable": {False: (PUBLIC, "A Shield cannot be passed on.")},
    "shield.failed_murder": {
        "no_elimination": (
            PUBLIC,
            "A murder attempt on a Shield holder fails and nobody dies that night.",
        )
    },
    "shield.special": {"none": None},
    "dagger.enabled": {False: (PUBLIC, "There is no Dagger this season.")},
    "seer.enabled": {
        True: (HOST, "The Seer twist is enabled."),
        False: (HOST, "There is no Seer this season."),
    },
    "seer.source": {
        "mission_biggest_personal_bank": (
            HOST,
            "The Seer candidate is the biggest individual earner in the relevant "
            "mission.",
        )
    },
    "seer.timing": {
        "after_banishment_before_final_round_table": (
            HOST,
            "The power vests if the candidate survives the following banishment, "
            "before the final Round Table.",
        )
    },
    "seer.reveal": {
        "private_true_role_to_seer": (
            HOST,
            "The chosen player must privately tell the Seer their true role; "
            "public accounts afterwards may be false.",
        )
    },
    "seer.seer_revealed_to_target": {False: None},
    "seer.post_reveal_murder": {
        "none_final_sequence": (
            HOST,
            "No murder follows the Seer reveal; play moves to the no-murder final "
            "sequence.",
        )
    },
    "recruitment.enabled": {
        True: (PUBLIC, "The Traitors may recruit Faithfuls when the host allows it."),
    },
    "recruitment.trigger": {
        "director_triggered": (
            PUBLIC,
            "Recruitment happens only when the host triggers it; it is never "
            "automatic.",
        )
    },
    "recruitment.standard_refusal": {
        "remains_faithful_no_murder": (
            PUBLIC,
            "A Faithful who refuses a standard offer stays Faithful.",
        )
    },
    "recruitment.standard_replaces_murder": {
        True: (PUBLIC, "A standard recruitment night replaces that night's murder."),
    },
    "recruitment.ultimatum_refusal": {
        "immediate_murder": (PUBLIC, "Refusing an ultimatum means immediate murder.")
    },
    "recruitment.ultimatum_accept_night": {
        "pair_may_murder_another_immediately": (
            PUBLIC,
            "If an ultimatum is accepted, the new pair may murder another Faithful "
            "the same night.",
        )
    },
    "recruitment.role_transition": {
        "on_acceptance": (PUBLIC, "A recruit becomes a Traitor the moment they accept.")
    },
    "recruitment.recruit_meets_traitors": {
        "immediately": (
            HOST,
            "A recruit meets the other Traitors straight away unless a season "
            "twist below says otherwise.",
        )
    },
    "murder.mode": {
        "conclave": (
            PUBLIC,
            "The Traitors meet in secret at night and choose a victim together.",
        ),
        "shortlist": [
            (PUBLIC, "The Traitors choose a victim in secret at night."),
            (
                HOST,
                "While the Secret Traitor's power is active, they write a shortlist "
                "of three Faithfuls and the regular Traitors murder one of them; "
                "afterwards murder reverts to the full conclave.",
            ),
        ],
    },
    "murder.reveal_delay": {
        "breakfast": (PUBLIC, "A murder is discovered at the next breakfast.")
    },
    "murder.pool": {
        "alive_faithful": (PUBLIC, "Only a living Faithful can be murdered."),
        "shortlist_only": (
            HOST,
            "While the Secret Traitor's power is active, the victim must come from "
            "their shortlist.",
        ),
    },
    "murder.traitors_know_teammates": {
        True: (PUBLIC, "Traitors know who their fellow Traitors are."),
    },
    "banishment.vote": {
        "private_then_sequential_reveal": (
            PUBLIC,
            "At the Round Table everyone writes a vote in private; votes are then "
            "revealed one by one, each with an explanation.",
        )
    },
    "banishment.tie_first": {
        "runoff_tied_only": (
            PUBLIC,
            "A tied top vote goes to a revote on the tied players only, cast by "
            "everyone else.",
        )
    },
    "banishment.tie_second": {
        "random_among_tied": (
            HOST,
            "If the revote is still tied, a recorded random draw among the tied "
            "players decides.",
        ),
        "dagger_chest": (
            HOST,
            "If the revote is still tied, a dagger-chest draw picks one holder from "
            "outside the tie, and that holder alone decides who goes.",
        ),
    },
    "banishment.role_reveal": {
        "revealed_until_stop_point": (
            PUBLIC,
            "A banished player normally reveals whether they are Faithful or Traitor.",
        )
    },
    "banishment.role_reveal_stops_at": {
        "final_round_table_and_fire": (
            HOST,
            "Role reveals stop at the final Round Table: that banishment and every "
            "banishment at the fire reveal no role.",
        ),
        "last_banishment_before_endgame": (
            HOST,
            "The last banishment before the endgame and every banishment at the "
            "fire reveal no role.",
        ),
    },
    "banishment.override": {
        "none": None,
        "pardon": (
            HOST,
            "Pardon: the winner of the pardon mission may undo one banishment at "
            "that day's Round Table, before any role is revealed. One pardon per "
            "game; it never applies at the fire.",
        ),
    },
    "early_traitor_depletion.sole_traitor": {
        "director_ultimatum_available": (
            HOST,
            "When a single Traitor remains, the host may offer an ultimatum "
            "recruitment.",
        )
    },
    "early_traitor_depletion.all_traitors_gone": {
        "continue_without_murder": (
            HOST,
            "If every Traitor is gone before the finale, the game continues "
            "without murders.",
        )
    },
    "early_traitor_depletion.majority_autowin": {
        False: (
            PUBLIC,
            "Traitors never win just by outnumbering the Faithfuls; only the "
            "finale decides the winner.",
        )
    },
    "finale.entry_murder": {False: (PUBLIC, "There is no murder during the finale.")},
    "finale.mechanism": {
        "vote_to_end": (
            PUBLIC,
            "At the fire, the finalists repeatedly vote to End the game or Banish "
            "Again.",
        )
    },
    "finale.end_vote": {
        "unanimous": (PUBLIC, "The game ends only if every finalist votes End.")
    },
    "finale.continue_aggregation": {
        "any_banish_again": (PUBLIC, "A single Banish Again vote forces another banishment.")
    },
    "finale.banish_vote": {
        "private_then_sequential_reveal": (
            PUBLIC,
            "Fire banishments use private ballots revealed one by one.",
        )
    },
    "finale.role_reveal": {
        False: (PUBLIC, "Players banished at the fire do not reveal their role.")
    },
    "finale.prize_split": {
        "traitors_split_equally_else_faithful_split_equally": (
            PUBLIC,
            "At the end, any surviving Traitors split the whole fund equally; if "
            "no Traitor survives, the surviving Faithfuls split it equally.",
        )
    },
    "finale.dilemma": {"none": None},
    "lifecycle.phase_graph_policy": {
        "uk_s3_lifecycle": (
            PUBLIC,
            "Each normal day runs: breakfast, mission, social time, Round Table, "
            "then the Traitors' night.",
        )
    },
    "lifecycle.day_1_round_table": {
        False: (
            PUBLIC,
            "There is no Round Table on day one: the opening mission leads to the "
            "first night's murder.",
        )
    },
    "missions.shared_prize_building": {
        True: (PUBLIC, "Missions build the shared prize fund."),
    },
    "missions.role_conditioned_sabotage": {
        False: (
            PUBLIC,
            "Missions are cooperative; Traitors have no secret objective to "
            "sabotage them.",
        )
    },
}

_INT: Dict[str, Tuple[str, str]] = {
    "roster.size": (PUBLIC, "{v} contestants start the game."),
    "roster.initial_traitors": (
        HOST,
        "{v} contestants start as Traitors (never disclosed to contestants).",
    ),
    "shield.max_holders": (HOST, "At most {v} Shields can be held at once."),
    "seer.uses": (HOST, "The Seer power can be used {v} time(s)."),
    "finale.entry_count": (HOST, "The finale at the fire starts with {v} players."),
    "finale.terminal_at": (PUBLIC, "The game ends automatically when {v} players remain."),
}

_MONEY: Dict[str, Tuple[str, str]] = {
    "prize.minimum": (PUBLIC, "The fund starts at {m}."),
    "prize.ceiling": (PUBLIC, "The fund can reach at most {m}."),
    "prize.traitor_banish_bonus": (
        PUBLIC,
        "Each Traitor banished before the finale adds {m} to the fund (never past "
        "the cap).",
    ),
}

_ANY: Dict[str, Tuple[str, str]] = {
    "prize.currency": (PUBLIC, "The fund is in {v}."),
    "finale.terminal_policy_pack": (HOST, "Terminal policy pack: `{v}`."),
}

_LIST: Dict[str, Dict[Any, Entry]] = {
    "prize.adjustments": {"traitor_banish_bonus": None},  # rendered by the amount
    "recruitment.modes": {
        "standard_offer": (
            PUBLIC,
            "Standard offer: the Traitors may invite a Faithful to join them.",
        ),
        "sole_traitor_ultimatum": (
            PUBLIC,
            "Ultimatum: a sole Traitor may force a Faithful to choose: join or be "
            "murdered.",
        ),
        "early_recruit_chooses_murder": (
            HOST,
            "Night-one recruit: on night one the Traitors may recruit a Faithful "
            "who, before meeting them, picks the night's murder from the original "
            "Traitors' shortlist. The night still has exactly one murder.",
        ),
        "duel": (
            HOST,
            "Duel: on night one two Faithfuls plead to join; the Traitors recruit "
            "one and murder the other.",
        ),
        "accomplice_trial": (
            HOST,
            "Accomplice trial: two Faithful candidates; the Traitors cloak one as a "
            "new Traitor and murder the other that night.",
        ),
    },
    "murder.variants": {},
    "twists.enabled": {
        "secret_traitor": (
            HOST,
            "Secret Traitor: one starting Traitor is hidden from the other "
            "Traitors and the audience. They know the others, shortlist the "
            "murder victims while their power lasts, then join the conclave.",
        ),
    },
}


def money(currency: str, amount: Any) -> str:
    symbol = CURRENCY_SYMBOLS.get(currency)
    text = f"{float(amount):,.0f}"
    return f"{symbol}{text}" if symbol else f"{text} {currency}"


def _value(mechanics: Mapping[str, Any], path: str) -> Any:
    section, param = path.split(".", 1)
    return mechanics[section][param]


def _entries(entry: Entry) -> List[Tuple[str, str]]:
    if entry is None:
        return []
    if isinstance(entry, list):
        return list(entry)
    return [entry]


def _render_param(
    path: str, value: Any, currency: str, untemplated: List[str]
) -> List[Tuple[str, str]]:
    if path in _INT:
        vis, template = _INT[path]
        return [(vis, template.format(v=value))]
    if path in _MONEY:
        vis, template = _MONEY[path]
        return [(vis, template.format(m=money(currency, value)))]
    if path in _ANY:
        vis, template = _ANY[path]
        return [(vis, template.format(v=value))]
    if path in _LIST and isinstance(value, (list, tuple)):
        table = _LIST[path]
        out: List[Tuple[str, str]] = []
        for item in value:
            if item in table:
                out.extend(_entries(table[item]))
            else:
                untemplated.append(f"{path}:{item}")
                out.append((HOST, f"`{path}` includes `{item}`."))
        return out
    table = _SCALAR.get(path, {})
    for key, entry in table.items():
        if type(key) is type(value) and key == value:
            return _entries(entry)
    untemplated.append(path)
    return [(HOST, f"`{path}` is `{value}`.")]


def generate_mechanics_facts(
    mechanics: Mapping[str, Any],
) -> Tuple[List[MechanicsFact], List[str]]:
    """Return ``(facts, untemplated)`` for every executed parameter, in order."""
    currency = mechanics["prize"]["currency"]
    facts: List[MechanicsFact] = []
    untemplated: List[str] = []
    for path in executed_parameters(mechanics):
        section = path.split(".", 1)[0]
        for visibility, text in _render_param(
            path, _value(mechanics, path), currency, untemplated
        ):
            facts.append(MechanicsFact(section, path, visibility, text))
    return facts, untemplated


def param_texts(mechanics: Mapping[str, Any], path: str) -> List[str]:
    """Rendered sentences for one executed parameter, at any visibility.

    For decision prompts that explain a mechanic to the one player it applies
    to (e.g. a recruitment target or the pardon holder).
    """
    facts, _ = generate_mechanics_facts(mechanics)
    return [fact.text for fact in facts if fact.path == path]


def recruitment_mode_text(mode: str) -> Optional[str]:
    """The shipped sentence for one ``recruitment.modes`` vocabulary entry."""
    entry = _LIST["recruitment.modes"].get(mode)
    entries = _entries(entry)
    return entries[0][1] if entries else None


def _render_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_render_value(v) for v in value) + "]"
    return str(value)


def render_mechanics_markdown(
    mechanics: Mapping[str, Any],
    *,
    view: str,
    heading_level: int = 3,
    include_parameters: bool = False,
) -> str:
    """Markdown for one view: ``host`` (every fact) or ``public`` (public only)."""
    if view not in (HOST, PUBLIC):
        raise ValueError(f"unknown mechanics view: {view!r}")
    facts, _ = generate_mechanics_facts(mechanics)
    hashes = "#" * heading_level
    by_section: Dict[str, List[str]] = {}
    for fact in facts:
        if view == PUBLIC and fact.visibility != PUBLIC:
            continue
        label = "" if view == PUBLIC or fact.visibility == PUBLIC else " (host only)"
        by_section.setdefault(fact.section, []).append(f"- {fact.text}{label}")
    blocks = []
    for section, lines in by_section.items():
        blocks.append(f"{hashes} {SECTION_TITLES.get(section, section)}\n" + "\n".join(lines))
    if include_parameters:
        rows = [
            f"- `{path}`: {_render_value(_value(mechanics, path))}"
            for path in executed_parameters(mechanics)
        ]
        blocks.append(f"{hashes} Executable parameters\n" + "\n".join(rows))
    return "\n\n".join(blocks)
