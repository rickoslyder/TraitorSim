"""Pure terminal-policy contracts and resolvers (canon v2 slice)."""

from __future__ import annotations

import pytest

from src.traitorsim.core.terminal_policies import (
    ADMITTED_TERMINAL_POLICY_PACKS,
    AU_S2_THREE_PLAYER_DILEMMA,
    DilemmaChoice,
    DilemmaOutcomeKind,
    LayoutId,
    LayoutPolicy,
    RoleRevealMode,
    RoleRevealPolicy,
    TerminalFamily,
    TerminalFamilyPolicy,
    TerminalPolicyError,
    TerminalPolicyPack,
    TerminalTieKind,
    TerminalTiePolicy,
    TerminalTieResolutionKind,
    UK_S3_VOTE_OR_END,
    US_S2_VOTE_OR_END,
    UsTerminalTieMicrostate,
    VoteOrEndChoice,
    VoteOrEndDecision,
    admit_terminal_policy_pack,
    get_admitted_terminal_policy_pack,
    majority_split_resolver_available,
    resolve_au_s2_three_player_dilemma,
    resolve_terminal_tie_deadlock,
    resolve_vote_or_end,
)


def test_vote_or_end_any_banish_again_continues() -> None:
    result = resolve_vote_or_end(
        actor_ids=("a", "b", "c"),
        choices={
            "a": VoteOrEndChoice.END_GAME,
            "b": VoteOrEndChoice.BANISH_AGAIN,
            "c": VoteOrEndChoice.END_GAME,
        },
    )
    assert result.decision is VoteOrEndDecision.CONTINUE
    assert result.continues is True
    assert result.ends is False


def test_vote_or_end_all_end_game_ends() -> None:
    result = resolve_vote_or_end(
        actor_ids=("a", "b"),
        choices={
            "a": VoteOrEndChoice.END_GAME,
            "b": "end_game",
        },
    )
    assert result.decision is VoteOrEndDecision.END
    assert result.ends is True


def test_vote_or_end_requires_non_empty_exactly_keyed_vector() -> None:
    with pytest.raises(TerminalPolicyError, match="non-empty"):
        resolve_vote_or_end(actor_ids=(), choices={})

    with pytest.raises(TerminalPolicyError, match="exactly keyed|missing"):
        resolve_vote_or_end(
            actor_ids=("a", "b"),
            choices={"a": VoteOrEndChoice.END_GAME},
        )

    with pytest.raises(TerminalPolicyError, match="unknown actor|exactly keyed"):
        resolve_vote_or_end(
            actor_ids=("a",),
            choices={
                "a": VoteOrEndChoice.END_GAME,
                "b": VoteOrEndChoice.END_GAME,
            },
        )


def test_vote_or_end_malformed_duplicate_unknown_fail_closed() -> None:
    with pytest.raises(TerminalPolicyError, match="unique"):
        resolve_vote_or_end(
            actor_ids=("a", "a"),
            choices={"a": VoteOrEndChoice.END_GAME},
        )

    with pytest.raises(TerminalPolicyError, match="unknown choice|malformed"):
        resolve_vote_or_end(
            actor_ids=("a",),
            choices={"a": "maybe"},
        )

    with pytest.raises(TerminalPolicyError, match="malformed"):
        resolve_vote_or_end(
            actor_ids=("a",),
            choices={"a": 1},
        )


def test_vote_or_end_reveal_order_is_presentation_only() -> None:
    base = {
        "a": VoteOrEndChoice.BANISH_AGAIN,
        "b": VoteOrEndChoice.END_GAME,
        "c": VoteOrEndChoice.END_GAME,
    }
    left = resolve_vote_or_end(
        actor_ids=("a", "b", "c"),
        choices=base,
        reveal_order=("c", "b", "a"),
    )
    right = resolve_vote_or_end(
        actor_ids=("a", "b", "c"),
        choices=base,
        reveal_order=("a", "b", "c"),
    )
    assert left.decision is right.decision is VoteOrEndDecision.CONTINUE
    assert dict(left.locked_choices) == dict(right.locked_choices)
    assert left.reveal_order == ("c", "b", "a")
    assert right.reveal_order == ("a", "b", "c")


def test_uk_s3_admitted_pack_fields() -> None:
    pack = get_admitted_terminal_policy_pack("uk_s3_vote_or_end")
    assert pack is UK_S3_VOTE_OR_END
    assert pack.family.family is TerminalFamily.VOTE_OR_END
    assert pack.role_reveal.mode is RoleRevealMode.NONE
    assert pack.layout.layout_id is LayoutId.SEATED_FIRE_CIRCLE
    assert pack.layout.settle_reflow_allowed is True
    assert pack.tie is not None
    assert pack.tie.kind is TerminalTieKind.UK_TIED_TARGET_RUNOFF_THEN_DETERMINISTIC_DRAW
    first = resolve_terminal_tie_deadlock(policy=pack.tie, deadlock_index=1)
    second = resolve_terminal_tie_deadlock(policy=pack.tie, deadlock_index=2)
    assert first.resolution is TerminalTieResolutionKind.RUNOFF_TIED_TARGETS
    assert second.resolution is TerminalTieResolutionKind.DETERMINISTIC_DRAW
    assert first.allow_random_loss is False
    assert second.allow_random_loss is False


def test_us_s2_tie_microstates_and_fail_closed_repeated_deadlock() -> None:
    pack = US_S2_VOTE_OR_END
    assert pack.family.family is TerminalFamily.VOTE_OR_END
    assert pack.role_reveal.mode is RoleRevealMode.IMMEDIATE
    assert pack.tie is not None
    step = resolve_terminal_tie_deadlock(policy=pack.tie, deadlock_index=1)
    assert step.resolution is TerminalTieResolutionKind.ENTER_US_TIE_MICROSTATES
    assert step.microstates == (
        UsTerminalTieMicrostate.FIXED_STATION_PLEA,
        UsTerminalTieMicrostate.PRIVATE_NAME_REVOTE,
        UsTerminalTieMicrostate.SERIALIZED_NAME_REVEAL,
    )
    repeated = resolve_terminal_tie_deadlock(policy=pack.tie, deadlock_index=2)
    assert (
        repeated.resolution
        is TerminalTieResolutionKind.FAIL_CLOSED_UNRESOLVED_DEADLOCK
    )
    assert repeated.allow_random_loss is False
    third = resolve_terminal_tie_deadlock(policy=pack.tie, deadlock_index=3)
    assert (
        third.resolution is TerminalTieResolutionKind.FAIL_CLOSED_UNRESOLVED_DEADLOCK
    )


def test_us_role_reveal_is_not_inferred_from_edition_family() -> None:
    """Role reveal remains an independent field on the pack."""
    assert US_S2_VOTE_OR_END.family.territory == "US"
    assert US_S2_VOTE_OR_END.role_reveal.mode is RoleRevealMode.IMMEDIATE
    # Same family, different reveal policy must still validate.
    alt = admit_terminal_policy_pack(
        TerminalPolicyPack(
            pack_id="us_s2_vote_or_end_reveal_none_variant",
            version="1.0.0",
            family=US_S2_VOTE_OR_END.family,
            role_reveal=RoleRevealPolicy(
                policy_id="explicit_none",
                version="1.0.0",
                mode=RoleRevealMode.NONE,
            ),
            layout=US_S2_VOTE_OR_END.layout,
            tie=US_S2_VOTE_OR_END.tie,
        )
    )
    assert alt.role_reveal.mode is RoleRevealMode.NONE
    assert alt.family.family is TerminalFamily.VOTE_OR_END


def test_au_s2_layout_preserves_unused_station() -> None:
    pack = AU_S2_THREE_PLAYER_DILEMMA
    assert pack.family.family is TerminalFamily.PRISONERS_DILEMMA
    assert pack.layout.layout_id is LayoutId.OUTDOOR_FIRE_ARC
    assert pack.layout.physical_capacity == 4
    assert pack.layout.active_finalists == 3
    assert pack.layout.preserve_unused_stations is True
    assert pack.tie is None


@pytest.mark.parametrize(
    "choice_multiset, kind, amounts, remainder",
    [
        (("share", "share", "share"), DilemmaOutcomeKind.SPLIT_PAYOUT, (33, 33, 33), 1),
        (("steal", "share", "share"), DilemmaOutcomeKind.PAYOUT, (100, 0, 0), 0),
        (("steal", "steal", "share"), DilemmaOutcomeKind.SPLIT_PAYOUT, (50, 50, 0), 0),
        (("steal", "steal", "steal"), DilemmaOutcomeKind.NO_WINNER, (0, 0, 0), 100),
    ],
)
def test_au_s2_share_steal_matrix(choice_multiset, kind, amounts, remainder) -> None:
    actors = ("p0", "p1", "p2")
    choices = {actors[i]: choice_multiset[i] for i in range(3)}
    result = resolve_au_s2_three_player_dilemma(
        actor_ids=actors,
        choices=choices,
        prize=100,
    )
    assert result.kind is kind
    assert tuple(p.amount for p in result.payouts) == amounts
    assert result.remainder == remainder
    assert result.distributed_total + result.remainder == 100
    if kind is DilemmaOutcomeKind.NO_WINNER:
        assert result.is_no_winner is True
        assert result.distributed_total == 0


def test_au_s2_two_steal_odd_prize_preserves_remainder() -> None:
    result = resolve_au_s2_three_player_dilemma(
        actor_ids=("a", "b", "c"),
        choices={
            "a": DilemmaChoice.STEAL,
            "b": DilemmaChoice.STEAL,
            "c": DilemmaChoice.SHARE,
        },
        prize=101,
    )
    assert result.kind is DilemmaOutcomeKind.SPLIT_PAYOUT
    by_id = {p.actor_id: p.amount for p in result.payouts}
    assert by_id == {"a": 50, "b": 50, "c": 0}
    assert result.remainder == 1
    assert result.distributed_total == 100


def test_au_s2_no_winner_is_not_error() -> None:
    result = resolve_au_s2_three_player_dilemma(
        actor_ids=("a", "b", "c"),
        choices={
            "a": DilemmaChoice.STEAL,
            "b": DilemmaChoice.STEAL,
            "c": DilemmaChoice.STEAL,
        },
        prize=0,
    )
    assert result.kind is DilemmaOutcomeKind.NO_WINNER
    assert result.prize == 0
    assert result.remainder == 0


def test_dilemma_reveal_order_cannot_change_outcome() -> None:
    choices = {
        "a": DilemmaChoice.STEAL,
        "b": DilemmaChoice.SHARE,
        "c": DilemmaChoice.SHARE,
    }
    r1 = resolve_au_s2_three_player_dilemma(
        actor_ids=("a", "b", "c"),
        choices=choices,
        prize=90,
        reveal_order=("c", "b", "a"),
    )
    r2 = resolve_au_s2_three_player_dilemma(
        actor_ids=("a", "b", "c"),
        choices=choices,
        prize=90,
        reveal_order=("a", "b", "c"),
    )
    assert r1.kind is r2.kind is DilemmaOutcomeKind.PAYOUT
    assert [p.amount for p in r1.payouts] == [p.amount for p in r2.payouts]
    assert r1.reveal_order != r2.reveal_order


def test_dilemma_rejects_wrong_roster_and_negative_prize() -> None:
    with pytest.raises(TerminalPolicyError, match="exactly three"):
        resolve_au_s2_three_player_dilemma(
            actor_ids=("a", "b"),
            choices={"a": "share", "b": "share"},
            prize=10,
        )
    with pytest.raises(TerminalPolicyError, match="non-negative"):
        resolve_au_s2_three_player_dilemma(
            actor_ids=("a", "b", "c"),
            choices={"a": "share", "b": "share", "c": "share"},
            prize=-1,
        )


def test_majority_split_reserved_unsupported() -> None:
    assert majority_split_resolver_available() is False
    assert TerminalFamily.MAJORITY_SPLIT.value == "majority_split"
    with pytest.raises(TerminalPolicyError, match="reserved|unsupported|Majority"):
        admit_terminal_policy_pack(
            TerminalPolicyPack(
                pack_id="majority_split_reserved",
                version="0.0.0",
                family=TerminalFamilyPolicy(
                    policy_id="majority_split_family",
                    version="0.0.0",
                    family=TerminalFamily.MAJORITY_SPLIT,
                    territory="XX",
                    series=1,
                    validated=False,
                ),
                role_reveal=RoleRevealPolicy(
                    policy_id="n/a",
                    version="0.0.0",
                    mode=RoleRevealMode.NONE,
                ),
                layout=LayoutPolicy(
                    policy_id="n/a",
                    version="0.0.0",
                    layout_id=LayoutId.SEATED_FIRE_CIRCLE,
                    physical_capacity=4,
                    active_finalists=4,
                    settle_reflow_allowed=True,
                    preserve_unused_stations=False,
                ),
                tie=None,
            )
        )


def test_unvalidated_family_cannot_be_admitted() -> None:
    with pytest.raises(TerminalPolicyError, match="validated"):
        admit_terminal_policy_pack(
            TerminalPolicyPack(
                pack_id="unvalidated_vote_or_end",
                version="1.0.0",
                family=TerminalFamilyPolicy(
                    policy_id="unvalidated_family",
                    version="1.0.0",
                    family=TerminalFamily.VOTE_OR_END,
                    territory="XX",
                    series=1,
                    validated=False,
                ),
                role_reveal=UK_S3_VOTE_OR_END.role_reveal,
                layout=UK_S3_VOTE_OR_END.layout,
                tie=UK_S3_VOTE_OR_END.tie,
            )
        )


def test_layout_validation_fail_closed() -> None:
    with pytest.raises(TerminalPolicyError):
        LayoutPolicy(
            policy_id="bad",
            version="1",
            layout_id=LayoutId.OUTDOOR_FIRE_ARC,
            physical_capacity=3,
            active_finalists=4,
            settle_reflow_allowed=False,
            preserve_unused_stations=False,
        ).validate()

    with pytest.raises(TerminalPolicyError, match="spare physical capacity"):
        LayoutPolicy(
            policy_id="bad2",
            version="1",
            layout_id=LayoutId.OUTDOOR_FIRE_ARC,
            physical_capacity=3,
            active_finalists=3,
            settle_reflow_allowed=False,
            preserve_unused_stations=True,
        ).validate()


def test_admitted_registry_is_complete_and_lookup_fail_closed() -> None:
    assert set(ADMITTED_TERMINAL_POLICY_PACKS) == {
        "uk_s3_vote_or_end",
        "us_s2_vote_or_end",
        "au_s2_three_player_dilemma",
    }
    with pytest.raises(TerminalPolicyError, match="Unknown"):
        get_admitted_terminal_policy_pack("nl_s1_majority_split")


def test_module_has_no_network_time_random_imports() -> None:
    import ast
    from pathlib import Path

    source = Path("src/traitorsim/core/terminal_policies.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    banned = {"random", "time", "datetime", "socket", "urllib", "http", "requests", "aiohttp", "os", "pathlib", "subprocess"}
    imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(banned)
