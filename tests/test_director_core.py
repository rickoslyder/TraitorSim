"""Offline synthetic replay contract tests; never import the game engine."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from traitorsim.events.schemas import GameEvent
from traitorsim.director import compile_round, project_frame
from traitorsim.director.models import DirectorRound

FIXTURE = Path(__file__).parent / "fixtures/director/synthetic.jsonl"
TIMES = [
    0,
    7999,
    8000,
    19999,
    20000,
    29999,
    30000,
    33999,
    34000,
    37999,
    38000,
    44999,
    45000,
    49999,
    50000,
    54000,
    58000,
    61999,
    62000,
    64000,
    64999,
    65000,
]


def raw():
    return [json.loads(line) for line in FIXTURE.read_text().splitlines()]


def compile_data(data=None, day=None):
    return compile_round(
        [GameEvent.model_validate(x) for x in (raw() if data is None else data)],
        "demo",
        day,
    )


def frame(r, t, pov="faithful", viewer=None):
    return project_frame(r, pov, t, viewer).model_dump(mode="json", exclude_none=True)


def test_vertical_deterministic_and_roundtrip():
    r = compile_data()
    assert r == compile_data()
    assert DirectorRound.model_validate_json(r.model_dump_json()) == r
    assert r.duration_ms == 65000
    assert [b.start_ms for b in r.beats] == [0, 8000, 20000, 30000, 38000, 50000]
    assert r.beats[2].source_event_ids == ["demo:event:000001"]
    assert r.beats[2].depends_on == ["deliberation"]
    assert frame(r, 8000)["messages"] == ["Individual accusations not recorded"]
    assert len(r.atmosphere.slots) == 3
    assert r.atmosphere.max_cost_usd == 1.20
    assert all(
        s.duration_ms == 5000 and s.status == "not_rendered" for s in r.atmosphere.slots
    )
    for t in TIMES:
        for pov, viewer in [("faithful", None), ("traitor", "a"), ("omniscient", None)]:
            assert frame(r, t, pov, viewer) == frame(r, t, pov, viewer)
    assert frame(r, 65000)["murder"] == {
        "player_id": "d",
        "source_event_id": "demo:event:000003",
    }


def test_entire_frame_hidden_victim_noninterference():
    other = raw()
    other[3]["payload"]["player_id"] = "b"
    a, b = compile_data(), compile_data(other)
    for t in TIMES:
        # Different retained groups may disclose membership after 54000.
        # Within-group equality/cardinality is exhaustively covered in the
        # integration every-candidate regression; earlier gates stay intact.
        if t < 54000:
            assert json.dumps(frame(a, t), sort_keys=True) == json.dumps(
                frame(b, t), sort_keys=True
            )
        if t < 45000:
            for pov, viewer in [("traitor", "a"), ("omniscient", None)]:
                assert frame(a, t, pov, viewer) == frame(b, t, pov, viewer)


def test_entire_frame_hidden_roles_and_vote_noninterference():
    changed = raw()
    changed[0]["payload"]["players"][0]["role"] = "faithful"
    changed[0]["payload"]["players"][1]["role"] = "traitor"
    for t in TIMES:
        assert frame(compile_data(), t) == frame(compile_data(changed), t)
    changed = raw()
    changed[1]["payload"]["votes"] = {
        "a": "e",
        "b": "e",
        "c": "e",
        "d": "e",
        "e": "b",
        "f": "e",
    }
    changed[1]["payload"]["vote_counts"] = {"e": 5, "b": 1}
    changed[2]["payload"]["player_id"] = "e"
    for t in TIMES:
        if t < 20000:
            assert frame(compile_data(), t) == frame(compile_data(changed), t)


def test_reveal_policy_and_editorial_breakfast():
    r = compile_data()
    for t in TIMES:
        f = frame(r, t)
        assert "role" not in f["players"][0]
        assert ("vote" in f) == (t >= 20000)
        assert ("banishment" in f) == (t >= 30000)
        assert ("murder" in f) == (t >= 62000)
        assert ("role" in f["players"][2]) == (t >= 34000)
        if 50000 <= t < 62000:
            assert f["breakfast"]["pending_ids"] == (
                ["a", "b", "d", "e", "f"] if t < 54000 else ["d", "e", "f"]
            )
            assert f["breakfast"]["arrived_ids"] == ([] if t < 54000 else ["a", "b"])
            assert f["players"][3]["state"] == "alive"
            assert (
                f["breakfast"]["label"]
                == "Editorial arrival staging (order not recorded)"
            )
    assert "murder" not in frame(r, 44999, "traitor", "a")
    assert frame(r, 45000, "traitor", "a")["murder"]["player_id"] == "d"
    assert frame(r, 0, "traitor", "a")["players"][0]["role"] == "traitor"
    assert "role" not in frame(r, 0, "traitor", "a")["players"][1]
    data = raw()
    data[2]["payload"]["role_revealed"] = False
    assert "role" not in frame(compile_data(data), 65000)["players"][2]
    data[2]["payload"].pop("role")
    assert "role" not in frame(compile_data(data), 65000)["players"][2]


@pytest.mark.parametrize("time", [-1, 65001, True, 1.5, "0"])
def test_invalid_times(time):
    with pytest.raises(ValueError):
        project_frame(compile_data(), "faithful", time)


@pytest.mark.parametrize(
    "pov,viewer",
    [
        ("traitor", None),
        ("traitor", "b"),
        ("traitor", "missing"),
        ("bad", None),
        ("faithful", "missing"),
    ],
)
def test_invalid_viewers(pov, viewer):
    with pytest.raises(ValueError):
        project_frame(compile_data(), pov, 0, viewer)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.pop(),
        lambda d: d[3].update(session_id="other"),
        lambda d: d.append(copy.deepcopy(d[2])),
        lambda d: d[0]["payload"]["players"].append(
            copy.deepcopy(d[0]["payload"]["players"][0])
        ),
        lambda d: d[3]["payload"].update(player_id="unknown"),
        lambda d: d[3]["payload"].update(player_id="c"),
        lambda d: d[3]["payload"].update(player_id="a"),
        lambda d: d[1]["payload"]["vote_counts"].update(c=4),
        lambda d: d[1]["payload"]["vote_counts"].update(c=True),
        lambda d: d[1]["payload"]["vote_counts"].update(c=-1),
        lambda d: d[1]["payload"]["votes"].update(a="unknown"),
        lambda d: d[1]["payload"]["votes"].pop("a"),
        lambda d: d[2]["payload"].update(player_id="b"),
        lambda d: d[0]["payload"]["players"][0].update(role="wizard"),
        lambda d: d[2]["payload"].update(role="traitor"),
        lambda d: d[1]["payload"].update(winner="b"),
    ],
)
def test_invalid_rounds(mutation):
    data = raw()
    mutation(data)
    with pytest.raises(ValueError):
        compile_data(data)


def test_tie_is_not_invented():
    data = raw()
    data[1]["payload"]["votes"] = {
        "a": "c",
        "b": "c",
        "c": "b",
        "d": "b",
        "e": "c",
        "f": "b",
    }
    data[1]["payload"]["vote_counts"] = {"c": 3, "b": 3}
    data[1]["payload"]["random_resolution"] = True
    with pytest.raises(ValueError):
        compile_data(data)


def test_missing_roles_fail_closed():
    data = raw()
    for p in data[0]["payload"]["players"]:
        p.pop("role")
    r = compile_data(data)
    assert all(p.role is None for p in r.players)
    with pytest.raises(ValueError):
        project_frame(r, "traitor", 0, "a")


def test_previous_day_eliminations_and_no_resurrection():
    data = raw()
    later = copy.deepcopy(data[1:])
    for event in later:
        event["day"] = 2
    later[0]["payload"]["votes"] = {"a": "b", "b": "e", "e": "b", "f": "b"}
    later[0]["payload"]["vote_counts"] = {"b": 3, "e": 1}
    later[1]["payload"]["player_id"] = "b"
    later[2]["payload"]["player_id"] = "e"
    data.extend(later)
    r = compile_data(data)
    assert r.day == 2
    assert r.alive_at_start == ["a", "b", "e", "f"]
    assert frame(r, 0)["players"][2]["state"] == "banished"
    assert frame(r, 0)["players"][3]["state"] == "murdered"
    assert frame(r, 50000)["breakfast"]["pending_ids"] == ["a", "e", "f"]
    data[-1]["payload"]["player_id"] = "d"
    with pytest.raises(ValueError):
        compile_data(data)


def test_verified_explicit_tie_resolution():
    data = raw()
    data[1]["payload"].update(
        votes={"a": "c", "b": "c", "c": "b", "d": "b", "e": "c", "f": "b"},
        vote_counts={"c": 3, "b": 3},
        random_resolution=True,
        tie_resolution={
            "method": "random_draw",
            "tied_ids": ["b", "c"],
            "selected_id": "c",
        },
    )
    assert compile_data(data).vote.winner == "c"
    data[1]["payload"]["tie_resolution"]["tied_ids"] = ["c", "e"]
    with pytest.raises(ValueError):
        compile_data(data)


def test_single_candidate_breakfast_rejected():
    data = raw()
    data[0]["payload"]["players"] = [
        {"id": "a", "name": "Ada"},
        {"id": "b", "name": "Bo"},
    ]
    data[0]["payload"].pop("num_traitors")
    data[0]["payload"]["total_players"] = 2
    data[1]["payload"].update(
        votes={"a": "b", "b": "a"},
        vote_counts={"a": 1, "b": 1},
        random_resolution=True,
        tie_resolution={
            "method": "random_draw",
            "tied_ids": ["a", "b"],
            "selected_id": "b",
        },
    )
    data[2]["payload"] = {"player_id": "b"}
    data[3]["payload"] = {"player_id": "a"}
    with pytest.raises(ValueError):
        compile_data(data)


def constrained_data(roles, count=1):
    data = raw()
    for p in data[0]["payload"]["players"]:
        p["role"] = roles.get(p["id"])
    if count is None:
        data[0]["payload"].pop("num_traitors")
    else:
        data[0]["payload"]["num_traitors"] = count
    return data


@pytest.mark.parametrize("case", ["sole_victim", "zero", "spent", "reveal_over", "reveal_under"])
def test_role_constraints_reject_impossible_murder(case):
    data = constrained_data({})
    if case == "sole_victim":
        data = constrained_data({p: "faithful" for p in "abcef"})
    elif case == "zero":
        data[0]["payload"]["num_traitors"] = 0
    elif case == "spent":
        data[2]["payload"].update(role="traitor", role_revealed=False)
    elif case == "reveal_over":
        data[0]["payload"]["players"][0]["role"] = "traitor"
        data[2]["payload"]["role"] = "traitor"
    else:
        data[0]["payload"]["num_traitors"] = 6
    with pytest.raises(ValueError):
        compile_data(data)


@pytest.mark.parametrize("count", [1, None])
def test_role_constraints_distinct_unknown_attacker_and_no_disclosure(count):
    data = constrained_data({p: "faithful" for p in "bcef"}, count)
    original = copy.deepcopy(data)
    r = compile_data(data)
    assert data == original
    assert [p.role for p in r.players if p.id in "ad"] == [None, None]
    assert r.events[0].payload["players"] == original[0]["payload"]["players"]
    for pov in ["omniscient", "faithful"]:
        for t in TIMES:
            public = json.loads(project_frame(r, pov, t).model_dump_json())
            assert all("role" not in p for p in public["players"] if p["id"] in "ad")
    with pytest.raises(ValueError):
        project_frame(r, "traitor", 0, "a")


@pytest.mark.parametrize("count", [1, None])
def test_role_constraints_absent_count_still_requires_distinct_attacker(count):
    data = constrained_data({p: "faithful" for p in "abcef"}, count)
    with pytest.raises(ValueError):
        compile_data(data)


@pytest.mark.parametrize("revealed", [True, False])
def test_role_constraints_historical_unknowns_and_evidence(revealed):
    data = constrained_data({}, 2)
    data[2]["payload"].update(role="traitor", role_revealed=revealed)
    later = copy.deepcopy(data[1:])
    for e in later:
        e["day"] = 2
    later[0]["payload"] = {"votes": {"a":"b", "b":"e", "e":"b", "f":"b"}, "vote_counts": {"b":3, "e":1}}
    later[1]["payload"] = {"player_id":"b"}  # unknown eliminated player can be faithful
    later[2]["payload"] = {"player_id":"e"}
    r = compile_data(data + later)
    assert all(p.role is None for p in r.players)
    for pov in ["faithful", "omniscient"]:
        before = frame(compile_data(data + later, day=1), 0, pov)
        assert all("role" not in p for p in before["players"])
        public = frame(r, 65000, pov)
        assert all("role" not in p for p in public["players"] if p["id"] != "c")
        assert ("role" in public["players"][2]) == revealed
    later[1]["payload"].update(role="traitor", role_revealed=False)
    with pytest.raises(ValueError):
        compile_data(data + later)


def test_role_constraints_later_evidence_rechecks_historical_attacker_pool():
    data = constrained_data({p: "faithful" for p in "aef"})
    data[2]["payload"] = {"player_id": "c"}  # historically unknown, not presumed traitor
    later = copy.deepcopy(data[1:3])
    for e in later:
        e["day"] = 2
    later[0]["payload"] = {"votes": {"a":"b", "b":"e", "e":"b", "f":"b"}, "vote_counts": {"b":3, "e":1}}
    later[1]["payload"] = {"player_id":"b", "role":"traitor", "role_revealed":False}
    # The earlier attacker may now be eliminated; do not demand it live forever.
    r = compile_data(data + later)
    assert r.day == 1 and all(p.role is None for p in r.players if p.id in "bcd")
    later[1]["payload"]["role"] = "faithful"
    # The count remains satisfiable via c, but c was already dead at murder.
    with pytest.raises(ValueError, match="no possible living traitor"):
        compile_data(data + later)


def test_role_constraints_forged_impossible_source_revalidated():
    from traitorsim.director.compiler import validate_round
    from traitorsim.director.models import InputEvent
    r = compile_data()
    data = constrained_data({}, 0)
    forged = r.model_copy(update={"events": [InputEvent.model_validate(e) for e in data]})
    with pytest.raises(ValueError, match="traitor"):
        validate_round(forged)


def test_no_murder_after_last_verified_traitor_banished():
    data = raw()
    data[0]["payload"]["players"][0]["role"] = "faithful"
    data[0]["payload"]["players"][2]["role"] = "traitor"
    data[2]["payload"]["role"] = "traitor"
    with pytest.raises(ValueError):
        compile_data(data)


def test_banished_traitor_viewer_loses_access():
    data = raw()
    data[0]["payload"]["players"][2]["role"] = "traitor"
    data[0]["payload"]["num_traitors"] = 2
    data[2]["payload"]["role"] = "traitor"
    r = compile_data(data)
    assert project_frame(r, "traitor", 29999, "c").pov == "traitor"
    with pytest.raises(ValueError):
        project_frame(r, "traitor", 30000, "c")


def test_default_serialization_omits_unrevealed_fields():
    f = json.loads(project_frame(compile_data(), "faithful", 0).model_dump_json())
    assert "role" not in f["players"][0]
    assert "vote" not in f and "murder" not in f and "banishment" not in f


def test_tampered_private_artifact_rejected():
    r = compile_data()
    tampered = r.model_copy(update={"coverage_gaps": ["spoiler"]})
    with pytest.raises(ValueError):
        project_frame(tampered, "faithful", 0)
    r.players[0].__dict__["portrait_token"] = "traitor-secret"
    with pytest.raises(ValueError):
        project_frame(r, "faithful", 0)


def test_unknown_candidate_metadata_rejected_not_exposed():
    data = raw()
    data[3]["payload"]["candidate_scores"] = {"e": 0.9}
    with pytest.raises(ValueError):
        compile_data(data)


def test_game_end_outcome_validation():
    data = raw()
    data.append(
        {
            "session_id": "demo",
            "timestamp": "fixed",
            "type": "game_ended",
            "day": 1,
            "phase": "ended",
            "payload": {"winner": "faithful"},
        }
    )
    with pytest.raises(ValueError):
        compile_data(data)
    data[-1]["payload"] = {
        "winner": "traitor",
        "survivors": ["Ada", "Bo", "Eli", "Flo"],
    }
    assert compile_data(data).day == 1
    data[-1]["payload"]["survivors"].append("Cy")
    with pytest.raises(ValueError):
        compile_data(data)


def test_duplicate_phase_lifecycle_rejected():
    data = raw()
    phase = dict(data[1], type="phase_changed", payload={"phase": "round_table"})
    data[1:1] = [phase, copy.deepcopy(phase)]
    with pytest.raises(ValueError):
        compile_data(data)


def test_hidden_banishment_role_noninterference():
    data = raw()
    data[0]["payload"]["players"][2]["role"] = "traitor"
    data[0]["payload"]["num_traitors"] = 2
    data[2]["payload"]["role"] = "traitor"
    for t in TIMES:
        if t < 34000:
            assert frame(compile_data(), t) == frame(compile_data(data), t)


def test_phase_and_lifecycle_validation():
    data = raw()
    data[1]["phase"] = "breakfast"
    with pytest.raises(ValueError):
        compile_data(data)
    data = raw()
    data[2], data[3] = data[3], data[2]
    with pytest.raises(ValueError):
        compile_data(data)
    with pytest.raises(ValueError):
        compile_data(day=2)
    with pytest.raises(ValueError):
        compile_data(day=True)


@pytest.mark.parametrize(
    "field,value",
    [("day", True), ("day", -1), ("day", "1"), ("timestamp", None), ("extra", "bad")],
)
def test_raw_envelope_strict(tmp_path, field, value):
    data = raw()
    data[0][field] = value
    source = tmp_path / "events.jsonl"
    source.write_text("".join(json.dumps(e) + "\n" for e in data))
    assert (
        cli(
            "compile",
            "--events",
            source,
            "--session",
            "demo",
            "--output",
            "out.json",
            cwd=tmp_path,
        ).returncode
        != 0
    )
    assert not (tmp_path / "out.json").exists()


def cli(*args, cwd=None):
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    return subprocess.run(
        [sys.executable, "-m", "traitorsim.director.cli", *map(str, args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


def test_cli_roundtrip_and_no_overwrite(tmp_path):
    source = tmp_path / "events.jsonl"
    source.write_text(FIXTURE.read_text())
    output = tmp_path / "round.json"
    result = cli(
        "compile",
        "--events",
        source,
        "--session",
        "demo",
        "--output",
        output,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    before = output.read_bytes()
    assert (
        cli(
            "compile",
            "--events",
            source,
            "--session",
            "demo",
            "--output",
            output,
            cwd=tmp_path,
        ).returncode
        != 0
    )
    assert output.read_bytes() == before
    assert (
        cli(
            "compile",
            "--events",
            source,
            "--session",
            "demo",
            "--output",
            source,
            cwd=tmp_path,
        ).returncode
        != 0
    )
    result = cli(
        "frame",
        "--input",
        output,
        "--pov",
        "faithful",
        "--time-ms",
        65000,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["murder"]["player_id"] == "d"


@pytest.mark.parametrize(
    "badline", ["{bad}", "", '{"type":"new_event"}', '{"a":1,"a":2}', "NaN"]
)
def test_malformed_jsonl_fails(tmp_path, badline):
    source = tmp_path / "bad.jsonl"
    source.write_text(FIXTURE.read_text() + badline + "\n")
    output = tmp_path / "out.json"
    assert (
        cli(
            "compile",
            "--events",
            source,
            "--session",
            "demo",
            "--output",
            output,
            cwd=tmp_path,
        ).returncode
        != 0
    )
    assert not output.exists()


def test_cli_path_bounds(tmp_path):
    source = tmp_path / "events.jsonl"
    source.write_text(FIXTURE.read_text())
    for path in ["../escape.json", "/tmp/director-escape.json"]:
        assert (
            cli(
                "compile",
                "--events",
                source,
                "--session",
                "demo",
                "--output",
                path,
                cwd=tmp_path,
            ).returncode
            != 0
        )
    (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    assert (
        cli(
            "compile",
            "--events",
            source,
            "--session",
            "demo",
            "--output",
            tmp_path / "link/out.json",
            cwd=tmp_path,
        ).returncode
        != 0
    )
