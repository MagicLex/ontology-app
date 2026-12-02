# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Which files the documents job reads, and which of them changed
(HWORKS-3942 plan D2, D7, D11).

The files of each ``documents`` entry are listed through the dataset API as
the member who runs the job (:class:`DatasetFiles`), a directory with its
subdirectories, and each file belongs to the most specific entry that
covers it (:func:`covered`). A file whose format the reader does not take is
left out.

Whether a file changed is decided without reading it where that is safe
(:func:`decide`): when the directory's sync keeps an index feature group
(the DLT files mode or the SharePoint sync, :class:`IndexHashes`), by the
index's content hash; otherwise by its size and modification time against
the documents row, and when those differ, by the SHA-256 of its bytes. A row
made by an older splitter (:data:`SPLIT_VERSION`) is read again.
"""

from __future__ import annotations

import hashlib
import logging
import posixpath
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Any, Protocol

from auto_ontology.documents.reader import format_of
from auto_ontology.documents.store import DocumentRow
from auto_ontology.hopsworks.config import DocumentsEntry

logger = logging.getLogger(__name__)

#: The version of the reader, splitter and redaction a documents row's
#: passages were made with; a row of another version is read again. 2 keeps
#: role e-mail addresses.
SPLIT_VERSION = 2

#: Listing page size of the dataset API.
_PAGE = 1000
#: The columns both sync indexes have (the DLT files mode and the SharePoint
#: sync), by which an index feature group is told from the others.
_INDEX_COLUMNS = {"file_id", "hopsfs_path", "content_hash"}


@dataclass(frozen=True)
class FileInfo:
    """A file of the project: its project-relative path, size in bytes and
    modification time."""

    path: str
    size: int
    modified: datetime | None


class Files(Protocol):
    def list(self, path: str) -> list[FileInfo]:
        """The files at ``path``, a file or a directory read with its
        subdirectories. Raises when it cannot be listed."""
        ...

    def read(self, path: str) -> bytes: ...


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def relative(path: str, project: str) -> str:
    """``path`` as the dataset API names it, absolute, with a scheme, or
    already project-relative, made project-relative."""
    path = re.sub(r"^[a-z]+://[^/]*", "", str(path))
    prefix = f"/Projects/{project}/"
    if path.startswith(prefix):
        path = path[len(prefix) :]
    return path.strip("/")


def _under(path: str, directory: str) -> str | None:
    """``path`` relative to ``directory``, or ``None`` when it is not in it.
    A file entry covers itself, relative as its own name."""
    if path == directory:
        return posixpath.basename(path)
    if path.startswith(directory + "/"):
        return path[len(directory) + 1 :]
    return None


def _matches(entry: DocumentsEntry, inside: str) -> bool:
    if entry.include and not any(fnmatchcase(inside, p) for p in entry.include):
        return False
    return not any(fnmatchcase(inside, p) for p in entry.exclude)


def covered(
    listings: Sequence[tuple[DocumentsEntry, Sequence[FileInfo]]],
) -> dict[str, tuple[FileInfo, DocumentsEntry]]:
    """Each readable file of the entries' listings, by path, with the entry
    it belongs to: of the entries whose path holds it and whose ``include``
    and ``exclude`` let it in, the one with the longest path."""
    found: dict[str, tuple[FileInfo, DocumentsEntry]] = {}
    for entry, files in listings:
        for info in files:
            inside = _under(info.path, entry.path)
            if inside is None or format_of(info.path) is None:
                continue
            if not _matches(entry, inside):
                continue
            before = found.get(info.path)
            if before is None or len(entry.path) > len(before[1].path):
                found[info.path] = (info, entry)
    return found


def entry_of(path: str, entries: Iterable[DocumentsEntry]) -> DocumentsEntry | None:
    """The entry the file at ``path`` belongs to, as :func:`covered` decides
    it; ``None`` when no entry covers it."""
    found = None
    for entry in entries:
        inside = _under(path, entry.path)
        if inside is None or not _matches(entry, inside):
            continue
        if found is None or len(entry.path) > len(found.path):
            found = entry
    return found


def owned(path: str, entries: Iterable[DocumentsEntry]) -> bool:
    """Whether ``path`` is at or under one of ``entries``."""
    return any(_under(path, entry.path) is not None for entry in entries)


@dataclass(frozen=True)
class Decision:
    """Whether a file is read: ``read`` when it is new or changed,
    ``unchanged`` otherwise. ``data`` and ``content_hash`` are set when the
    file was downloaded to tell."""

    action: str
    data: bytes | None = None
    content_hash: str = ""


def decide(
    info: FileInfo,
    row: DocumentRow | None,
    files: Files,
    *,
    index_hash: str | None = None,
) -> Decision:
    """Whether the file ``info`` changed since ``row`` was written. Raises
    what ``files.read`` raises."""
    current = row is not None and row.split_version == SPLIT_VERSION
    if current and index_hash:
        if row.source_hash == index_hash:
            return Decision("unchanged")
    elif (
        current
        and row.size_bytes == info.size
        and info.modified is not None
        and row.modified_at == info.modified
    ):
        return Decision("unchanged")
    data = files.read(info.path)
    digest = sha256(data)
    if current and row.content_hash == digest:
        return Decision("unchanged", data, digest)
    return Decision("read", data, digest)


# region Hopsworks


def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000, UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class DatasetFiles:
    """The project's files through its dataset API, as the member the
    process is logged in as.

    It sends the requests ``DatasetApi.list`` and ``DatasetApi.download``
    send, through the client they use, for what those calls leave out: a
    listing's sizes and times, and a download without a progress bar
    (:func:`~auto_ontology.hopsworks.client.download`).
    """

    def __init__(self, project: Any = None) -> None:
        if project is None:
            from auto_ontology.hopsworks.client import login

            project = login()
        self._project = project

    def _client(self) -> Any:
        from hopsworks_common import client

        return client._get_instance()

    def _info(self, attributes: dict[str, Any]) -> FileInfo:
        return FileInfo(
            relative(attributes["path"], self._project.name),
            int(attributes.get("size") or 0),
            _time(attributes.get("modificationTime")),
        )

    def list(self, path: str) -> list[FileInfo]:
        client = self._client()
        own = client._send_request(
            "GET", ["project", client._project_id, "dataset", path]
        )
        attributes = own.get("attributes") or {}
        if not attributes.get("dir"):
            return [self._info({**attributes, "path": path})]
        found: list[FileInfo] = []
        directories = [path]
        while directories:
            directory = directories.pop()
            offset = 0
            while True:
                page = client._send_request(
                    "GET",
                    ["project", client._project_id, "dataset", directory],
                    {
                        "action": "listing",
                        "offset": offset,
                        "limit": _PAGE,
                        "sort_by": "ID:asc",
                        "expand": "inodes",
                    },
                )
                items = page.get("items") or []
                for item in items:
                    attributes = item.get("attributes") or {}
                    if attributes.get("dir"):
                        directories.append(
                            relative(attributes["path"], self._project.name)
                        )
                    else:
                        found.append(self._info(attributes))
                offset += len(items)
                if not items or offset >= int(page.get("count") or 0):
                    break
        return sorted(found, key=lambda info: info.path)

    def read(self, path: str) -> bytes:
        from auto_ontology.hopsworks.client import download

        return download(path)


class IndexHashes:
    """The content hashes the sync index feature groups of the feature
    store hold, by project-relative path: every group with the index
    columns, its newest version, read offline. A group that cannot be read
    is logged and left out, and its files are hashed by the job."""

    def __init__(self, feature_store: Any, project: str) -> None:
        self._feature_store = feature_store
        self._project = project

    def hashes(self, directories: Sequence[str]) -> dict[str, str]:
        newest: dict[str, Any] = {}
        for group in self._feature_store.get_feature_groups() or ():
            names = {feature.name for feature in getattr(group, "features", ())}
            if not _INDEX_COLUMNS <= names:
                continue
            if group.name not in newest or group.version > newest[group.name].version:
                newest[group.name] = group
        found: dict[str, str] = {}
        for group in newest.values():
            try:
                frame = group.select(["hopsfs_path", "content_hash"]).read(
                    dataframe_type="pandas"
                )
            except Exception:
                logger.exception("Could not read the index %s", group.name)
                continue
            for record in frame.to_dict("records"):
                path = relative(record.get("hopsfs_path") or "", self._project)
                value = record.get("content_hash")
                if (
                    path
                    and value
                    and any(
                        _under(path, directory) is not None for directory in directories
                    )
                ):
                    found[path] = str(value)
        return found


# endregion
