# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Embeddings in this process, on CPU (``embedding.mode: cpu``).

The model is a sentence-transformers directory saved in the project's Model
Registry, ``embedding.model`` at ``embedding.model_version``, and a pod holds
one copy of it. The app loads it at its start and embeds with it for its own
routes and for its chat workers, which send their texts over the socket they
search the app's vectors through (:mod:`auto_ontology.vectors.remote`) and
never load it. A job loads it at its start, before it takes the pipeline
lease, and releases it when its pipeline ends; the documents job loads it
on its first text, so a run that finds nothing changed never does.

It embeds as the CPU deployment's predictor does (the hops-ontology skill's
``embedding_predictor.py``): each text behind its input type's prefix,
``embedding.query_prefix`` or ``embedding.passage_prefix``; L2-normalised; in
passes of at most :data:`BATCH` texts and :data:`PASS_BYTES` padded bytes of
texts sorted by length; one pass at a time, and a request of at most
:data:`BATCH` texts, such as a question, before the waiting passes of a
longer one.

The model's files are copied from the HopsFS mount to local disk once and
loaded from there, or downloaded from the Model Registry where there is no
mount. Not loaded in place: hopsfs-go-mount opens a file with direct I/O
unless its page cache is switched on, and the kernel then refuses the shared
memory map safetensors reads weights through.

``torch`` and ``sentence_transformers`` are imported only when the model
loads; an environment without them is refused at start (:func:`check`).
"""

from __future__ import annotations

import gc
import importlib.util
import logging
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

from auto_ontology.hopsworks.models import ModelConfigError
from auto_ontology.store.files import copy_tree
from auto_ontology.utils.embedding import EmbeddingModelError, InputType

if TYPE_CHECKING:
    from auto_ontology.hopsworks.config import EmbeddingConfig

logger = logging.getLogger(__name__)

#: Most texts in a forward pass.
BATCH = 32
#: Most padded bytes in a pass, its texts times its longest one: such a pass
#: takes e5-base on 2 cores just under a second, which is what a question
#: waits at most behind a build.
PASS_BYTES = 2048

_HOPSFS = Path("/hopsfs")
#: The container's CPU limit, cgroup v2.
_CPU_MAX = Path("/sys/fs/cgroup/cpu.max")
#: The packages the mode imports, as the image installs them.
_PACKAGES = ("torch", "sentence_transformers")


class Encoder(Protocol):
    """What embeds this process's texts in cpu mode: the model it loaded, or
    in a chat worker the app's, over the socket."""

    def encode(
        self, texts: list[str], input_type: InputType, *, timeout: float | None
    ) -> list[list[float]]:
        """One vector per text, in order. Raises
        :class:`~auto_ontology.utils.embedding.EmbeddingModelError` when the
        model did not load, or is still loading after ``timeout`` seconds."""
        ...


class SentenceModel(Protocol):
    """What the mode calls of a ``sentence_transformers.SentenceTransformer``,
    which a test's fake model has as well."""

    def encode(
        self,
        sentences: list[str],
        *,
        batch_size: int,
        normalize_embeddings: bool,
        convert_to_numpy: bool,
    ) -> Any: ...

    def get_embedding_dimension(self) -> int | None: ...


def passes(sizes: Sequence[int]) -> Iterator[list[int]]:
    """The texts of each forward pass, as indexes into ``sizes``, the texts'
    sizes in bytes, in ascending size: at most :data:`BATCH` texts whose count
    times the largest is within :data:`PASS_BYTES`, and at least one."""
    order = sorted(range(len(sizes)), key=sizes.__getitem__)
    start = 0
    for end in range(1, len(order) + 1):
        if (
            end == len(order)
            or end - start == BATCH
            or (end - start + 1) * sizes[order[end]] > PASS_BYTES
        ):
            yield order[start:end]
            start = end


def cores() -> int:
    """Whole cores of the container's CPU limit, at least one; without a
    limit, the CPUs the process may run on. Torch otherwise starts a thread
    per core of the node."""
    try:
        quota, period = _CPU_MAX.read_text().split()
        if quota != "max":
            return max(1, int(float(quota) / float(period)))
    except (OSError, ValueError):
        pass
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def _rss() -> str:
    try:
        with open("/proc/self/statm") as statm:
            pages = int(statm.read().split()[1])
    except (OSError, ValueError, IndexError):
        return "unknown"
    return f"{pages * os.sysconf('SC_PAGE_SIZE') / 2**20:.0f} MiB"


class LocalModel:
    """The model this process loads with ``load``, on a thread of its own,
    and embeds with, one pass at a time. ``name`` names it in messages,
    ``prefixes`` holds each input type's prefix, and ``dimension`` is the size
    of the system's vectors, which the model's must be. Any thread may call
    it."""

    def __init__(
        self,
        load: Callable[[], SentenceModel],
        *,
        name: str,
        prefixes: Mapping[str, str],
        dimension: int,
    ) -> None:
        self.name = name
        self._load = load
        self._prefixes = dict(prefixes)
        self._dimension = dimension
        #: Guards the load's state: the next four.
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loaded = threading.Event()
        self._model: SentenceModel | None = None
        self._error: BaseException | None = None
        # One pass at a time: the passes share the cores, and a tokenizer is
        # not safe across threads.
        self._turns = threading.Condition()
        self._busy = False
        self._short_waiting = 0

    def start(self) -> None:
        """Start loading the model unless it is loaded or loading; returns at
        once."""
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(
                target=self._run, name="embedding-model", daemon=True
            )
            self._thread.start()

    def wait(self) -> None:
        """Until the model has loaded, starting the load unless it is under
        way. Raises what the load raised: :class:`ModelConfigError` for a
        model whose vectors are not of the system's size."""
        self.start()
        self._loaded.wait()
        if self._error is not None:
            raise self._error

    def encode(
        self, texts: list[str], input_type: InputType, *, timeout: float | None = None
    ) -> list[list[float]]:
        """One L2-normalised vector per text, in order, after waiting up to
        ``timeout`` seconds for the model to load. Raises
        :class:`EmbeddingModelError` when it did not load or is still
        loading."""
        model = self._ready(timeout)
        prefix = self._prefixes[input_type]
        prefixed = [prefix + text for text in texts]
        short = len(prefixed) <= BATCH
        vectors: list[list[float]] = [[] for _ in prefixed]
        for part in passes([len(text.encode()) for text in prefixed]):
            encoded = self._pass(model, [prefixed[i] for i in part], short)
            for i, vector in zip(part, np.asarray(encoded).tolist(), strict=True):
                vectors[i] = vector
        return vectors

    def release(self) -> None:
        """Drop the model once no pass runs, so that its memory goes back
        unless something else holds it; the next :meth:`encode` loads it
        again. Does nothing to a model never loaded or released already."""
        with self._lock:
            if self._thread is None:
                return
        self._loaded.wait()
        with self._turns:
            self._turns.wait_for(lambda: not self._busy)
            with self._lock:
                self._thread = None
                self._loaded = threading.Event()
                self._model = None
                self._error = None
        gc.collect()
        logger.info(
            "Released the embedding model %s: the process's RSS is %s",
            self.name,
            _rss(),
        )

    def _run(self) -> None:
        started = time.monotonic()
        try:
            model = self._load()
            found = model.get_embedding_dimension()
            if found is None:
                found = len(self._encoded(model, ["dimension"])[0])
            if found != self._dimension:
                raise ModelConfigError(
                    f"the embedding model {self.name} answers {found} dimensions "
                    f"and embedding.dimension is {self._dimension}: set "
                    f"embedding.dimension to {found}, which empties and rebuilds "
                    "the system's vectors, or name the model the system was "
                    "built with"
                )
        except BaseException as error:
            logger.error("The embedding model %s did not load: %s", self.name, error)
            self._error = error
        else:
            self._model = model
            logger.info(
                "Loaded the embedding model %s in %.1f s: the process's RSS is %s",
                self.name,
                time.monotonic() - started,
                _rss(),
            )
        finally:
            self._loaded.set()

    def _ready(self, timeout: float | None) -> SentenceModel:
        self.start()
        if not self._loaded.wait(timeout):
            raise EmbeddingModelError(
                f"the embedding model {self.name} is still loading after {timeout:g} s"
            )
        model = self._model
        if model is None:
            raise EmbeddingModelError(
                f"the embedding model {self.name} did not load: {self._error}"
            )
        return model

    def _pass(self, model: SentenceModel, texts: list[str], short: bool) -> Any:
        with self._turns:
            if short:
                self._short_waiting += 1
            try:
                self._turns.wait_for(
                    lambda: not self._busy and (short or not self._short_waiting)
                )
            finally:
                if short:
                    self._short_waiting -= 1
            self._busy = True
        try:
            return self._encoded(model, texts)
        finally:
            with self._turns:
                self._busy = False
                self._turns.notify_all()

    @staticmethod
    def _encoded(model: SentenceModel, texts: list[str]) -> Any:
        return model.encode(
            texts, batch_size=BATCH, normalize_embeddings=True, convert_to_numpy=True
        )


_encoder: Encoder | None = None


def install(encoder: Encoder | None) -> None:
    """Make ``encoder`` what :func:`encode` embeds with in this process, or
    nothing."""
    global _encoder
    _encoder = encoder


def encode(
    texts: list[str], input_type: InputType, *, timeout: float | None
) -> list[list[float]]:
    """``texts`` embedded by this process's encoder (:func:`install`). Raises
    :class:`EmbeddingModelError` when it has none, or it cannot embed."""
    encoder = _encoder
    if encoder is None:
        raise EmbeddingModelError(
            "embedding.mode is cpu and this process has no embedding model: the "
            "app and the jobs load it at start, a chat worker asks the app's"
        )
    return encoder.encode(texts, input_type, timeout=timeout)


def wait_until_loaded() -> None:
    """Until the model this process loads has loaded; at once in a process
    that loads none. Raises what the load raised."""
    if isinstance(_encoder, LocalModel):
        _encoder.wait()


def release() -> None:
    """Drop the model this process loaded, if any: a job's, once its pipeline
    no longer embeds."""
    if isinstance(_encoder, LocalModel):
        _encoder.release()


def check(config: EmbeddingConfig) -> str:
    """Refuse a cpu mode this process cannot run, naming the fix: torch or
    sentence-transformers missing from its environment, or the model version
    missing from the project's Model Registry. Returns where the version's
    files are."""
    missing = [name for name in _PACKAGES if importlib.util.find_spec(name) is None]
    if missing:
        raise ModelConfigError(
            "embedding.mode cpu loads the embedding model in this process, and "
            f"its environment has no {' or '.join(missing)}: run the system in "
            "an environment of python-feature-pipeline from a Hopsworks release "
            "that carries torch and sentence-transformers, or set "
            "embedding.mode to deployment, for the project's CPU embedding "
            "deployment, or to gateway"
        )
    files = _files(config)
    if files is None:
        raise ModelConfigError(
            f"version {config.model_version} of {config.model} is not in this "
            "project's Model Registry: save the sentence-transformers model "
            f"directory there as a Python model named {config.model}, or set "
            "embedding.model and embedding.model_version to a model that is "
            "there, or embedding.mode to another mode"
        )
    return files


def start(config: EmbeddingConfig, files: str, *, now: bool = True) -> LocalModel:
    """Make the model ``config`` names, whose version's files are at
    ``files`` (:func:`check`), this process's, and with ``now`` start
    loading it; returns at once. Without ``now`` the first text
    :func:`encode` embeds loads it."""
    model = LocalModel(
        lambda: _load(config, files),
        name=f"{config.model} version {config.model_version}",
        prefixes={"query": config.query_prefix, "passage": config.passage_prefix},
        dimension=config.dimension,
    )
    install(model)
    if now:
        model.start()
    return model


def _files(config: EmbeddingConfig) -> str | None:
    """The version's files: their directory on the HopsFS mount, or without
    the mount their path in the Model Registry; ``None`` when the version is
    not there."""
    if _HOPSFS.is_dir():
        mounted = (
            _HOPSFS / "Models" / str(config.model) / str(config.model_version) / "Files"
        )
        return str(mounted) if mounted.is_dir() else None
    model = _registry_model(config)
    return None if model is None else str(model.model_files_path)


def _registry_model(config: EmbeddingConfig) -> Any:
    from auto_ontology.hopsworks.client import login

    return login().get_model_registry().get_model(config.model, config.model_version)


def _load(config: EmbeddingConfig, files: str) -> SentenceModel:
    import torch
    from sentence_transformers import SentenceTransformer

    threads = cores()
    # A thread takes the count on its first torch operation, so the passes
    # run on it from whichever thread calls: nothing in the app or a job runs
    # torch before this.
    torch.set_num_threads(threads)
    directory = _model_directory(_local_copy(config, files))
    logger.info(
        "Loading the embedding model from %s on %d CPU thread(s)", directory, threads
    )
    return SentenceTransformer(str(directory), device="cpu", local_files_only=True)


def _local_copy(config: EmbeddingConfig, files: str) -> Path:
    """The version's files on local disk, copied there once per pod. A
    version's files never change, so a copy finished under its name is
    reused."""
    target = (
        Path(os.environ.get("TMPDIR", "/tmp"))
        / "ontology-embedding-model"
        / str(config.model)
        / str(config.model_version)
    )
    if target.is_dir():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    incoming = target.parent / f".tmp-{uuid.uuid4().hex}"
    started = time.monotonic()
    try:
        if Path(files).is_dir():
            copy_tree(Path(files), incoming)
        else:
            model = _registry_model(config)
            if model is None:
                raise ModelConfigError(
                    f"version {config.model_version} of {config.model} left this "
                    "project's Model Registry while the process started"
                )
            model.download(str(incoming))
        incoming.rename(target)
    except BaseException:
        shutil.rmtree(incoming, ignore_errors=True)
        raise
    size = sum(path.stat().st_size for path in target.rglob("*") if path.is_file())
    logger.info(
        "Copied the embedding model's files, %.0f MiB, from %s in %.1f s",
        size / 2**20,
        files,
        time.monotonic() - started,
    )
    return target


def _model_directory(root: Path) -> Path:
    """The sentence-transformers directory under ``root``: the shallowest
    holding a ``modules.json``, else ``root``, as the predictor finds it."""
    found = sorted(root.glob("**/modules.json"), key=lambda path: len(str(path)))
    return found[0].parent if found else root
