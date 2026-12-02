# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The results of the dashboard's tiles, as files.

A tile's row is in RonDB (``dashboard_tiles``: its title, its query, how it
is charted, where it came from). What its query returned is a file beside
the chat files::

    dashboard/<tile id>/<UTC microseconds>-<result id>.json

**A file is written once.** A refresh writes a new file, under a temporary
name in the tile's directory and renamed, and the tile's row then names it;
the files the row no longer names are removed after that. A path is never
written again: a HopsFS mount keeps the size of a path it has read
(:mod:`auto_ontology.store.files`). A tile is removed with its directory.

**The files hold data.** Their directory is the one the chat files are in
(:func:`auto_ontology.hopsworks.ontology_store.chat_files`), in the owner's
home and never the project's copy. Nothing here logs what a file holds.

The app installs its store at start (:func:`install`); the dashboard reaches
it through :func:`files`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_DASHBOARD = "dashboard"
_TEMPORARY = ".tmp-"

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_TILE_ID = re.compile(_UUID)
#: A result's name, its file's without ``.json``: sixteen digits of UTC
#: microseconds, which last until the year 2286, and a uuid.
_RESULT = re.compile(rf"\d{{16}}-{_UUID}")

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class DashboardFilesNotInstalledError(RuntimeError):
    """Nothing told this process where the dashboard's results are."""


class DashboardFiles:
    """The tiles' results under ``root``, a directory of this machine or of
    a mount, created when the first result is written. Every method may be
    called from any thread.

    ``now`` is the clock a result's name is read from.
    """

    def __init__(
        self, root: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self.root = root
        self._now = now

    def _tile(self, tile_id: str) -> Path:
        # The id is a directory name, and comes from a request.
        if not _TILE_ID.fullmatch(tile_id):
            raise ValueError("a tile id is a uuid")
        return self.root / _DASHBOARD / tile_id

    def write_result(self, tile_id: str, result: dict[str, Any]) -> str:
        """Keep ``result``, JSON-ready values, as a new result of the tile
        and return its name, which :meth:`read_result` takes. It is kept
        once this returns.

        Raises ``ValueError`` for an id that is not a uuid, and what the
        file system raises; a temporary file may then be left in the tile's
        directory, which nothing takes for a result.
        """
        directory = self._tile(tile_id)
        microseconds = (self._now() - _EPOCH) // timedelta(microseconds=1)
        name = f"{microseconds:016d}-{uuid.uuid4()}"
        directory.mkdir(parents=True, exist_ok=True)
        temporary = directory / f"{_TEMPORARY}{uuid.uuid4().hex}"
        temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        os.rename(temporary, directory / f"{name}.json")
        return name

    def read_result(self, tile_id: str, name: str) -> dict[str, Any] | None:
        """The result of the tile kept as ``name``, or ``None`` when there
        is none: the tile was removed, or its file is gone.

        Raises ``ValueError`` for an id that is not a uuid or a name
        :meth:`write_result` did not return.
        """
        directory = self._tile(tile_id)
        if not _RESULT.fullmatch(name):
            raise ValueError("not the name of a result")
        try:
            text = (directory / f"{name}.json").read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        return json.loads(text)

    def keep_only(self, tile_id: str, name: str) -> None:
        """Delete the tile's results other than ``name``: those a refresh
        replaced. A temporary file is left alone, since a write may be
        under way.

        Raises ``ValueError`` for an id that is not a uuid.
        """
        directory = self._tile(tile_id)
        try:
            found = os.listdir(directory)
        except FileNotFoundError:
            return
        for entry in found:
            stem = entry.removesuffix(".json")
            if entry.endswith(".json") and _RESULT.fullmatch(stem) and stem != name:
                try:
                    os.unlink(directory / entry)
                except FileNotFoundError:
                    pass

    def remove_tile(self, tile_id: str) -> None:
        """Delete every result of the tile; nothing when it has none.

        Raises ``ValueError`` for an id that is not a uuid.
        """
        try:
            shutil.rmtree(self._tile(tile_id))
        except FileNotFoundError:
            pass


_installed: DashboardFiles | None = None


def install(files: DashboardFiles | None) -> None:
    """Make ``files`` this process's dashboard results; ``None`` removes
    them."""
    global _installed
    _installed = files


def files() -> DashboardFiles:
    """This process's dashboard results.

    Raises :class:`DashboardFilesNotInstalledError` before :func:`install`,
    as in a job, which keeps no dashboard.
    """
    if _installed is None:
        raise DashboardFilesNotInstalledError(
            "no dashboard files are installed: the app installs them at start, "
            "and a test asks for the dashboard_directory fixture"
        )
    return _installed
