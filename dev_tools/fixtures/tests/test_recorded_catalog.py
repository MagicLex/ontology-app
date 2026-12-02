# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The recording the golden fixture's catalog is built from.

Needs no store and no source database. The recording is the fixture's only
input, so what is pinned here is that it holds every frame the builder reads,
and that the loader gives back the frames it was given and defaults nothing.
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd
import pytest

from dev_tools.fixtures import recorded_catalog
from dev_tools.fixtures.recorded_catalog import RecordingError


def same_frame(actual: pd.DataFrame, expected: pd.DataFrame) -> None:
    """Columns, dtypes, index and every cell with its Python type, so that a
    ``None`` is not a NaN and a ``1`` is not a ``True``."""
    assert list(actual.columns) == list(expected.columns)
    assert list(actual.dtypes) == list(expected.dtypes)
    assert type(actual.index) is type(expected.index)
    assert actual.index.equals(expected.index)
    for name in expected.columns:
        found = [(type(value), value) for value in actual[name].tolist()]
        wanted = [(type(value), value) for value in expected[name].tolist()]
        assert found == wanted, name


def _recording(frames: dict[str, pd.DataFrame]) -> dict[str, Any]:
    return {
        "database_name": "shop",
        "dialect": "postgres",
        "frames": {
            name: recorded_catalog.describe(frame, f"shop {name}")
            for name, frame in frames.items()
        },
    }


def _frames() -> dict[str, pd.DataFrame]:
    """The five frames with what the connectors' frames held: text with nulls,
    booleans, integers, text that needs escaping, and frames without rows."""
    return {
        "tables": pd.DataFrame(
            [("public", "order", "base table", None), ("public", "naïve", "view", "é")],
            columns=["table_schema", "table_name", "table_type", "description"],
        ),
        "columns": pd.DataFrame(
            [
                ("public", "order", "id", "integer", False, 1, None),
                ("public", "order", "note", 'text "quoted"', True, 2, "line\nbreak"),
            ],
            columns=[
                "table_schema",
                "table_name",
                "column_name",
                "data_type",
                "is_nullable",
                "ordinal_position",
                "description",
            ],
        ),
        "views": pd.DataFrame(
            [("public", "naïve", " SELECT 1,\n    2;")],
            columns=["table_schema", "table_name", "view_definition"],
        ),
        "pks": pd.DataFrame(
            [("public", "order", "id", 1)],
            columns=["table_schema", "table_name", "column_name", "ordinal_position"],
        ),
        "fks": pd.DataFrame(
            columns=[
                "table_schema",
                "table_name",
                "column_name",
                "referenced_schema",
                "referenced_table",
                "referenced_column",
            ]
        ),
    }


def test_a_recording_loads_as_the_frames_it_was_made_from() -> None:
    frames = _frames()
    text = recorded_catalog.dumps(_recording(frames))
    loaded = recorded_catalog.parse(text, "shop.json")
    assert (loaded.database_name, loaded.dialect) == ("shop", "postgres")
    assert list(loaded.frames) == list(recorded_catalog.FRAMES)
    for name, frame in frames.items():
        same_frame(loaded.frames[name], frame)
    assert loaded.frames["columns"]["is_nullable"].dtype == "bool"
    assert loaded.frames["columns"]["ordinal_position"].dtype == "int64"


def test_a_getter_gives_a_frame_of_its_own() -> None:
    loaded = recorded_catalog.parse(
        recorded_catalog.dumps(_recording(_frames())), "shop.json"
    )
    first = loaded.get_tables()
    first["table_name"] = "changed"
    same_frame(loaded.get_tables(), _frames()["tables"])


def test_a_recording_is_one_row_per_line() -> None:
    text = recorded_catalog.dumps(_recording(_frames()))
    assert '    ["public", "order", "id", "integer", false, 1, null],\n' in text
    assert '    ["public", "naïve", "view", "é"]\n' in text
    assert "line\\nbreak" in text


@pytest.mark.parametrize(
    "frame, why",
    [
        (pd.DataFrame({"n": [1.5]}), "no dtype for"),
        (pd.DataFrame({"n": pd.to_datetime(["2026-01-01"])}), "no dtype for"),
        (pd.DataFrame({"n": ["a", float("nan")]}), "holds str cells"),
        (pd.DataFrame({"n": ["a", 1]}), "holds str cells"),
        (pd.DataFrame({"n": ["a"]}, index=[7]), "an index of its own"),
    ],
)
def test_a_frame_the_loader_could_not_give_back_is_refused(
    frame: pd.DataFrame, why: str
) -> None:
    with pytest.raises(RecordingError, match=why):
        recorded_catalog.describe(frame, "shop tables")


# ---------------------------------------------------------------------------
# The committed recordings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("database", recorded_catalog.DATABASES)
def test_the_recording_holds_what_the_builder_reads(database: str) -> None:
    """Every frame with the columns ingest reads, and rows where the fixture
    is made of them."""
    catalog = recorded_catalog.load(database)
    assert catalog.database_name == database
    assert catalog.dialect == {"pagila": "postgres", "chinook": "sqlite"}[database]
    for name, needed in recorded_catalog.FRAMES.items():
        assert set(needed) <= set(catalog.frames[name].columns), name
    for name in ("tables", "columns", "pks", "fks"):
        assert not catalog.frames[name].empty, f"{database} has no {name}"


@pytest.mark.parametrize("database", recorded_catalog.DATABASES)
def test_the_recording_is_in_the_recorder_s_layout(database: str) -> None:
    """A file edited by hand still reads back as itself, so the next
    recording differs from it only where the catalog does."""
    text = recorded_catalog.path(database).read_text(encoding="utf-8")
    catalog = recorded_catalog.parse(text, f"{database}.json")
    again = {
        "database_name": catalog.database_name,
        "dialect": catalog.dialect,
        "frames": {
            name: recorded_catalog.describe(frame, f"{database} {name}")
            for name, frame in catalog.frames.items()
        },
    }
    assert recorded_catalog.dumps(again) == text


@pytest.mark.parametrize("database", recorded_catalog.DATABASES)
@pytest.mark.parametrize("frame", recorded_catalog.FRAMES)
def test_a_recording_without_a_frame_is_refused(database: str, frame: str) -> None:
    """Nothing is defaulted: a recording that lost a frame fails the build,
    it does not build a fixture without keys or foreign keys."""
    recording = json.loads(recorded_catalog.path(database).read_text(encoding="utf-8"))
    del recording["frames"][frame]
    with pytest.raises(RecordingError, match=f"no '{frame}' frame"):
        recorded_catalog.parse(json.dumps(recording), f"{database}.json")


@pytest.mark.parametrize("database", recorded_catalog.DATABASES)
@pytest.mark.parametrize(
    "frame, column",
    [
        (frame, column)
        for frame, columns in recorded_catalog.FRAMES.items()
        for column in columns
    ],
)
def test_a_recording_without_a_column_ingest_reads_is_refused(
    database: str, frame: str, column: str
) -> None:
    recording = json.loads(recorded_catalog.path(database).read_text(encoding="utf-8"))
    recorded = recording["frames"][frame]
    at = [name for name, _ in recorded["columns"]].index(column)
    del recorded["columns"][at]
    for row in recorded["rows"]:
        del row[at]
    with pytest.raises(RecordingError, match=f"'{frame}' frame has no"):
        recorded_catalog.parse(json.dumps(recording), f"{database}.json")


@pytest.mark.parametrize("key", ["database_name", "dialect", "frames"])
def test_a_recording_without_its_name_dialect_or_frames_is_refused(key: str) -> None:
    recording = json.loads(recorded_catalog.path("chinook").read_text(encoding="utf-8"))
    del recording[key]
    with pytest.raises(RecordingError, match=f"no {key}"):
        recorded_catalog.parse(json.dumps(recording), "chinook.json")


def test_a_cell_that_is_not_of_its_column_s_type_is_refused() -> None:
    recording = json.loads(recorded_catalog.path("chinook").read_text(encoding="utf-8"))
    recording["frames"]["pks"]["rows"][0][3] = None
    with pytest.raises(RecordingError, match="holds int cells"):
        recorded_catalog.parse(json.dumps(recording), "chinook.json")


def test_a_database_with_no_recording_is_refused() -> None:
    with pytest.raises(RecordingError, match="is missing"):
        recorded_catalog.load("northwind")
