# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""``embedding.mode: cpu`` without torch: a fake model behind the interface of
a sentence-transformers model (:class:`FakeModel`), loaded and served as the
real one is. ``test_embedding_cpu_torch.py`` loads a real one."""

from __future__ import annotations

import importlib.util
import logging
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from auto_ontology.hopsworks import client as hopsworks_client
from auto_ontology.hopsworks import embedding_cpu
from auto_ontology.hopsworks.config import EmbeddingConfig
from auto_ontology.hopsworks.embedding_cpu import BATCH, PASS_BYTES, LocalModel
from auto_ontology.hopsworks.models import ModelConfigError
from auto_ontology.utils import embedding
from auto_ontology.utils.embedding import EmbeddingModelError, EmbedParams
from auto_ontology.vectors.remote import RemoteVectors, VectorsServer
from auto_ontology.vectors.store import DimensionError
from auto_ontology.vectors.tests.support import SPACE

E5 = {"query": "query: ", "passage": "passage: "}


class FakeModel:
    """A sentence-transformers model's ``encode`` and dimension: a text's
    vector is its length and the code of its first character. With ``gate``,
    the first pass waits until it is set."""

    def __init__(self, dimension: int = 2, gate: threading.Event | None = None):
        self.dimension = dimension
        self.passes: list[list[str]] = []
        self.options: list[dict[str, Any]] = []
        self.started = threading.Event()
        self._gate = gate

    def encode(self, sentences: list[str], **options: Any) -> np.ndarray:
        self.passes.append(list(sentences))
        self.options.append(options)
        self.started.set()
        if self._gate is not None and len(self.passes) == 1:
            self._gate.wait(10)
        return np.array([[float(len(s)), float(ord(s[0]))] for s in sentences])

    def get_embedding_dimension(self) -> int | None:
        return self.dimension


def _model(
    fake: FakeModel | None = None,
    *,
    load: Callable[[], Any] | None = None,
    dimension: int = 2,
    prefixes: dict[str, str] = E5,
) -> LocalModel:
    fake = fake or FakeModel()
    return LocalModel(
        load or (lambda: fake),
        name="tiny version 1",
        prefixes=prefixes,
        dimension=dimension,
    )


def _until(condition: Callable[[], bool], seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def _no_encoder() -> Iterator[None]:
    embedding_cpu.install(None)
    yield
    embedding_cpu.install(None)


# ---------------------------------------------------------------------------
# The model in this process
# ---------------------------------------------------------------------------


def test_each_text_is_embedded_behind_its_input_types_prefix_and_normalised() -> None:
    fake = FakeModel()
    model = _model(fake)

    assert model.encode(["How many orders?"], "query") == [[23.0, ord("q")]]
    assert model.encode(["Order: an order"], "passage") == [[24.0, ord("p")]]
    assert fake.passes == [["query: How many orders?"], ["passage: Order: an order"]]
    assert fake.options[0] == {
        "batch_size": BATCH,
        "normalize_embeddings": True,
        "convert_to_numpy": True,
    }


def test_a_prefix_set_empty_is_left_out() -> None:
    fake = FakeModel()
    _model(fake, prefixes={"query": "", "passage": ""}).encode(["x"], "query")
    assert fake.passes == [["x"]]


def test_passes_are_of_texts_of_similar_size_within_the_bounds_and_in_order() -> None:
    fake = FakeModel()
    texts = [f"{'w' * (i % 97)}{i}" for i in range(200)]

    vectors = _model(fake, prefixes={"query": "", "passage": ""}).encode(
        texts, "passage"
    )

    assert vectors == [[float(len(t)), float(ord(t[0]))] for t in texts]
    assert sorted(t for p in fake.passes for t in p) == sorted(texts)
    for texts_of_pass in fake.passes:
        longest = max(len(t.encode()) for t in texts_of_pass)
        assert len(texts_of_pass) <= BATCH
        assert len(texts_of_pass) == 1 or len(texts_of_pass) * longest <= PASS_BYTES
    sizes = [max(len(t) for t in p) for p in fake.passes]
    assert sizes == sorted(sizes)


def test_a_question_goes_before_the_waiting_passes_of_a_build() -> None:
    gate = threading.Event()
    fake = FakeModel(gate=gate)
    model = _model(fake)
    model.wait()
    build = [f"text {i:03d}" for i in range(3 * BATCH)]
    built = threading.Thread(target=model.encode, args=(build, "passage"))
    built.start()
    fake.started.wait(10)

    asked: list[list[list[float]]] = []
    question = threading.Thread(
        target=lambda: asked.append(model.encode(["how many?"], "query"))
    )
    question.start()
    _until(lambda: model._short_waiting == 1)
    gate.set()
    question.join(10)
    built.join(10)

    assert len(fake.passes) == 4
    assert fake.passes[1] == ["query: how many?"]
    assert asked == [[[16.0, ord("q")]]]


def test_a_model_of_another_size_than_the_systems_is_refused_with_the_fix() -> None:
    model = _model(FakeModel(dimension=384), dimension=768)

    with pytest.raises(ModelConfigError, match="set embedding.dimension to 384"):
        model.wait()
    with pytest.raises(EmbeddingModelError, match="answers 384 dimensions"):
        model.encode(["x"], "query")


def test_a_model_that_does_not_say_its_size_is_measured() -> None:
    fake = FakeModel(dimension=2)
    fake.get_embedding_dimension = lambda: None  # type: ignore[method-assign]
    _model(fake).wait()
    assert fake.passes == [["dimension"]]


def test_a_request_during_the_load_waits_for_it_and_a_late_one_says_so() -> None:
    loading = threading.Event()
    model = _model(load=lambda: (loading.wait(10), FakeModel())[1])
    model.start()

    with pytest.raises(EmbeddingModelError, match="still loading after 0.1 s"):
        model.encode(["x"], "query", timeout=0.1)

    found: list[list[list[float]]] = []
    waiting = threading.Thread(
        target=lambda: found.append(model.encode(["x"], "query", timeout=10))
    )
    waiting.start()
    time.sleep(0.1)
    assert not found
    loading.set()
    waiting.join(10)
    assert found == [[[8.0, ord("q")]]]


def test_a_failed_load_is_an_error_for_every_request_not_a_wait() -> None:
    def fail() -> Any:
        raise OSError("No space left on device")

    model = _model(load=fail)
    with pytest.raises(OSError, match="No space left"):
        model.wait()
    with pytest.raises(EmbeddingModelError, match="did not load: No space left"):
        model.encode(["x"], "query", timeout=10)


def test_the_rss_is_logged_once_the_model_has_loaded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=embedding_cpu.__name__):
        _model().wait()
    [loaded] = [r for r in caplog.records if "Loaded the embedding model" in r.message]
    assert "tiny version 1" in loaded.message
    assert "the process's RSS is" in loaded.message


def test_a_released_model_is_loaded_again_by_the_next_request() -> None:
    loads: list[FakeModel] = []

    def load() -> FakeModel:
        loads.append(FakeModel())
        return loads[-1]

    model = _model(load=load)
    model.encode(["x"], "query")
    model.release()
    assert model._model is None

    model.encode(["y"], "query")
    assert len(loads) == 2


def test_releasing_a_model_not_loaded_does_nothing() -> None:
    loads: list[FakeModel] = []
    model = _model(load=lambda: loads.append(FakeModel()) or loads[-1])

    model.release()
    model.encode(["x"], "query")
    model.release()
    model.release()

    assert len(loads) == 1


def test_a_process_without_a_model_says_so() -> None:
    with pytest.raises(EmbeddingModelError, match="has no embedding model"):
        embedding_cpu.encode(["x"], "query", timeout=1)
    embedding_cpu.wait_until_loaded()
    embedding_cpu.release()


def test_the_torch_threads_follow_the_cgroup_cpu_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    limit = tmp_path / "cpu.max"
    monkeypatch.setattr(embedding_cpu, "_CPU_MAX", limit)
    limit.write_text("200000 100000\n")
    assert embedding_cpu.cores() == 2
    limit.write_text("50000 100000\n")
    assert embedding_cpu.cores() == 1


# ---------------------------------------------------------------------------
# embed_texts in cpu mode
# ---------------------------------------------------------------------------


def _cpu_params() -> EmbedParams:
    return EmbedParams(
        model_name="tiny/1",
        embed_invoke_url="/hopsfs/Models/tiny/1/Files",
        cpu=True,
        inference_batch_size=4,
        nim_http_max_concurrent=1,
    )


def test_embed_texts_sends_the_texts_to_the_model_by_length_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(embedding, "resolve", lambda *_: "")
    fake = FakeModel()
    embedding_cpu.install(_model(fake, prefixes={"query": "", "passage": ""}))
    texts = ["ccc", " ", "a", "bbbbbb", "dd", "e", "ffff"]

    vectors = embedding.embed_texts(texts, _cpu_params(), "passage")

    assert vectors == [
        None if not t.strip() else [float(len(t)), float(ord(t[0]))] for t in texts
    ]
    assert [t for p in fake.passes for t in p] == [
        "a",
        "e",
        "dd",
        "ccc",
        "ffff",
        "bbbbbb",
    ]


def test_embed_texts_refuses_a_vector_of_another_size_than_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        embedding, "resolve", lambda prefix, key: "768" if key == "DIMENSIONS" else ""
    )
    embedding_cpu.install(_model())
    with pytest.raises(DimensionError, match="768 were asked for"):
        embedding.embed_texts(["x"], _cpu_params(), "query")


def test_a_model_that_cannot_embed_is_not_retried_for_minutes() -> None:
    assert embedding._is_fatal(EmbeddingModelError("did not load"))


def test_cpu_mode_embeds_one_batch_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBED_CPU", "true")
    params = embedding.get_embed_params()
    assert (params.cpu, params.nim_http_max_concurrent) == (True, 1)
    assert params.inference_batch_size == embedding._DEPLOYMENT_BATCH


# ---------------------------------------------------------------------------
# A chat worker embeds with the app's model over the socket
# ---------------------------------------------------------------------------


@pytest.fixture
def served() -> Iterator[Callable[[LocalModel | None], RemoteVectors]]:
    """A chat worker's connection to an app serving ``model``."""
    servers: list[VectorsServer] = []
    remotes: list[RemoteVectors] = []

    def serve(model: LocalModel | None) -> RemoteVectors:
        embedding_cpu.install(model)
        server = VectorsServer(
            None, SPACE, embed=embedding_cpu.encode if model else None
        )
        servers.append(server)
        remotes.append(RemoteVectors(server.start()))
        return remotes[-1]

    yield serve
    for remote in remotes:
        remote.close()
    for server in servers:
        server.stop()


def test_a_worker_gets_the_apps_vectors_for_its_texts(served: Any) -> None:
    fake = FakeModel()
    remote = served(_model(fake))

    assert remote.encode(["How many orders?"], "query", timeout=10) == [
        [23.0, ord("q")]
    ]
    assert fake.passes == [["query: How many orders?"]]


def test_a_worker_started_while_the_model_loads_waits_for_it(served: Any) -> None:
    loading = threading.Event()
    model = _model(load=lambda: (loading.wait(10), FakeModel())[1])
    model.start()
    remote = served(model)

    found: list[Any] = []
    asking = threading.Thread(
        target=lambda: found.append(remote.encode(["q"], "query", timeout=10))
    )
    asking.start()
    time.sleep(0.2)
    assert not found
    loading.set()
    asking.join(10)
    assert found == [[[8.0, ord("q")]]]


def test_a_failed_load_reaches_the_worker_as_an_error_at_once(served: Any) -> None:
    def fail() -> Any:
        raise RuntimeError("model.safetensors is truncated")

    remote = served(_model(load=fail))
    started = time.monotonic()
    with pytest.raises(EmbeddingModelError, match="did not load: model.safetensors"):
        remote.encode(["q"], "query", timeout=60)
    assert time.monotonic() - started < 10


def test_an_app_without_a_model_answers_a_worker_that_asks(served: Any) -> None:
    with pytest.raises(EmbeddingModelError, match="loaded no embedding model"):
        served(None).encode(["q"], "query", timeout=1)


# ---------------------------------------------------------------------------
# Refused at start, and where the files come from
# ---------------------------------------------------------------------------


def _config(**overrides: Any) -> EmbeddingConfig:
    fields: dict[str, Any] = {
        "mode": "cpu",
        "model": "multilingual_e5_base",
        "model_version": 2,
        "dimension": 2,
    }
    fields.update(overrides)
    return EmbeddingConfig(**fields)


@pytest.fixture
def mount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty HopsFS mount, and a ``TMPDIR`` of the test's."""
    root = tmp_path / "hopsfs"
    root.mkdir()
    monkeypatch.setattr(embedding_cpu, "_HOPSFS", root)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    return root


def _save(root: Path) -> Path:
    """A registry version's files as ``model.save`` leaves a directory:
    under ``Files/<directory name>/``."""
    directory = root / "e5" / "1_Pooling"
    directory.mkdir(parents=True)
    (root / "e5" / "modules.json").write_text("[]")
    (root / "e5" / "model.safetensors").write_bytes(b"\0" * 64)
    (directory / "config.json").write_text("{}")
    return root / "e5"


def test_an_environment_without_torch_is_refused_naming_the_image_and_the_modes(
    monkeypatch: pytest.MonkeyPatch, mount: Path
) -> None:
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        embedding_cpu.importlib.util,
        "find_spec",
        lambda name, *rest: None if name == "torch" else find_spec(name, *rest),
    )
    with pytest.raises(ModelConfigError) as refused:
        embedding_cpu.check(_config())
    message = str(refused.value)
    assert "has no torch" in message
    assert "python-feature-pipeline" in message
    assert "embedding.mode to deployment" in message


def test_a_model_version_missing_from_the_registry_is_refused(
    monkeypatch: pytest.MonkeyPatch, mount: Path
) -> None:
    monkeypatch.setattr(embedding_cpu, "_PACKAGES", ())
    (mount / "Models" / "multilingual_e5_base" / "1" / "Files").mkdir(parents=True)

    with pytest.raises(ModelConfigError, match="version 2 of multilingual_e5_base"):
        embedding_cpu.check(_config())


def test_the_files_on_the_mount_are_copied_once_and_loaded_from_the_copy(
    monkeypatch: pytest.MonkeyPatch, mount: Path
) -> None:
    monkeypatch.setattr(embedding_cpu, "_PACKAGES", ())
    files = mount / "Models" / "multilingual_e5_base" / "2" / "Files"
    _save(files)

    found = embedding_cpu.check(_config())
    first = embedding_cpu._local_copy(_config(), found)
    (files / "e5" / "model.safetensors").unlink()
    again = embedding_cpu._local_copy(_config(), found)

    assert found == str(files)
    assert first == again
    assert first.is_relative_to(Path(embedding_cpu.os.environ["TMPDIR"]))
    assert (first / "e5" / "model.safetensors").stat().st_size == 64
    assert embedding_cpu._model_directory(first) == first / "e5"
    assert [p.name for p in first.parent.iterdir()] == ["2"]


def test_without_the_mount_the_files_are_downloaded_from_the_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(embedding_cpu, "_PACKAGES", ())
    monkeypatch.setattr(embedding_cpu, "_HOPSFS", tmp_path / "no-mount")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    asked: list[tuple[str, int]] = []

    def get_model(name: str, version: int) -> Any:
        asked.append((name, version))
        files = f"/Projects/p/Models/{name}/{version}/Files"
        return SimpleNamespace(
            model_files_path=files,
            download=lambda local: str(_save(Path(local)).parent),
        )

    registry = SimpleNamespace(get_model=get_model)
    monkeypatch.setattr(
        hopsworks_client,
        "login",
        lambda: SimpleNamespace(get_model_registry=lambda: registry),
    )

    found = embedding_cpu.check(_config())
    local = embedding_cpu._local_copy(_config(), found)

    assert found == "/Projects/p/Models/multilingual_e5_base/2/Files"
    assert embedding_cpu._model_directory(local) == local / "e5"
    assert asked == [("multilingual_e5_base", 2)] * 2


def test_start_makes_the_model_the_processs_with_the_configured_prefixes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeModel()
    monkeypatch.setattr(embedding_cpu, "_load", lambda config, files: fake)

    model = embedding_cpu.start(_config(query_prefix="", passage_prefix="doc: "), "x")
    embedding_cpu.wait_until_loaded()

    assert embedding_cpu.encode(["a"], "passage", timeout=1) == [[6.0, ord("d")]]
    assert embedding_cpu.encode(["a"], "query", timeout=1) == [[1.0, ord("a")]]
    assert model.name == "multilingual_e5_base version 2"
