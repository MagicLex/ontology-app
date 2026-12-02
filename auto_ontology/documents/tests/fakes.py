# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""The alias store's fake feature store (:mod:`auto_ontology.hopsworks.tests.
alias_fakes`) with what the documents store asks of it besides: a filtered
read of a group from the vector database, a nearest-neighbour search with a
filter, and SQL with ``WHERE`` and timestamps; and fakes of the project's
files and of an embedding model."""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from auto_ontology.documents.sources import FileInfo
from auto_ontology.hopsworks.tests import alias_fakes


@dataclass(frozen=True)
class In:
    """The values an ``isin`` filter lets through."""

    values: tuple[Any, ...]


class Feature(alias_fakes.Feature):
    def __eq__(self, value: object) -> Any:  # type: ignore[override]
        return (self.name, value)

    __hash__ = object.__hash__

    def isin(self, values: Any) -> tuple[str, In]:
        return (self.name, In(tuple(values)))


class Query:
    def __init__(self, group: FeatureGroup) -> None:
        self._group = group
        self._condition: tuple[str, Any] | None = None

    def filter(self, condition: tuple[str, Any]) -> Query:
        self._condition = condition
        return self

    def read(self, online: bool, dataframe_type: str) -> pd.DataFrame:
        frame = self._group.read(online=online, dataframe_type=dataframe_type)
        if self._condition is not None:
            name, value = self._condition
            if isinstance(value, In):
                frame = frame[frame[name].isin(value.values)]
            else:
                frame = frame[frame[name] == value]
        return frame.reset_index(drop=True)


class FeatureGroup(alias_fakes.FeatureGroup):
    """A group as hsfs hands it out: one ``get_or_create_feature_group``
    made is not saved, and the feature store does not know it, until its
    first insert."""

    def __init__(self, *args: Any, embedding_index: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.embedding_index = embedding_index
        self.searches: list[dict[str, Any]] = []
        self.saved = False

    def insert(self, frame: pd.DataFrame, **kwargs: Any) -> None:  # type: ignore[override]
        super().insert(frame, **kwargs)
        self.saved = True

    def get_feature(self, name: str) -> Feature:
        assert name in {f.name for f in self.features}, name
        return Feature(name, "string")

    def select_all(self) -> Query:
        return Query(self)

    def find_neighbors(  # type: ignore[override]
        self, vector: list[float], k: int, filter: Any = None
    ) -> list[tuple[float, list[Any]]]:
        """The ``k`` rows whose embedding is nearest ``vector`` by cosine,
        nearest first, each with the distance hsfs makes of OpenSearch's
        score for a cosine index, ``(1 + cos) / 2``: ``1 / score - 1``."""
        assert self.embedding_index is not None
        self.searches.append({"k": k, "filter": filter})
        names = [f.name for f in self.features]
        found = []
        for row in self.frame.to_dict("records"):
            if filter is not None and row[filter[0]] != filter[1]:
                continue
            score = (1 + cosine(vector, row["embedding"])) / 2
            distance = 1 / score - 1 if score else math.inf
            found.append((distance, [row[n] for n in names]))
        found.sort(key=lambda hit: hit[0])
        return found[:k]


def vector_count(group: FeatureGroup) -> int:
    """The rows the vector database holds for ``group``, failing as hsfs's
    count does on a group not saved yet."""
    if not group.saved:
        raise TypeError("unsupported operand type(s) for +: 'NoneType' and 'str'")
    return len(group.frame)


class FeatureStore(alias_fakes.FeatureStore):
    def get_or_create_feature_group(self, **kwargs: Any) -> FeatureGroup:
        key = (kwargs["name"], kwargs["version"])
        if key not in self.groups:
            self.created.append(kwargs)
            group = FeatureGroup(
                kwargs["name"],
                kwargs["version"],
                kwargs["features"],
                kwargs["primary_key"],
                embedding_index=kwargs.get("embedding_index"),
            )
            group.description = kwargs.get("description")
            self.groups[key] = group
        return self.groups[key]

    def get_feature_group(self, name: str, version: int) -> FeatureGroup | None:
        found = super().get_feature_group(name, version)
        return found if found is None or getattr(found, "saved", True) else None

    def sql(self, query: str, dataframe_type: str, online: bool) -> pd.DataFrame:
        assert online and dataframe_type == "pandas"
        self.queries.append(query)
        (table,) = re.findall(r"FROM `(\w+)_1`", query)
        group = self.groups[(table, 1)]
        with sqlite3.connect(":memory:") as connection:
            group.frame.to_sql(f"{group.name}_1", connection, index=False)
            times = [f.name for f in group.features if f.type == "timestamp"]
            return pd.read_sql_query(query, connection, parse_dates=times)


def cosine(a: Any, b: Any) -> float:
    dot = sum(float(x) * float(y) for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(float(x) ** 2 for x in a)) * math.sqrt(
        sum(float(y) ** 2 for y in b)
    )
    return dot / norm if norm else 0.0


def embedding(text: str, dimension: int = 16) -> list[float]:
    """A deterministic unit vector for ``text``: words that hash to the same
    axis pull two texts together."""
    vector = [0.0] * dimension
    for word in re.findall(r"\w+", text.lower()):
        axis = int(hashlib.sha256(word.encode()).hexdigest(), 16) % dimension
        vector[axis] += 1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


@dataclass
class Embedder:
    dimension: int = 16
    texts: list[str] = field(default_factory=list)

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.texts += texts
        return [embedding(text, self.dimension) for text in texts]


@dataclass
class Files:
    """The project's files: path to bytes and modification time."""

    files: dict[str, tuple[bytes, datetime]] = field(default_factory=dict)
    reads: list[str] = field(default_factory=list)
    unlistable: set[str] = field(default_factory=set)

    def put(self, path: str, data: bytes, when: datetime | None = None) -> None:
        self.files[path] = (data, when or datetime(2026, 12, 1, tzinfo=UTC))

    def list(self, path: str) -> list[FileInfo]:
        if path in self.unlistable:
            raise ConnectionError(f"listing {path} failed")
        return [
            FileInfo(name, len(data), when)
            for name, (data, when) in sorted(self.files.items())
            if name == path or name.startswith(path + "/")
        ]

    def read(self, path: str) -> bytes:
        self.reads.append(path)
        return self.files[path][0]
