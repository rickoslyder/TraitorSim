"""Offline synthetic conformance; expected values are hand-authored."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from traitorsim.director_contract import (
    ContractError,
    canonical_json,
    project,
    validate_artifact,
)


def artifact():
    return {
        "schema_version": "director.contract.v1",
        "label": "synthetic conformance",
        "session_id": "s",
        "possible_players": ["a", "b", "c"],
        "endgame_rule": "unanimous_or_two",
        "events": [],
    }


def add(a, kind, **payload):
    seq = len(a["events"]) + 1
    a["events"].append(
        {
            "event_id": f"e{seq}",
            "session_id": "s",
            "sequence": seq,
            "kind": kind,
            "payload": payload,
        }
    )
    return f"e{seq}"


def release(a, ref, recipients=None):
    return add(
        a,
        "disclosure",
        fact_id=ref,
        audience={"kind": "public"}
        if recipients is None
        else {"kind": "recipients", "recipient_ids": recipients},
    )


def joined():
    a = artifact()
    for pid in ["a", "b", "c"]:
        release(a, add(a, "join", player_id=pid, name=pid.upper()))
    return a


def player(v, pid):
    return next(p for p in v["players"] if p["id"] == pid)


def test_delayed_identity_and_historical_isolation():
    a = joined()
    role = add(a, "role", player_id="a", role="traitor")
    death = add(a, "banishment", player_id="a")
    release(a, death)
    before = project(a, 9)
    assert player(before, "a") == {"id": "a", "name": "A", "state": "banished"}
    release(a, role)
    assert player(project(a, 10), "a")["role"] == "traitor"
    assert player(project(a, 9, "omniscient"), "a")["role"] == "traitor"
    assert canonical_json(project(a, 9)) == canonical_json(before)
    before["players"][0]["name"] = "poison"
    assert player(project(a, 9), "a")["name"] == "A"
    b = copy.deepcopy(a)
    b["events"][6]["payload"]["role"] = "faithful"
    assert canonical_json(project(a, 9)) == canonical_json(project(b, 9))


@pytest.mark.parametrize(
    "change",
    [
        lambda a: a["events"][1]["payload"].update(fact_id="e99"),
        lambda a: a["events"][1]["payload"].update(fact_id="e2"),
        lambda a: a["events"][1].update(sequence=True),
        lambda a: a["events"][1].update(sequence=4),
        lambda a: a["events"][1].update(event_id="e1"),
        lambda a: a["events"][1].update(session_id="other"),
        lambda a: a["events"][1].update(kind="unknown"),
        lambda a: a["events"][0]["payload"].update(player_id="unknown"),
        lambda a: a["possible_players"].append("a"),
        lambda a: a["events"][1]["payload"].update(
            audience={"kind": "recipients", "recipient_ids": ["z"]}
        ),
        lambda a: a["events"][1]["payload"].update(
            audience={"kind": "recipients", "recipient_ids": ["a", "a"]}
        ),
        lambda a: a["events"][1]["payload"].update(
            audience={"kind": "public", "recipient_ids": ["a"]}
        ),
    ],
)
def test_invalid_boundaries(change):
    a = joined()
    change(a)
    with pytest.raises(ContractError):
        validate_artifact(a)


def recruitment(accepted=False):
    a = joined()
    release(a, add(a, "role", player_id="b", role="faithful"))
    offer = add(a, "recruitment_offer", player_id="b", offered_role="traitor")
    resolution = add(
        a,
        "recruitment_resolution",
        player_id="b",
        offer_id=offer,
        decision="accepted" if accepted else "refused",
    )
    release(a, resolution, ["a", "b"])
    return a, resolution


def test_refusal_is_not_conversion_or_no_murder():
    a, resolution = recruitment()
    assert player(project(a, 11, "player", "a"), "b")["role"] == "faithful"
    assert not any(f["kind"] == "night_outcome" for f in project(a, 11)["facts"])
    release(a, add(a, "night_outcome", outcome="no_murder"))
    assert project(a, 13)["facts"][-1]["data"] == {"outcome": "no_murder"}
    add(a, "role_change", player_id="b", resolution_id=resolution, role="traitor")
    with pytest.raises(ContractError):
        validate_artifact(a)


def test_acceptance_explicit_change_preserves_old_belief():
    a, resolution = recruitment(True)
    assert player(project(a, 11, "omniscient"), "b")["role"] == "faithful"
    change = add(
        a, "role_change", player_id="b", resolution_id=resolution, role="traitor"
    )
    old = canonical_json(project(a, 11))
    assert player(project(a, 12), "b")["role"] == "faithful"
    assert player(project(a, 12, "omniscient"), "b")["role"] == "traitor"
    release(a, change, ["b"])
    assert player(project(a, 13, "player", "b"), "b")["role"] == "traitor"
    assert player(project(a, 13, "player", "a"), "b")["role"] == "faithful"
    assert canonical_json(project(a, 11)) == old
    release(a, "e7")  # Delivering older role again cannot regress known version.
    assert player(project(a, 14, "player", "b"), "b")["role"] == "traitor"


@pytest.mark.parametrize("case", ["target", "double", "link", "invitation", "role"])
def test_invalid_recruitment(case):
    a, resolution = recruitment(True)
    if case == "target":
        a["events"][9]["payload"]["player_id"] = "c"
    elif case == "double":
        add(
            a,
            "recruitment_resolution",
            player_id="b",
            offer_id="e9",
            decision="refused",
        )
    else:
        add(
            a,
            "role_change",
            player_id="b",
            resolution_id={"link": "e7", "invitation": "e9", "role": resolution}[case],
            role="faithful" if case == "role" else "traitor",
        )
    with pytest.raises(ContractError):
        validate_artifact(a)


def protected():
    a = joined()
    grant = add(
        a, "protection", player_id="b", action="murder", start_seq=7, end_seq=14
    )
    release(a, grant, ["b"])
    attempt = add(a, "murder_attempt", player_id="b")
    result = add(
        a,
        "murder_resolution",
        player_id="b",
        attempt_id=attempt,
        outcome="blocked",
        protection_id=grant,
    )
    return a, grant, result


def test_private_protection_block_and_delayed_public_detail():
    a, grant, result = protected()
    assert project(a, 10)["facts"] == project(a, 6)["facts"]
    assert player(project(a, 10, "omniscient"), "b")["state"] == "alive"
    assert project(a, 10, "player", "b")["facts"][-1]["kind"] == "protection"
    assert project(a, 10, "player", "a")["facts"] == project(a, 10)["facts"]
    release(a, result)
    assert project(a, 11)["facts"][-1]["data"] == {
        "player_id": "b",
        "outcome": "blocked",
    }
    assert grant not in canonical_json(project(a, 11))
    release(a, grant)
    assert project(a, 12)["facts"][-2]["data"]["action"] == "murder"


@pytest.mark.parametrize(
    "case",
    [
        "wrong_holder",
        "expired",
        "future",
        "arbitrary",
        "target",
        "double",
        "success_shield",
        "extra_elimination",
    ],
)
def test_invalid_protection(case):
    a, grant, result = protected()
    if case == "wrong_holder":
        a["events"][6]["payload"]["player_id"] = "c"
    elif case == "expired":
        a["events"][6]["payload"]["end_seq"] = 8
    elif case == "future":
        a["events"][6]["payload"]["start_seq"] = 11
    elif case == "arbitrary":
        a["events"][9]["payload"]["protection_id"] = "e1"
    elif case == "target":
        a["events"][9]["payload"]["player_id"] = "a"
    elif case == "success_shield":
        a["events"][9]["payload"].update(outcome="successful", protection_id=None)
    elif case == "extra_elimination":
        add(a, "elimination", player_id="b", attempt_id="e9")
    else:
        add(
            a, "murder_resolution", player_id="b", attempt_id="e9", outcome="successful"
        )
    with pytest.raises(ContractError):
        validate_artifact(a)


def test_successful_murder_is_explicit():
    a = joined()
    attempt = add(a, "murder_attempt", player_id="c")
    assert player(project(a, 7, "omniscient"), "c")["state"] == "alive"
    result = add(
        a, "murder_resolution", player_id="c", attempt_id=attempt, outcome="successful"
    )
    assert player(project(a, 8), "c")["state"] == "alive"
    release(a, result)
    assert player(project(a, 9), "c")["state"] == "murdered"


def test_late_join_and_temporary_per_action_eligibility():
    a = joined()
    a["possible_players"].append("d")
    assert not any(p["id"] == "d" for p in project(a, 6, "omniscient")["players"])
    join = add(a, "join", player_id="d", name="Delta")
    assert not any(p["id"] == "d" for p in project(a, 7)["players"])
    release(a, join)
    restriction = add(
        a, "restriction", player_id="d", action="vote", start_seq=9, end_seq=11
    )
    release(a, restriction)
    assert player(project(a, 10), "d")["restrictions"] == ["vote"]
    add(a, "night_outcome", outcome="no_murder")
    add(a, "night_outcome", outcome="no_murder")
    assert "restrictions" not in player(project(a, 12), "d")
    assert player(project(a, 10), "d")["restrictions"] == ["vote"]
    b = joined()
    b["possible_players"].append("d")
    add(b, "protection", player_id="d", action="murder", start_seq=7, end_seq=8)
    with pytest.raises(ContractError):
        validate_artifact(b)


@pytest.mark.parametrize(
    "action,kind", [("banish", "banishment"), ("murder", "murder_attempt")]
)
def test_restrictions_enforced(action, kind):
    a = joined()
    add(a, "restriction", player_id="a", action=action, start_seq=7, end_seq=10)
    add(a, kind, player_id="a")
    with pytest.raises(ContractError):
        validate_artifact(a)


def endgame(again=False):
    a = joined()
    for pid in ["a", "b", "c"]:
        add(a, "role", player_id=pid, role="faithful")
    round_id = add(
        a,
        "endgame_round",
        choices=[
            {
                "player_id": p,
                "choice": "banish_again" if again and p == "a" else "endgame",
            }
            for p in ["a", "b", "c"]
        ],
    )
    resolution = add(
        a,
        "endgame_resolution",
        round_id=round_id,
        outcome="banish_again" if again else "end",
    )
    return a, resolution


def test_unanimous_end_sourced_terminal_no_automatic_role_reveal():
    a, resolution = endgame()
    terminal = add(
        a,
        "terminal",
        resolution_id=resolution,
        winner="faithful",
        survivors=["a", "b", "c"],
    )
    assert "terminal" not in project(a, 12)
    release(a, terminal)
    v = project(a, 13)
    assert v["terminal"] == {
        "source_event_id": "e12",
        "winner": "faithful",
        "survivors": ["a", "b", "c"],
    }
    assert all("role" not in p for p in v["players"])
    release(a, "e7")
    assert player(project(a, 14), "a")["role"] == "faithful"


def test_continue_banish_and_auto_end_two():
    a, resolution = endgame(True)
    release(a, resolution)
    assert project(a, 12)["facts"][-1]["data"] == {"outcome": "banish_again"}
    add(a, "banishment", player_id="c")
    auto = add(a, "endgame_resolution", outcome="end")
    terminal = add(
        a, "terminal", resolution_id=auto, winner="faithful", survivors=["a", "b"]
    )
    release(a, terminal)
    assert project(a, 16)["terminal"]["survivors"] == ["a", "b"]


@pytest.mark.parametrize(
    "case",
    [
        "contradiction",
        "missing",
        "duplicate",
        "unknown",
        "auto_three",
        "wrong_terminal",
        "double",
        "dead",
        "restricted",
        "after_end",
    ],
)
def test_invalid_endgame(case):
    a, resolution = endgame()
    choices = a["events"][9]["payload"]["choices"]
    if case == "contradiction":
        choices[0]["choice"] = "banish_again"
    elif case == "missing":
        choices.pop()
    elif case == "duplicate":
        choices[0]["player_id"] = "b"
    elif case == "unknown":
        choices[0]["player_id"] = "z"
    elif case == "auto_three":
        a["events"][10]["payload"].pop("round_id")
    elif case == "wrong_terminal":
        add(
            a,
            "terminal",
            resolution_id=resolution,
            winner="traitor",
            survivors=["a", "b", "c"],
        )
    elif case == "double":
        add(a, "endgame_resolution", round_id="e10", outcome="end")
    elif case == "after_end":
        add(a, "banishment", player_id="a")
    else:
        a = joined()
        if case == "dead":
            add(a, "banishment", player_id="c")
        else:
            add(a, "restriction", player_id="c", action="vote", start_seq=7, end_seq=20)
        add(
            a,
            "endgame_round",
            choices=[{"player_id": p, "choice": "endgame"} for p in ["a", "b", "c"]],
        )
    with pytest.raises(ContractError):
        validate_artifact(a)


FIXTURES = Path(__file__).parent / "fixtures" / "director_contract"


def cli(path, *args):
    return subprocess.run(
        [sys.executable, "-m", "traitorsim.director_contract", str(path), *args],
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_cli_canonical_and_private_errors():
    result = cli(FIXTURES / "delayed.json", "--through-seq", "5", "--view", "public")
    assert result.returncode == 0, result.stderr
    expected = {
        "schema_version": "director.view.v1",
        "session_id": "s",
        "through_seq": 5,
        "view": "public",
        "players": [{"id": "a", "name": "A", "state": "banished"}],
        "facts": [
            {
                "source_event_id": "e1",
                "kind": "join",
                "data": {"player_id": "a", "name": "A"},
            },
            {"source_event_id": "e4", "kind": "banishment", "data": {"player_id": "a"}},
        ],
    }
    assert (
        result.stdout
        == json.dumps(expected, sort_keys=True, separators=(",", ":")) + "\n"
    )
    for path, args in [
        ("invalid.json", []),
        ("duplicate-key.json", []),
        ("delayed.json", ["--viewer-id", "PRIVATE_SENTINEL", "--view", "player"]),
        ("delayed.json", ["--view", "PRIVATE_SENTINEL"]),
    ]:
        bad = cli(FIXTURES / path, "--through-seq", "5", *args)
        assert bad.returncode != 0
        assert bad.stdout == ""
        assert "PRIVATE_SENTINEL" not in bad.stderr
        assert len(bad.stderr) < 160


@pytest.mark.parametrize(
    "name", ["delayed", "refusal", "acceptance", "protection", "late-join", "endgame"]
)
def test_synthetic_fixture_views(name):
    a = json.loads((FIXTURES / f"{name}.json").read_text())
    spec = json.loads((FIXTURES / "expected.json").read_text())["fixtures"][name]
    assert a["label"] == "synthetic conformance"
    for case in reversed(spec["cases"]):
        expected = {
            "schema_version": "director.view.v1",
            "session_id": "s",
            "through_seq": case["seq"],
            "view": case["view"],
            "players": case["players"],
            "facts": [
                {"source_event_id": fid, **spec["facts"][fid]}
                for fid in case["fact_ids"]
            ],
        }
        if "terminal" in case:
            expected["terminal"] = case["terminal"]
        actual = project(a, case["seq"], case["view"], case.get("viewer_id"))
        assert actual == expected
        assert (
            project(
                json.loads(json.dumps(a)),
                case["seq"],
                case["view"],
                case.get("viewer_id"),
            )
            == expected
        )
        args = ["--through-seq", str(case["seq"]), "--view", case["view"]]
        if "viewer_id" in case:
            args += ["--viewer-id", case["viewer_id"]]
        result = cli(FIXTURES / f"{name}.json", *args)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == expected


@pytest.mark.parametrize(
    "mutate",
    [
        lambda a: a.update(possible_players=["x" * 65, "b"]),
        lambda a: a.update(possible_players=[f"p{i}" for i in range(65)]),
        lambda a: a.update(events=a["events"] * 2000),
        lambda a: a["events"][0]["payload"].update(name="x" * 81),
        lambda a: a["events"][0]["payload"].update(name=float("nan")),
        lambda a: a["events"][0].update(sequence=1.0),
        lambda a: a["events"][0].update(sequence=float("nan")),
        lambda a: a["events"][0].update(extra="PRIVATE_SENTINEL"),
        lambda a: a["events"][1]["payload"].update(
            audience={"kind": "recipients", "recipient_ids": []}
        ),
        lambda a: a["events"][1]["payload"].update(
            audience={"kind": "recipients", "recipient_ids": ["a"] * 65}
        ),
        lambda a: a["events"][1]["payload"].update(
            audience={"kind": "recipients", "recipient_ids": ["b"]}
        ),
    ],
)
def test_strict_sizes_and_atomic_rejection(mutate):
    a = joined()
    baseline = canonical_json(project(a, 6))
    bad = copy.deepcopy(a)
    mutate(bad)
    with pytest.raises(ContractError) as error:
        project(bad, 0)
    assert str(error.value) == "invalid contract"
    assert canonical_json(project(a, 6)) == baseline


@pytest.mark.parametrize("seq", [True, 1.0, -1, 7, float("nan")])
def test_invalid_seek(seq):
    with pytest.raises(ContractError):
        project(joined(), seq)


def test_construct_copy_and_extra_model_mutation_rejected():
    from traitorsim.director_contract.models import Artifact, Event

    a = validate_artifact(joined())
    for bad in [
        a.model_copy(update={"session_id": True}),
        a.model_copy(update={"unexpected": "PRIVATE_SENTINEL"}),
        Artifact.model_construct(
            **{**a.model_dump(), "events": [Event.model_construct(sequence=True)]}
        ),
    ]:
        with pytest.raises(ContractError):
            validate_artifact(bad)
    object.__setattr__(a.events[0].payload, "player_id", "unknown")
    with pytest.raises(ContractError):
        project(a, 0)


def test_no_teammate_inference_and_hidden_mutation_noninterference():
    a = joined()
    add(a, "role", player_id="a", role="traitor")
    release(a, add(a, "role", player_id="b", role="traitor"), ["b"])
    assert "role" not in player(project(a, 9, "player", "a"), "b")
    b = copy.deepcopy(a)
    b["events"][7]["event_id"] = "hidden_altered"
    b["events"][7]["payload"]["role"] = "faithful"
    b["events"][8]["payload"]["fact_id"] = "hidden_altered"
    assert canonical_json(project(a, 9)) == canonical_json(project(b, 9))
    release(a, "e8")
    release(b, "hidden_altered")
    assert canonical_json(project(a, 10)) != canonical_json(project(b, 10))


def test_partial_interval_murder_is_unsupported_not_success():
    a, _, _ = protected()
    a["events"][6]["payload"]["end_seq"] = 9  # covers attempt, not resolution
    a["events"][9]["payload"].update(outcome="successful", protection_id=None)
    with pytest.raises(ContractError):
        validate_artifact(a)


def test_auto_two_cannot_be_bypassed_by_another_banishment():
    a, _ = endgame(True)
    add(a, "banishment", player_id="c")
    add(a, "banishment", player_id="b")
    with pytest.raises(ContractError):
        validate_artifact(a)


def test_exact_eligible_round_positive_and_traitor_terminal():
    a = joined()
    for pid in ["a", "b", "c"]:
        add(a, "role", player_id=pid, role="traitor" if pid == "c" else "faithful")
    add(a, "restriction", player_id="c", action="vote", start_seq=10, end_seq=20)
    round_id = add(
        a,
        "endgame_round",
        choices=[{"player_id": pid, "choice": "endgame"} for pid in ["a", "b"]],
    )
    resolution = add(a, "endgame_resolution", round_id=round_id, outcome="end")
    terminal = add(
        a,
        "terminal",
        resolution_id=resolution,
        winner="traitor",
        survivors=["a", "b", "c"],
    )
    release(a, terminal)
    assert project(a, 14)["terminal"]["winner"] == "traitor"
    assert all("role" not in p for p in project(a, 14)["players"])


def test_model_and_input_mutation_revalidated():
    a = joined()
    m = validate_artifact(a)
    a["events"][0]["payload"]["name"] = "changed"
    assert player(project(m, 6), "a")["name"] == "A"
    object.__setattr__(m.events[0], "sequence", True)
    with pytest.raises(ContractError):
        project(m, 6)
    with pytest.raises(ContractError):
        project(joined(), 6, "player", "unknown")
