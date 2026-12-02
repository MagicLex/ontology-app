# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""``embedding.mode: cpu`` with torch and sentence-transformers: a one-layer
BERT with random weights and a vocabulary written here, saved as a
sentence-transformers directory where a Model Registry version keeps its
files, found, copied, loaded and embedded with as on a cluster.

Skipped where torch or sentence-transformers is not installed: the ``cpu``
extra installs them (``uv sync --extra cpu``), and CI's python-app-pipeline
leg does.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
sentence_transformers = pytest.importorskip("sentence_transformers")
transformers = pytest.importorskip("transformers")

from sentence_transformers.sentence_transformer.modules import (  # noqa: E402
    Pooling,
    Transformer,
)

from auto_ontology.hopsworks import embedding_cpu  # noqa: E402
from auto_ontology.hopsworks.config import EmbeddingConfig  # noqa: E402
from auto_ontology.hopsworks.models import ModelConfigError  # noqa: E402

DIMENSION = 32
# The prefixes' words too, so that a text reads differently as a question and
# as a passage.
WORDS = "query passage : how many orders were placed an order of the customer".split()


def _save_tiny_model(target: Path) -> None:
    """A sentence-transformers directory at ``target``, as ``model.save``
    writes one."""
    scratch = target.parent / "bert"
    scratch.mkdir(parents=True)
    tokens = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *WORDS]
    vocab = {token: index for index, token in enumerate(tokens)}
    transformers.BertTokenizer(vocab=vocab).save_pretrained(scratch)
    transformers.BertModel(
        transformers.BertConfig(
            vocab_size=len(WORDS) + 5,
            hidden_size=DIMENSION,
            num_hidden_layers=1,
            num_attention_heads=2,
            intermediate_size=2 * DIMENSION,
            max_position_embeddings=64,
        )
    ).save_pretrained(scratch)
    sentence_transformers.SentenceTransformer(
        modules=[Transformer(str(scratch)), Pooling(DIMENSION)],
        device="cpu",
    ).save(str(target))


@pytest.fixture(scope="module")
def registry(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A HopsFS mount whose Model Registry holds ``tiny_bert`` version 1."""
    root = tmp_path_factory.mktemp("hopsfs")
    _save_tiny_model(root / "Models" / "tiny_bert" / "1" / "Files" / "tiny-bert")
    return root


@pytest.fixture
def mounted(
    registry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    monkeypatch.setattr(embedding_cpu, "_HOPSFS", registry)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    embedding_cpu.install(None)
    yield registry / "Models" / "tiny_bert" / "1" / "Files" / "tiny-bert"
    embedding_cpu.install(None)


def _config(**overrides: object) -> EmbeddingConfig:
    fields: dict[str, object] = {
        "mode": "cpu",
        "model": "tiny_bert",
        "model_version": 1,
        "dimension": DIMENSION,
    }
    fields.update(overrides)
    return EmbeddingConfig(**fields)  # type: ignore[arg-type]


def test_a_registry_model_embeds_as_the_cpu_deployments_predictor_does(
    mounted: Path,
) -> None:
    config = _config()
    model = embedding_cpu.start(config, embedding_cpu.check(config))
    model.wait()

    texts = ["how many orders", "an order of the customer"]
    questions = embedding_cpu.encode(texts, "query", timeout=60)
    passages = embedding_cpu.encode(texts, "passage", timeout=60)

    reference = sentence_transformers.SentenceTransformer(str(mounted), device="cpu")
    expected = reference.encode(
        [f"query: {t}" for t in texts] + [f"passage: {t}" for t in texts],
        normalize_embeddings=True,
    )
    assert np.allclose(questions + passages, expected, atol=1e-5)
    assert np.allclose(np.linalg.norm(questions, axis=1), 1.0, atol=1e-5)
    assert not np.allclose(questions[0], passages[0])
    # On a thread new to torch, as a request's or the socket's is: this
    # test's own ran torch when it built the model, before the count was set.
    counted: list[int] = []
    counting = threading.Thread(target=lambda: counted.append(torch.get_num_threads()))
    counting.start()
    counting.join()
    assert counted == [embedding_cpu.cores()]


def test_a_model_of_another_size_than_the_systems_is_refused_before_any_embedding(
    mounted: Path,
) -> None:
    config = _config(dimension=768)
    model = embedding_cpu.start(config, embedding_cpu.check(config))

    with pytest.raises(ModelConfigError, match=f"answers {DIMENSION} dimensions"):
        model.wait()
