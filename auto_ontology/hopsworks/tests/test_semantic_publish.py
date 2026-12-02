# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Publishing the system's semantic project (plan D40) against a fake
semantic project: validation as an unsaved buffer, the save with ETags, the
compile, and the three ways it fails apart (a 412, an INVALID build, an
unknown outcome)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

from auto_ontology.hopsworks import semantic_publish
from auto_ontology.hopsworks.semantic_bridge import Suggestion
from auto_ontology.hopsworks.semantic_generate import (
    GENERATED,
    Generated,
    Previous,
    Reserved,
    generate,
)
from auto_ontology.hopsworks.semantic_project import FileChanged, Project
from auto_ontology.hopsworks.semantic_publish import (
    DBT_PROJECT,
    TIME_SPINE,
    TIME_SPINE_YML,
    Clock,
    Target,
    TooLarge,
    publish,
    publish_system,
)
from auto_ontology.hopsworks.semantic_suggest import Outcome
from auto_ontology.hopsworks.system_record import SystemRecord
from auto_ontology.hopsworks.tests.fakes import STORE, FakeFeatureStore, cached_group
from auto_ontology.hopsworks.tests.semantic_fakes import (
    FakeIssue,
    FakeSemanticLayerError,
    FakeSemanticProject,
    build_graph,
    etag_of,
    wwi_model,
    wwi_schema,
)


@dataclass
class FakeClock:
    """Time that passes only when slept."""

    time: float = 0.0
    slept: list[float] = field(default_factory=list)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.time += seconds

    def now(self) -> float:
        return self.time


def _clock() -> Clock:
    fake = FakeClock()
    return Clock(fake.sleep, fake.now)


def make(names: Reserved, previous: Previous) -> Generated:
    return generate(
        wwi_schema(), reserved_names=names, previous=previous, ask=wwi_model()
    )


def _metrics(text: str) -> set[str]:
    return {m["name"] for m in (yaml.safe_load(text) or {}).get("metrics") or []}


def _saves(fake: FakeSemanticProject) -> list[tuple[Any, ...]]:
    return [call for call in fake.calls if call[0] == "save_file"]


def test_a_first_publication_validates_saves_and_compiles_the_file() -> None:
    fake = FakeSemanticProject()

    published = publish(Project(fake), make, _clock())

    assert published.valid and published.build is not None
    assert fake.files[GENERATED] == make(Reserved(), Previous()).render()
    validations = [call for call in fake.calls if call[0] == "validate"]
    assert validations == [("validate", [(GENERATED, fake.files[GENERATED])])]
    # Created only if absent: If-None-Match: *.
    assert _saves(fake) == [("save_file", GENERATED, None)]
    assert fake.current_build_id == published.build.id
    assert f"published {GENERATED} as build {published.build.id}" in published.report


def test_what_the_layer_refuses_is_left_out_and_said() -> None:
    def refuses_units(files: dict[str, str]) -> list[FakeIssue]:
        if "units" in _metrics(files.get(GENERATED, "")):
            return [
                FakeIssue(
                    "ERROR", "REFERENCE", "units is wrong", GENERATED, "metric:units"
                ),
                FakeIssue(
                    "WARNING", "UNSUPPORTED", "not yet", GENERATED, "metric:units"
                ),
            ]
        return []

    fake = FakeSemanticProject(check=refuses_units)

    published = publish(Project(fake), make, _clock())

    assert published.valid
    assert "units" not in _metrics(fake.files[GENERATED])
    assert "metric units left out: REFERENCE: units is wrong" in published.report


def test_an_error_in_a_file_people_wrote_publishes_nothing() -> None:
    def theirs(files: dict[str, str]) -> list[FakeIssue]:
        return [FakeIssue("ERROR", "YAML_SYNTAX", "bad", "models/mine.yml", None)]

    fake = FakeSemanticProject(check=theirs, files={"models/mine.yml": "metrics: ["})

    published = publish(Project(fake), make, _clock())

    assert published.build is None
    assert GENERATED not in fake.files and _saves(fake) == []
    assert published.report[-2:] == [
        "nothing published: the semantic layer refuses what the generated file "
        "cannot leave out",
        "  ERROR YAML_SYNTAX models/mine.yml: bad",
    ]


def test_names_other_files_use_are_not_taken() -> None:
    mine = "metrics:\n  - name: revenue\n    type: simple\n    label: Revenue\n"
    fake = FakeSemanticProject(files={"models/mine.yml": mine})

    publish(Project(fake), make, _clock())

    names = _metrics(fake.files[GENERATED])
    assert "revenue" not in names and "sales_order_lines_revenue" in names
    assert fake.files["models/mine.yml"] == mine


def test_a_412_on_the_save_reads_the_file_again_and_starts_over() -> None:
    before = "version: 2\n# an earlier publication\n"
    person = "version: 2\n# a person's edit while this run validated\n"
    fake = FakeSemanticProject(files={GENERATED: before})

    def someone_writes(path: str) -> None:
        fake.files[GENERATED] = person

    fake.before_save = someone_writes

    published = publish(Project(fake), make, _clock())

    assert published.valid
    assert _saves(fake) == [
        ("save_file", GENERATED, etag_of(before)),
        ("save_file", GENERATED, etag_of(person)),
    ]
    assert fake.files[GENERATED] == make(Reserved(), Previous()).render()
    assert (
        f"{GENERATED} changed while it was being published; reading it again"
        in published.report
    )


def _fails_once(fake: FakeSemanticProject) -> None:
    """The next compile is INVALID, the one after it is not: an error only
    the compile finds."""
    calls = {"n": 0}

    def check(files: dict[str, str]) -> list[FakeIssue]:
        calls["n"] += 1
        if calls["n"] == 1:
            return [FakeIssue("ERROR", "EXPR", "no column x", GENERATED, None)]
        return []

    def arm() -> None:
        fake.check = check

    fake.before_compile = arm


def test_an_invalid_build_restores_the_file_when_it_still_holds_what_was_saved() -> (
    None
):
    before = "# an earlier publication\n" + make(Reserved(), Previous()).render()
    fake = FakeSemanticProject(files={GENERATED: before})
    _fails_once(fake)

    published = publish(Project(fake), make, _clock())

    assert published.build is not None and published.build.status == "INVALID"
    assert fake.files[GENERATED] == before
    saved = etag_of(make(Reserved(), Previous.parse(before)).render())
    assert _saves(fake)[-1] == ("save_file", GENERATED, saved)
    assert [b.status for b in fake.builds] == ["INVALID", "VALID"]
    assert published.report[-1].startswith(f"{GENERATED} restored to what it held")


def test_an_invalid_build_of_an_unchanged_file_restores_nothing() -> None:
    before = make(Reserved(), Previous()).render()
    fake = FakeSemanticProject(files={GENERATED: before})
    _fails_once(fake)

    published = publish(Project(fake), make, _clock())

    assert published.build is not None and published.build.status == "INVALID"
    assert _saves(fake) == [] and fake.files[GENERATED] == before
    assert published.report[-1] == (
        f"{GENERATED} is what it was before this run: nothing to restore"
    )


def test_an_invalid_first_publication_deletes_the_file_it_made() -> None:
    fake = FakeSemanticProject()
    _fails_once(fake)

    published = publish(Project(fake), make, _clock())

    assert published.build is not None and published.build.status == "INVALID"
    assert GENERATED not in fake.files
    assert (
        "delete_file",
        GENERATED,
        etag_of(make(Reserved(), Previous()).render()),
    ) in fake.calls


def test_an_invalid_build_leaves_a_file_someone_else_changed_since() -> None:
    fake = FakeSemanticProject(files={GENERATED: "version: 2\n"})
    _fails_once(fake)
    arm = fake.before_compile

    def person_then_arm() -> None:
        fake.files[GENERATED] = "version: 2\n# a person's\n"
        assert arm is not None
        arm()

    fake.before_compile = person_then_arm

    published = publish(Project(fake), make, _clock())

    assert fake.files[GENERATED] == "version: 2\n# a person's\n"
    assert published.report[-1] == (
        f"{GENERATED} changed since this run saved it: left as it is; the project "
        "keeps serving its last valid build"
    )


def test_an_unknown_outcome_is_decided_by_the_projects_builds() -> None:
    fake = FakeSemanticProject()
    fake.compile_error = TimeoutError("read timed out")

    published = publish(Project(fake), make, _clock())

    assert published.valid and published.build is not None
    assert published.build.id == fake.builds[-1].id
    assert ("get_builds",) in fake.calls
    assert "the compile's outcome is unknown (read timed out); reading the builds" in (
        published.report
    )


def test_an_unknown_outcome_with_an_invalid_build_restores_the_file() -> None:
    before = "version: 2\n"
    fake = FakeSemanticProject(files={GENERATED: before})
    _fails_once(fake)
    fake.compile_error = ConnectionError("reset by peer")

    published = publish(Project(fake), make, _clock())

    assert published.build is not None and published.build.status == "INVALID"
    assert fake.files[GENERATED] == before


def test_an_unknown_outcome_without_a_build_leaves_the_file_for_the_next_compile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeSemanticProject()

    def compile(wait: bool = True) -> Any:
        raise TimeoutError("gateway timeout")

    monkeypatch.setattr(fake, "compile", compile)

    published = publish(Project(fake), make, _clock())

    assert published.build is None
    assert fake.files[GENERATED] == make(Reserved(), Previous()).render()
    assert published.report[-1] == (
        f"no build of {GENERATED} appeared in 180 s; the next compile decides"
    )


def test_pinned_promotes_the_first_valid_build_once() -> None:
    fake = FakeSemanticProject(mode="PINNED")
    project = Project(fake)

    first = publish(project, make, _clock())
    fake.files["models/other.yml"] = "version: 2\n"
    second = publish(project, _without(make, "units"), _clock())

    assert first.build is not None and second.build is not None
    assert [call for call in fake.calls if call[0] == "promote"] == [
        ("promote", first.build.id)
    ]
    assert fake.current_build_id == first.build.id


def _without(maker: Any, metric: str) -> Any:
    def made(names: Reserved, previous: Previous) -> Generated:
        generated = maker(names, previous)
        generated.drop_metrics({metric}, "test")
        return generated

    return made


def test_a_file_past_one_mebibyte_stops_with_that_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(semantic_publish, "MAX_FILE_BYTES", 1000)
    fake = FakeSemanticProject()

    with pytest.raises(TooLarge, match="past the 1000 bytes one definition file"):
        publish(Project(fake), make, _clock())

    assert _saves(fake) == []


def test_a_busy_validation_is_tried_again() -> None:
    fake = FakeSemanticProject()
    validate = fake.validate
    busy = {"left": 2}

    def sometimes_busy(files: Any = None) -> Any:
        if busy["left"]:
            busy["left"] -= 1
            raise FakeSemanticLayerError(429, "busy")
        return validate(files)

    fake.validate = sometimes_busy  # type: ignore[method-assign]
    clock = FakeClock()

    assert publish(Project(fake), make, Clock(clock.sleep, clock.now)).valid
    assert clock.slept == [2.0, 4.0]


# ---------------------------------------------------------------------------
# The system's semantic project
# ---------------------------------------------------------------------------


class FakeLayer:
    """The client's ``SemanticLayerApi``."""

    def __init__(self, project: FakeSemanticProject | None = None) -> None:
        self.projects: list[FakeSemanticProject] = [project] if project else []
        self.created: list[tuple[Any, ...]] = []
        self.next: FakeSemanticProject | None = None
        self.directory: Path | None = None

    def get_projects(self) -> list[FakeSemanticProject]:
        return list(self.projects)

    def get_project(self, name: str) -> FakeSemanticProject | None:
        return next((p for p in self.projects if p.name == name), None)

    def create_project(
        self, name: str, root: str, format: str, deployment_mode: str
    ) -> FakeSemanticProject:
        self.created.append((name, root, format, deployment_mode))
        assert self.directory is not None and (self.directory / DBT_PROJECT).exists()
        project = self.next or FakeSemanticProject(name, mode=deployment_mode)
        project.files.update(
            {
                path.relative_to(self.directory).as_posix(): path.read_text()
                for path in self.directory.rglob("*.yml")
            }
        )
        self.projects.append(project)
        return project


@dataclass
class FakeSuggester:
    stored: list[Suggestion] = field(default_factory=list)
    answered: list[Suggestion] = field(default_factory=list)
    runs: list[Any] = field(default_factory=list)

    def published(self, database_name: str) -> list[Suggestion]:
        return list(self.stored)

    def run(self, project: Any, database_name: str) -> Outcome:
        self.runs.append(project)
        return Outcome(list(self.answered), ["checked the questions"])


@pytest.fixture
def target(tmp_path: Path) -> Target:
    from auto_ontology.dal.tests.builders import Ontology

    build_graph(Ontology(), wwi_schema(), STORE)
    (tmp_path / "system.yaml").write_text("name: wwi\n")
    store = FakeFeatureStore()
    for table in wwi_schema().tables:
        store.add(cached_group(table.name))
    layer = FakeLayer()
    layer.directory = tmp_path / "semantic"
    return Target(
        semantic_layer=layer,
        feature_store=store,
        name="wwi_ontology",
        mode="FOLLOW",
        root="Resources/ontology/wwi/semantic",
        directory=tmp_path / "semantic",
        record=SystemRecord(tmp_path),
        system="wwi",
    )


def test_the_project_is_created_with_its_first_files_and_recorded(
    target: Target, tmp_path: Path
) -> None:
    project, report = publish_system(
        target, STORE, ask=wwi_model(), suggester=None, clock=_clock()
    )

    assert project is not None
    assert target.semantic_layer.created == [
        ("wwi_ontology", "Resources/ontology/wwi/semantic", "DBT", "FOLLOW")
    ]
    assert (target.directory / TIME_SPINE).read_text() == TIME_SPINE_YML
    assert yaml.safe_load((target.directory / DBT_PROJECT).read_text())[
        "model-paths"
    ] == ["models"]
    assert yaml.safe_load((tmp_path / "system.yaml").read_text())[
        "semantic_project"
    ] == {
        "id": 7,
        "name": "wwi_ontology",
        "root": "Resources/ontology/wwi/semantic",
        "created": True,
    }
    generated = project.sdk.files[GENERATED]
    assert generated.startswith("# Generated from the ontology of system wwi.")
    assert {"revenue", "units", "order_count", "revenue_per_order"} <= _metrics(
        generated
    )
    assert report[0] == (
        "created semantic project wwi_ontology (FOLLOW) at Resources/ontology/wwi/semantic"
    )


def test_a_metric_that_does_not_answer_once_served_leaves_the_project(
    target: Target,
) -> None:
    fake = FakeSemanticProject("wwi_ontology")
    fake.failing_metrics = {"units": "Trino refused sum(boolean)"}
    target.semantic_layer.next = fake

    project, report = publish_system(
        target, STORE, ask=wwi_model(), suggester=None, clock=_clock()
    )

    assert project is not None
    queried = [call[1]["metrics"] for call in fake.calls if call[0] == "query"]
    assert ["units"] in queried and all(request == [request[0]] for request in queried)
    assert all(call[1]["limit"] == 1 for call in fake.calls if call[0] == "query")
    final = yaml.safe_load(fake.files[GENERATED])
    lines = next(
        m for m in final["semantic_models"] if m["name"] == "sales_order_lines"
    )
    assert "units" not in {m["name"] for m in lines["measures"]}
    assert "units" not in _metrics(fake.files[GENERATED])
    assert "metric units does not answer: Trino refused sum(boolean)" in report
    assert len([b for b in fake.builds if b.status == "VALID"]) == 2


def test_the_suggested_questions_come_in_a_later_publication(target: Target) -> None:
    fake = FakeSemanticProject("wwi_ontology")
    target.semantic_layer.next = fake
    question = Suggestion(
        "revenue_by_status",
        "Revenue by order status?",
        ("revenue",),
        group_by=("order__status",),
    )
    suggester = FakeSuggester(answered=[question])

    project, report = publish_system(
        target, STORE, ask=wwi_model(), suggester=suggester, clock=_clock()
    )

    assert suggester.runs == [fake]
    saved = yaml.safe_load(fake.files[GENERATED])["saved_queries"]
    assert [q["name"] for q in saved] == ["revenue_by_status"]
    assert "published again with 1 saved queries" in report


def test_nothing_is_published_while_the_semantic_layer_is_off(target: Target) -> None:
    class Off(FakeLayer):
        def get_projects(self) -> list[FakeSemanticProject]:
            raise FakeSemanticLayerError(404, "SEMANTIC_LAYER_DISABLED")

    off = Off()
    project, report = publish_system(
        Target(**{**vars(target), "semantic_layer": off}),
        STORE,
        ask=None,
        suggester=None,
    )

    assert (project, report) == (
        None,
        ["skipped: the semantic layer is not switched on in this cluster"],
    )


def test_a_recorded_project_is_found_by_its_id_and_its_dbt_project_kept(
    target: Target,
) -> None:
    fake = FakeSemanticProject("renamed_since", files={})
    target.semantic_layer.projects.append(fake)
    target.record.record_semantic_project(7, "renamed_since", target.root, True)

    project, report = publish_system(
        target, STORE, ask=None, suggester=None, clock=_clock()
    )

    assert project is not None and project.sdk is fake
    assert target.semantic_layer.created == []
    assert (DBT_PROJECT, None) == (_saves(fake)[0][1], _saves(fake)[0][2])
    assert f"{DBT_PROJECT} was missing and is written again" in report
    assert target.record.semantic_project()["created"] is True


def test_the_rest_endpoints_stand_in_for_an_older_client() -> None:
    """A client from before HWORKS-3965 has none of the file calls."""

    class Older:
        id = 7
        name = "wwi"
        project_id = 119

    sent: list[tuple[Any, ...]] = []

    def send(method: str, path: list[Any], **options: Any) -> Any:
        sent.append((method, path, options))
        if path[-1] == "validate":
            return {
                "status": "INVALID",
                "issues": [
                    {
                        "level": "ERROR",
                        "rule": "REFERENCE",
                        "message": "m",
                        "file": GENERATED,
                        "element": "metric:x",
                    }
                ],
            }
        if method == "PUT":
            return {"path": GENERATED, "etag": "e2"}
        if path[:2] == ["semantic", "builds"]:
            return {"files": [], "relations": {}}
        if method == "GET" and path[-1] == "files":
            return {"files": [{"path": GENERATED, "size": 3, "etag": "e1"}]}
        if method == "DELETE":
            return None
        raise FakeSemanticLayerError(412)

    project = Project(Older(), send=send)

    checked = project.validate({GENERATED: "x"})
    assert (checked.status, [str(i) for i in checked.issues]) == (
        "INVALID",
        [f"ERROR REFERENCE {GENERATED} metric:x: m"],
    )
    assert project.list_files()[0].etag == "e1"
    assert project.save_file(GENERATED, "y", "e1").etag == "e2"
    project.delete_file(GENERATED, "e2")
    assert project.artifact(101) == {"files": [], "relations": {}}
    assert sent[0][:2] == (
        "POST",
        ["project", 119, "semantic", "projects", 7, "validate"],
    )
    assert sent[2][:2] == (
        "PUT",
        ["project", 119, "semantic", "projects", 7, "files", "models", "generated.yml"],
    )
    assert sent[2][2]["headers"] == {
        "content-type": "application/yaml",
        "If-Match": '"e1"',
    }
    assert sent[3][2]["headers"] == {"If-Match": '"e2"'}
    assert sent[4][:2] == ("GET", ["semantic", "builds", 101, "artifact"])

    def refused(method: str, path: list[Any], **options: Any) -> Any:
        raise FakeSemanticLayerError(412)

    with pytest.raises(FileChanged, match="changed since it was read"):
        Project(Older(), send=refused).save_file(GENERATED, "z", None)
