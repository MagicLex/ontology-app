# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What the jobs record in the system's ``system.yaml`` (plan D49).

Under ``sources``, each Trino catalog and each mounted feature group the
system uses, with whether the system created it or found it; under
``semantic_project``, the system's semantic project by its id and root::

    sources:
      catalogs:
        - {catalog: proj__sales_mysql, data_source: sales_mysql, created: true}
      mounts:
        - {feature_group: sales_orders, version: 1, id: 1043,
           data_source: sales_mysql, table: ontmount.sales_orders, created: true}
    semantic_project:
      {id: 2052, name: sales_ontology, root: Resources/ontology/sales/semantic,
       created: true}
    documents:
      writes:
        - {feature_group: sales_documents, version: 1}

Under ``documents``, the feature groups the documents job writes, which
teardown deletes as it deletes every group a system ``writes``.

Teardown deletes only what was created, and finds the semantic project by its
id; the stage extends only the mounts it created. The file is changed as every writer of it changes it
(``hopsworks.cli.system_doc``): under its directory's write lock, read, changed,
written to a temporary file and renamed only while it is still the version
read. A system whose ``system.yaml`` is not where ``ontology.yaml`` is, as
when the job downloaded its configuration, records nothing and says so once.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import socket
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import yaml

from auto_ontology.hopsworks.current_files import CurrentFile, FileState

logger = logging.getLogger(__name__)

FILE = "system.yaml"
SEMANTIC_PROJECT = "semantic_project"
_WRITE_LOCK = ".system.yaml.lock"
_STALE_WRITE_LOCK = 30.0
_ATTEMPTS = 5


class SystemRecord:
    """The ``sources`` block of ``system.yaml`` in ``directory``. ``read``
    gives the document its reads see, by default the file through the
    mount, read anew each time."""

    def __init__(
        self, directory: Path, read: Callable[[], dict[str, Any]] | None = None
    ) -> None:
        self._path = directory / FILE
        self._read = read
        self._warned = False

    def created_mounts(self) -> set[tuple[str, int]]:
        """``(feature group, version)`` of every mount the system created."""
        return {
            (str(mount["feature_group"]), int(mount["version"]))
            for mount in self._block().get("mounts") or ()
            if mount.get("created")
        }

    def recorded_mounts(self) -> set[tuple[str, int]]:
        """``(feature group, version)`` of every mount the system recorded,
        created or found."""
        return {
            (str(mount["feature_group"]), int(mount["version"]))
            for mount in self._block().get("mounts") or ()
        }

    def catalog(self, name: str, data_source: str, created: bool) -> None:
        self._keep(
            "catalogs",
            {"catalog": name, "data_source": data_source, "created": created},
            ("catalog",),
        )

    def mount(
        self,
        name: str,
        version: int,
        feature_group_id: int,
        data_source: str,
        table: str,
        created: bool,
    ) -> None:
        self._keep(
            "mounts",
            {
                "feature_group": name,
                "version": version,
                "id": feature_group_id,
                "data_source": data_source,
                "table": table,
                "created": created,
            },
            ("feature_group", "version"),
        )

    def documents_groups(self, names: list[str], version: int) -> None:
        """Record the documents job's feature groups under ``documents``
        ``writes``, where teardown deletes the groups a system writes
        (HWORKS-3942 plan D4, HWORKS-3744 D49)."""
        if not self._exists():
            return

        def change(doc: dict[str, Any]) -> None:
            block = doc.get("documents")
            if not isinstance(block, dict):
                block = doc["documents"] = {}
            writes = block.setdefault("writes", [])
            known = {(str(e.get("feature_group")), e.get("version")) for e in writes}
            for name in names:
                if (name, version) not in known:
                    writes.append({"feature_group": name, "version": version})

        _update(self._path, change)

    def semantic_project(self) -> dict[str, Any] | None:
        """The recorded semantic project: ``id``, ``name``, ``root`` and
        ``created``; ``None`` before one is recorded."""
        found = self._document().get(SEMANTIC_PROJECT)
        return dict(found) if isinstance(found, dict) else None

    def record_semantic_project(
        self, project_id: int, name: str, root: str, created: bool
    ) -> None:
        """Record the system's semantic project; one recorded as created
        stays created."""
        if not self._exists():
            return

        def change(doc: dict[str, Any]) -> None:
            before = doc.get(SEMANTIC_PROJECT) or {}
            doc[SEMANTIC_PROJECT] = {
                "id": project_id,
                "name": name,
                "root": root,
                "created": created
                or (bool(before.get("created")) and before.get("id") == project_id),
            }

        _update(self._path, change)

    def _document(self) -> dict[str, Any]:
        if self._read is not None:
            return self._read()
        return _parsed(_text(self._path))

    def _block(self) -> dict[str, Any]:
        return self._document().get("sources") or {}

    def _exists(self) -> bool:
        if self._path.is_file():
            return True
        if not self._warned:
            logger.warning(
                "%s does not exist; the catalogs, mounts and semantic project are not "
                "recorded",
                self._path,
            )
            self._warned = True
        return False

    def _keep(self, kind: str, entry: dict[str, Any], key: tuple[str, ...]) -> None:
        """Add ``entry`` to the ``kind`` list, or update the one with its
        ``key``; one that says ``created`` stays created."""
        if not self._exists():
            return

        def change(doc: dict[str, Any]) -> None:
            entries = doc.setdefault("sources", {}).setdefault(kind, [])
            for stored in entries:
                if all(stored.get(part) == entry[part] for part in key):
                    created = bool(stored.get("created")) or entry["created"]
                    stored.update(entry, created=created)
                    return
            entries.append(entry)

        _update(self._path, change)


def _text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None


def _parsed(text: str | None) -> dict[str, Any]:
    """``system.yaml``'s text as a document, empty for no file. Raises
    ``ValueError`` for text that is not a YAML mapping, as a file cut short
    can be."""
    document = (yaml.safe_load(text) if text else None) or {}
    if not isinstance(document, dict):
        raise ValueError(f"{FILE} does not hold a mapping")
    return document


def _sha256(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def _update(path: Path, change: Callable[[dict[str, Any]], None]) -> None:
    """Apply ``change`` to the document at ``path`` as ``system_doc.update``
    does. Raises ``RuntimeError`` when the file kept changing under it."""
    for _ in range(_ATTEMPTS):
        with _write_lock(path.parent):
            text = _text(path)
            doc = (yaml.safe_load(text) if text else None) or {}
            change(doc)
            new = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=100)
            fd, tmp = tempfile.mkstemp(
                dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
                    out.write(new)
                    out.flush()
                    os.fsync(out.fileno())
                if _sha256(_text(path)) == _sha256(text):
                    os.replace(tmp, path)
                    return
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(tmp)
    raise RuntimeError(f"{path} kept changing while it was being written")


@contextlib.contextmanager
def _write_lock(directory: Path, wait: float = 15.0) -> Iterator[None]:
    path = directory / _WRITE_LOCK
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            with contextlib.suppress(FileNotFoundError):
                if time.time() - path.stat().st_mtime > _STALE_WRITE_LOCK:
                    path.unlink()
                    continue
            if time.monotonic() > deadline:
                raise RuntimeError(f"{path} is held by another writer") from None
            time.sleep(0.05)
            continue
        os.write(fd, f"auto-ontology@{socket.gethostname()}:{os.getpid()}".encode())
        os.close(fd)
        break
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


def configured_record() -> SystemRecord:
    """The record of the system the process runs for."""
    from auto_ontology.hopsworks.config import system_directory

    return SystemRecord(system_directory())


_current_lock = threading.Lock()
_current: dict[Path, CurrentFile[dict[str, Any]]] = {}


def current_record() -> SystemRecord:
    """The record of the system the process runs for as the running app
    reads it: ``system.yaml`` as HopsFS holds it now, through the dataset
    API (:mod:`~auto_ontology.hopsworks.current_files`), since the jobs and
    the skill replace it while the app runs. A read that fails or does not
    parse leaves the last one that parsed in use, and before any did, an
    empty record, which finds the semantic project by its name."""
    from auto_ontology.hopsworks.config import system_directory

    directory = system_directory()
    path = directory / FILE
    with _current_lock:
        if path not in _current:
            _current[path] = CurrentFile(
                path, lambda data: _parsed(data.decode("utf-8"))
            )
        found = _current[path]

    def read() -> dict[str, Any]:
        try:
            return found.get()
        except Exception:
            return {}

    return SystemRecord(directory, read)


def current_state() -> FileState | None:
    """How :func:`current_record` last read ``system.yaml``; ``None`` before
    it did in this process."""
    from auto_ontology.hopsworks.config import system_directory

    with _current_lock:
        found = _current.get(system_directory() / FILE)
    return found.state() if found is not None else None
