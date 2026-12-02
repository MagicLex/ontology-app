# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The dashboard's results in a directory: where a result goes, that a file
is written once, and what a refresh and a removal leave. Needs no store and
no cluster."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from auto_ontology.infra import dashboard_files
from auto_ontology.infra.dashboard_files import DashboardFiles

TILE = "0b0e7a52-6f0c-4c53-9c0a-3f1d1f6b7a11"
OTHER = "5d1f3c9e-2a44-4f0b-8a7e-9e2b6c1d4f22"
NOON = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
MARCH = {
    "refreshed_at": "2026-12-02T12:00:00+00:00",
    "build": 100,
    "columns": ["order__status", "order_count"],
    "rows": [{"order__status": "Delivered", "order_count": 31}],
    "chart": None,
}


class Clock:
    """A clock that moves a microsecond a reading."""

    def __init__(self) -> None:
        self.at = NOON

    def __call__(self) -> datetime:
        now = self.at
        self.at += timedelta(microseconds=1)
        return now


@pytest.fixture
def files(tmp_path: Path) -> DashboardFiles:
    return DashboardFiles(tmp_path / "system", now=Clock())


def _tree(root: Path) -> list[str]:
    return sorted(
        str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()
    )


def test_a_result_is_one_file_of_its_tile_named_by_its_time(
    files: DashboardFiles,
) -> None:
    name = files.write_result(TILE, MARCH)

    microseconds = int(NOON.timestamp()) * 1_000_000
    assert name.startswith(f"{microseconds:016d}-")
    assert _tree(files.root) == [f"dashboard/{TILE}/{name}.json"]
    assert files.read_result(TILE, name) == MARCH
    stored = (files.root / "dashboard" / TILE / f"{name}.json").read_text("utf-8")
    assert json.loads(stored) == MARCH


def test_a_refresh_writes_a_new_file_and_never_an_old_one_again(
    files: DashboardFiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = files.write_result(TILE, MARCH)
    before = (files.root / "dashboard" / TILE / f"{first}.json").stat()
    renamed: list[tuple[str, str]] = []
    rename = os.rename

    def recording(source: Path, target: Path) -> None:
        renamed.append((Path(source).name, Path(target).name))
        rename(source, target)

    monkeypatch.setattr(dashboard_files.os, "rename", recording)
    second = files.write_result(TILE, {**MARCH, "build": 101})

    assert second > first, "a later result sorts after an earlier one"
    [(temporary, final)] = renamed
    assert temporary.startswith(".tmp-") and final == f"{second}.json"
    after = (files.root / "dashboard" / TILE / f"{first}.json").stat()
    assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)
    assert files.read_result(TILE, first) == MARCH
    assert files.read_result(TILE, second)["build"] == 101


def test_keeping_one_result_deletes_the_tile_s_others_only(
    files: DashboardFiles,
) -> None:
    first = files.write_result(TILE, MARCH)
    second = files.write_result(TILE, MARCH)
    other = files.write_result(OTHER, MARCH)
    under_way = files.root / "dashboard" / TILE / ".tmp-0123456789abcdef"
    under_way.write_text("{")

    files.keep_only(TILE, second)

    assert _tree(files.root) == sorted(
        [
            f"dashboard/{TILE}/.tmp-0123456789abcdef",
            f"dashboard/{TILE}/{second}.json",
            f"dashboard/{OTHER}/{other}.json",
        ]
    )
    assert files.read_result(TILE, first) is None
    files.keep_only("9e2b6c1d-2a44-4f0b-8a7e-5d1f3c9e4f22", second)


def test_a_removed_tile_leaves_nothing_and_reads_as_no_result(
    files: DashboardFiles,
) -> None:
    name = files.write_result(TILE, MARCH)
    kept = files.write_result(OTHER, MARCH)

    files.remove_tile(TILE)
    files.remove_tile(TILE)

    assert _tree(files.root) == [f"dashboard/{OTHER}/{kept}.json"]
    assert files.read_result(TILE, name) is None


@pytest.mark.parametrize("tile_id", ["../chats", "", "not-a-uuid", TILE.upper()])
def test_an_id_that_is_not_a_uuid_names_no_directory(
    files: DashboardFiles, tile_id: str
) -> None:
    with pytest.raises(ValueError, match="uuid"):
        files.write_result(tile_id, MARCH)
    with pytest.raises(ValueError, match="uuid"):
        files.remove_tile(tile_id)
    assert not files.root.exists()


def test_a_name_that_is_not_a_result_s_reads_no_file(files: DashboardFiles) -> None:
    files.write_result(TILE, MARCH)

    with pytest.raises(ValueError, match="result"):
        files.read_result(TILE, "../../chats/secret")


def test_the_results_are_reached_only_once_installed(tmp_path: Path) -> None:
    with pytest.raises(dashboard_files.DashboardFilesNotInstalledError):
        dashboard_files.files()

    installed = DashboardFiles(tmp_path)
    dashboard_files.install(installed)
    try:
        assert dashboard_files.files() is installed
    finally:
        dashboard_files.install(None)
