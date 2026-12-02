# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Replay the write scenario and require the recorded store after every step.

The read golden (``test_golden.py``) pins what the reads answer on a fixed
fixture. This pins what the writes do: a scripted sequence of creates, edits,
deletes, cascades, rule replays, imports and resets, plus deliberate failures,
with the whole store observed after each one and compared with the oracle in
``golden/dal_writes.json``. Ids are compared as the objects they name,
promised orders in order, timestamps by rule, errors by type and message; see
``dev_tools/fixtures/write_golden`` for each rule.

The first step that differs is reported with a diff of its record. A record
is a delta, so the diff shows what the step did differently, not the whole
store.

**The oracle is the specification**, for the reason given on the read
golden: a record that changes because the code changed is the test working.
It was recorded on RonDB before the ontology moved to the relate store, and
the relate store replays it as it is, except for the steps in
``golden/dal_writes_graph_accepted.json``: each is a difference the relate
store makes on purpose, with the named case in ``auto_ontology/dal/tests``
that pins it. Any other difference is a bug. Do not add an entry to make a
step pass without a named case that shows the store behaves that way by
design.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from dev_tools.fixtures import binding, capture_dal_write_golden
from dev_tools.fixtures.write_golden import runner, scenario

ORACLE = capture_dal_write_golden.load_oracle()
GRAPH_ACCEPTED = capture_dal_write_golden.load_graph_accepted()
_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def replayed(request: pytest.FixtureRequest) -> runner.Replay:
    """The scenario, run against the store under test.

    Skips only when no store is configured at all, and outside CI: a write
    golden that quietly did not run is the one outcome this suite exists to
    rule out. The fixture's catalog is the recording
    (``dev_tools/fixtures/recorded_catalog.py``), so no source database is
    read.

    The scenario runs on a candidate of the session's graph, bound as a job
    for this fixture only (:mod:`dev_tools.fixtures.binding`) and discarded
    with what it holds.
    """
    if not os.environ.get("MYSQL_USER"):
        if os.environ.get("CI"):
            pytest.fail("MYSQL_* not set in CI: the write golden would not run")
        pytest.skip("MYSQL_* not set; there is no store to replay against")
    accepted = {name: entry["record"] for name, entry in GRAPH_ACCEPTED.items()}
    with binding.bound(request.getfixturevalue("_graph_session"), "golden-writes"):
        return runner.replay(ORACLE, accepted)


def test_oracle_is_recorded() -> None:
    """A missing oracle must fail loudly, not compare nothing with nothing."""
    assert ORACLE["steps"] and ORACLE["initial"], (
        "no recorded write golden in golden/dal_writes.json"
    )


def test_oracle_was_recorded_from_this_scenario() -> None:
    """The oracle's steps are the scenario's, name for name and in order.

    Needs no store, so a scenario edited away from its oracle fails everywhere.
    """
    assert [step["name"] for step in ORACLE["steps"]] == [
        step.name for step in scenario.STEPS
    ]
    assert ORACLE["meta"]["steps"] == len(scenario.STEPS)
    assert ORACLE["meta"]["error_cases"] == sum(step.fails for step in scenario.STEPS)


#: The steps of what plan revision 6 removed (D47), taken out of the scenario
#: and the oracle by name (D48).
RETIRED_STEPS = (
    "pql.",
    "import.",
    "sql_attribute.",
    "analysis.",
    "history.",
    "tag.attach.sql_attribute",
    "pii.setup.sql_attribute",
    "pii.sql_attribute_stops_reading_the_column",
    "source.",
)


def test_the_steps_of_what_plan_revision_6_removed_are_gone() -> None:
    """A step that followed a removed one and recorded what the removed step
    had changed is an accepted difference pinned here: the store does the
    same, and only the scenario before it changed."""
    assert [s.name for s in scenario.STEPS if s.name.startswith(RETIRED_STEPS)] == []
    assert not [n for n in GRAPH_ACCEPTED if n.startswith(RETIRED_STEPS)]


def test_every_step_matches_the_oracle(replayed: runner.Replay) -> None:
    assert replayed.first_difference is None, replayed.first_difference


def test_every_step_and_error_case_ran(replayed: runner.Replay) -> None:
    """The counts are the oracle's, so a replay cut short cannot pass: 141
    steps, of which 20 deliberate failures. Recorded with 194 and 35; the
    steps of what plan revision 6 removed went by name (D48): the seven of
    PQL analyses, the four of the model import, the 34 of SQL attributes,
    the analyses a person wrote in SQL and the query history, and the eight
    of the sources a connector read."""
    assert (ORACLE["meta"]["steps"], ORACLE["meta"]["error_cases"]) == (141, 20)
    assert (replayed.steps_run, replayed.errors_run) == (
        ORACLE["meta"]["steps"],
        ORACLE["meta"]["error_cases"],
    )


def test_every_accepted_difference_was_met(replayed: runner.Replay) -> None:
    """An entry whose step no longer differs is stale, and goes."""
    assert replayed.accepted_used == [
        step.name for step in scenario.STEPS if step.name in GRAPH_ACCEPTED
    ]


def _defines(path: Path, name: str) -> bool:
    tree = ast.parse(path.read_text())
    return any(
        isinstance(node, ast.FunctionDef) and node.name == name for node in tree.body
    )


@pytest.mark.parametrize("step", sorted(GRAPH_ACCEPTED))
def test_an_accepted_difference_is_a_pinned_change_of_a_step(step: str) -> None:
    """Each entry names a step of the scenario, replaces only parts of its
    record with something else, and is pinned by a named case that exists."""
    entry = GRAPH_ACCEPTED[step]
    assert set(entry) == {"record", "pinned_by", "why"}
    recorded = {found["name"]: found for found in ORACLE["steps"]}
    assert step in recorded, f"{step} is not a step of the scenario"
    parts = entry["record"]
    assert parts and set(parts) <= set(runner.ACCEPTED_PARTS)
    unchanged = [part for part in parts if parts[part] == recorded[step][part]]
    assert not unchanged, f"{step} accepts the oracle's own {unchanged}"
    path, _, case = entry["pinned_by"].partition("::")
    assert _defines(_ROOT / path, case), f"{entry['pinned_by']} does not exist"
