# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The running app reads ``ontology.yaml`` and ``system.yaml`` as HopsFS
holds them now. Its pod's HopsFS mount keeps the size of a file it has read,
so after the file is replaced through the dataset API the mount reads the
new content cut to the old size (:class:`StaleMount`). The app reads them
through the dataset API instead, its chat workers are given its
configuration rather than read the file, and a read that fails or does not
parse keeps the last good version in use and says so in the log and the
app's status."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auto_ontology.hopsworks import client, config, current_files, system_record
from auto_ontology.hopsworks.config import ConfigError, parse_file
from auto_ontology.hopsworks.current_files import CurrentFile, FileState

HOME = "Users/meb10000/sales-ontology"

BEFORE = b"""\
schema_version: 2
name: sales-ontology
app: sales-ontology
embedding: {mode: local, deployment: e5, model: e5, dimension: 768}
llm: {mode: local, deployment: nemotronllm, model: null}
semantic_project: {name: sales_ontology}
jobs: {ingest: sales-ontology-ingest, compile: sales-ontology-compile}
documents:
  - path: Resources/wwi
    kinds: [glossary, guide]
"""

#: ``BEFORE`` as the skill rewrites it: a vision model and one more entry.
AFTER = BEFORE.replace(
    b"model: null}", b"model: null, vision_model: openai/gpt-4o}"
) + (b"  - path: Resources/wwi/notices\n    kinds: [guide]\n    scan: true\n")


class StaleMount:
    """A long-lived pod's HopsFS mount over the files ``hopsfs`` holds: a
    file reads at the size it had when the mount first read it."""

    def __init__(self, hopsfs: dict[str, bytes]) -> None:
        self.hopsfs = hopsfs
        self.sizes: dict[str, int] = {}

    def read(self, path: Path) -> bytes:
        data = self.hopsfs[str(path)]
        return data[: self.sizes.setdefault(str(path), len(data))]


@dataclass
class DatasetApi:
    """What HopsFS holds, by project-relative path, as the dataset API
    downloads it, and the paths asked for."""

    files: dict[str, bytes] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)

    def download(self, path: str) -> bytes:
        self.asked.append(path)
        return self.files[path]


@pytest.fixture
def dataset_api(monkeypatch: pytest.MonkeyPatch) -> DatasetApi:
    api = DatasetApi()
    monkeypatch.setattr(client, "download", api.download)
    return api


@pytest.fixture
def app_pod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An app whose working directory is its system directory on the HopsFS
    mount, as the app's pod runs it, with ``BEFORE`` there when it starts."""
    mount = tmp_path / "hopsfs"
    system = mount / HOME
    system.mkdir(parents=True)
    (system / "ontology.yaml").write_bytes(BEFORE)
    monkeypatch.setattr(config, "_HOPSFS_MOUNT", mount)
    monkeypatch.setattr(current_files, "HOPSFS_MOUNT", mount)
    monkeypatch.setattr(config, "_started", None)
    monkeypatch.setattr(config, "_installed", False)
    monkeypatch.setattr(config, "_current", None)
    monkeypatch.setattr(system_record, "_current", {})
    monkeypatch.chdir(system)
    monkeypatch.delenv("ONTOLOGY_CONFIG", raising=False)
    return system


def test_a_mount_that_read_the_file_reads_its_replacement_cut_short() -> None:
    mount = StaleMount({"ontology.yaml": BEFORE})
    assert parse_file(mount.read(Path("ontology.yaml"))).vision_model is None

    mount.hopsfs["ontology.yaml"] = AFTER
    read = mount.read(Path("ontology.yaml"))

    assert read == AFTER[: len(BEFORE)] != AFTER
    # Cut through the last entry, which loses its kinds.
    with pytest.raises(ConfigError, match="kinds must name what the documents are"):
        parse_file(read)


def test_the_app_reads_the_configuration_as_the_dataset_api_holds_it_now(
    app_pod: Path, dataset_api: DatasetApi
) -> None:
    started = config.load()
    assert started.vision_model is None and len(started.documents) == 1

    dataset_api.files[f"{HOME}/ontology.yaml"] = AFTER
    (app_pod / "ontology.yaml").write_bytes(AFTER[: len(BEFORE)])

    now = config.current()

    assert now.vision_model == "openai/gpt-4o"
    assert [entry.path for entry in now.documents] == [
        "Resources/wwi",
        "Resources/wwi/notices",
    ]
    assert dataset_api.asked == [f"{HOME}/ontology.yaml"]
    assert config.load() is started
    state = config.current_state()
    assert state is not None and state.current and state.error is None
    assert state.path == str(app_pod / "ontology.yaml")


def test_a_read_that_does_not_parse_keeps_the_last_good_configuration_and_says_so(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mount = StaleMount({"ontology.yaml": BEFORE})
    mount.read(Path("ontology.yaml"))
    reads = [AFTER, mount, AFTER + b"pii_detection: true\n"]

    def reader(path: Path) -> bytes:
        found = reads[0]
        return found.read(path) if isinstance(found, StaleMount) else found

    live = CurrentFile(
        Path("ontology.yaml"),
        parse_file,
        started=lambda: parse_file(BEFORE),
        reader=reader,
        max_age=0,
    )
    assert live.get().vision_model == "openai/gpt-4o"
    good = live.state()
    assert good.current and good.read_at is not None

    mount.hopsfs["ontology.yaml"] = AFTER + b"pii_detection: true\n"
    reads.pop(0)
    with caplog.at_level(logging.WARNING):
        kept = live.get()

    assert kept.vision_model == "openai/gpt-4o" and len(kept.documents) == 2
    stale = live.state()
    assert not stale.current and stale.read_at == good.read_at
    assert stale.error is not None and stale.error.startswith("ConfigError: ")
    [warned] = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert "Cannot read ontology.yaml as it is now" in warned
    assert f"going on with the version read at {good.read_at.isoformat()}" in warned
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        live.get()
    assert not caplog.records, "a failure is logged once, not at every read"

    reads.pop(0)
    assert live.get().pii_detection is True
    assert live.state().current


def test_before_any_read_parses_the_configuration_the_app_started_with_is_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def cut(path: Path) -> bytes:
        return AFTER[: len(BEFORE)]

    live = CurrentFile(
        Path("ontology.yaml"),
        parse_file,
        started=lambda: parse_file(BEFORE),
        reader=cut,
        max_age=0,
    )
    with caplog.at_level(logging.WARNING):
        kept = live.get()

    assert len(kept.documents) == 1
    assert live.state().read_at is None and not live.state().current
    assert "going on with the version read when the process started" in caplog.text


def test_a_read_is_reused_for_a_few_seconds() -> None:
    now = [0.0]
    reads: list[Path] = []

    def reader(path: Path) -> bytes:
        reads.append(path)
        return BEFORE

    live = CurrentFile(
        Path("ontology.yaml"), parse_file, reader=reader, clock=lambda: now[0]
    )
    live.get()
    now[0] = current_files.MAX_AGE - 0.1
    live.get()
    now[0] = current_files.MAX_AGE
    live.get()

    assert len(reads) == 2


def test_a_chat_worker_is_given_the_apps_configuration_and_reads_no_file(
    app_pod: Path, dataset_api: DatasetApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auto_ontology.retrieval.semantic_chat import documents
    from auto_ontology.server.chat import worker as worker_module

    config.load()
    dataset_api.files[f"{HOME}/ontology.yaml"] = AFTER
    app = worker_module.app_config()
    assert app is not None and len(app.documents) == 2

    spawned: list[tuple] = []

    class Context:
        def Queue(self) -> object:
            return object()

        def Process(self, target, args, daemon):  # noqa: N802
            spawned.append(args)
            return type("Proc", (), {"start": lambda self: None})()

    monkeypatch.setattr(worker_module.mp, "get_context", lambda method: Context())
    worker_module.PrewarmedWorker()
    [(_, _, pinned, given)] = spawned
    assert pinned is None and given == app

    # The worker's own process: given the app's, it reads no file, even
    # through a mount that would cut it short.
    (app_pod / "ontology.yaml").write_bytes(AFTER[: len(BEFORE)])
    monkeypatch.setattr(config, "_started", None)
    monkeypatch.setattr(config, "_current", None)

    def no_read(*args: object) -> bytes:
        raise AssertionError("a chat worker read ontology.yaml")

    monkeypatch.setattr(config, "_read_started", no_read)
    monkeypatch.setattr(config, "read_current", no_read)
    config.install(given)

    assert config.load() is given and config.current() is given
    assert documents.configured() is not None


def test_the_app_reads_system_yaml_as_it_is_now_and_keeps_the_record_when_a_read_is_cut(
    app_pod: Path, dataset_api: DatasetApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(current_files, "MAX_AGE", 0)
    recorded = b"semantic_project: {id: 2052, name: sales_ontology, created: true}\n"
    (app_pod / "system.yaml").write_bytes(recorded[:20])
    dataset_api.files[f"{HOME}/system.yaml"] = recorded

    assert system_record.current_record().semantic_project() == {
        "id": 2052,
        "name": "sales_ontology",
        "created": True,
    }
    assert dataset_api.asked == [f"{HOME}/system.yaml"]

    dataset_api.files[f"{HOME}/system.yaml"] = recorded.replace(b"}", b"")
    found = system_record.current_record().semantic_project()

    assert found is not None and found["id"] == 2052
    state = system_record.current_state()
    assert state is not None and not state.current and state.error


def test_the_status_says_when_the_app_goes_on_with_an_older_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from auto_ontology.server.semantic_compilation import router as module

    for name, value in (
        ("semantic_layer_calculated", True),
        ("is_semantic_compilation_running", False),
        ("get_last_successful_run", None),
        ("get_last_failure_if_most_recent", None),
        ("get_latest_run", None),
    ):
        monkeypatch.setattr(module, name, lambda value=value: value)
    why = "ConfigError: cannot read ontology.yaml: could not find expected ':'"
    path = f"/hopsfs/{HOME}/ontology.yaml"
    monkeypatch.setattr(config, "current", lambda: None)
    monkeypatch.setattr(
        config, "current_state", lambda: FileState(path, False, None, why)
    )
    monkeypatch.setattr(system_record, "current_state", lambda: None)
    app = FastAPI()
    app.include_router(module.router, prefix="/api")

    status = TestClient(app).get("/api/semantic-compilation/status").json()

    assert status["configuration"] == [
        {"path": path, "current": False, "read_at": None, "error": why}
    ]
