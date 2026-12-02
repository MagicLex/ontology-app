# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The sources stage: the first stage of the ingest job (plan D36).

For each ``data_source`` entry of ``ontology.yaml``:

1. The catalog. The project's Trino catalog created from the data source, or
   one created now and waited for until a statement on it succeeds, which is
   the test (its status lags it). On a cluster with static catalogs the stage
   stops with the time of Trino's next restart; with dynamic ones it waits a
   few minutes, unless the cluster requires an administrator to approve each
   catalog. A member who may not create a catalog, a Data scientist, stops the
   stage with what a Data owner has to do.
2. The tables, listed through the REST paths that take only the data
   source's name.
3. Keys, before mounting, since a feature group's key cannot change. The
   source's declared keys through the catalog's query pass-through, one fixed
   statement per source type, which Trino gives to Data owners only: a
   refusal is no key, not a failure. Else the Platform Intelligence model's
   suggestion where it is on, else a column named like a key. A candidate is
   kept only when a probe shows it unique and never null.
4. The mount: a table without a feature group gets one, its features named
   after its columns with Trino's types (``DESCRIBE``, never a preview of rows,
   which fails for a whole table on some column types), no statistics, and an
   event time only for a date or timestamp column the PII rules do not flag.
   A mount the system created (``system.yaml``) gains the columns the source
   gained; a changed type or declared key stops the stage, since it needs a
   new version of the feature group. A mount it found is read as it is.

With ``tables: all`` a data source's listing leaves out what ``exclude``
matches and, in the project's own online database, the tables that hold no
data of the project's (:class:`NotData`): an app's, an agent's, the
platform's. There a feature group's online table is not mounted: the
feature groups are read through their offline tables, as the
``feature_groups`` entry reads them, and ``tables: all`` over that database
stands for ``feature_groups: all`` where ``ontology.yaml`` has no
``feature_groups`` entry (:meth:`SourcesStage.implied`). A table named in a
list that is a feature group's online table is read as that feature group.

The ``feature_groups`` entry reads the picked feature groups, or with
``all`` every feature group of the feature store: cached, stream and
external, an external one through its data source's catalog, found or
created as for a ``data_source`` entry. A feature group a ``data_source``
entry reads is read there only. The job runs the stage before it takes the
writer's lease, so a wait for a catalog never holds the ontology's writer.

Every statement here is one the fork authors; the source's own login is never
read (:mod:`auto_ontology.hopsworks.feature_groups`).
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from fnmatch import fnmatchcase
from dataclasses import dataclass, field
from typing import Any, Protocol

import pandas as pd

from auto_ontology.hopsworks.bindings import (
    DIALECT,
    Catalog,
    catalog_of,
    mounted_schema,
    table_relation,
)
from auto_ontology.hopsworks.config import (
    DataSourceEntry,
    FeatureGroupsEntry,
    SourceEntry,
)
from auto_ontology.hopsworks.feature_groups import (
    EXTERNAL,
    AppTables,
    CatalogRefused,
    Feature,
    FeatureGroupInfo,
    PlatformIntelligenceOff,
    TableListing,
)
from auto_ontology.hopsworks.mount import (
    Table,
    _feature_names,
    cut,
    feature_group_name,
    valid_name,
)
from auto_ontology.utils.sql_identifiers import quoted_identifier

logger = logging.getLogger(__name__)

#: How long the stage waits for a new catalog to answer a statement.
CATALOG_WAIT_SECONDS = 300
CATALOG_POLL_SECONDS = 10
#: Rows of a table sent to the Platform Intelligence model with
#: ``describe_tables``, as Hopsworks' own preview does.
DESCRIBE_SAMPLE_ROWS = 50

_DATE_TYPE = re.compile(r"^(date|timestamp)\b", re.IGNORECASE)

#: The tables of Hopsworks agents and deployments, which no registry lists:
#: the A2A task store's ``agent_a2a_*`` (``A2ATables``), the agents' memory,
#: feedback and evaluation feature groups ``agent_*``, their online tables
#: and the memory's companion tables, and the tracing feature groups
#: ``otel_*`` and ``serving_traces`` (``TracingStoreFacade``).
_AGENT_TABLES = re.compile(r"^(?:agent_|otel_|serving_traces(?:_\d+)?$)")
#: What the platform keeps in every online database
#: (``OnlineTableQuotaController.PLATFORM_TABLES``).
_PLATFORM_TABLES = frozenset({"online_ingestion_result", "kafka_offsets"})
#: The prefix every table of an app that manages its database carries
#: (``AppTablesController.tablePrefix``): what stands in for the apps'
#: registry when it cannot be read.
_APP_TABLE = re.compile(r"^app_[a-z0-9_]+__")


class SourceStopped(RuntimeError):
    """The stage cannot go on with a source; the message says what is needed."""


@dataclass(frozen=True)
class ForeignKey:
    """A declared foreign key between two feature groups of one source."""

    table: str
    columns: tuple[str, ...]
    referenced_table: str
    referenced_columns: tuple[str, ...]


@dataclass
class SourceOutcome:
    """One entry, ready to ingest: its feature groups with their features."""

    schema: str
    #: The entry as its catalog schema records it.
    record: dict[str, Any]
    groups: list[FeatureGroupInfo] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)


class Statements(Protocol):
    def execute(self, sql: str) -> pd.DataFrame: ...


class Record(Protocol):
    def created_mounts(self) -> set[tuple[str, int]]: ...

    def recorded_mounts(self) -> set[tuple[str, int]]: ...

    def catalog(self, name: str, data_source: str, created: bool) -> None: ...

    def mount(
        self,
        name: str,
        version: int,
        feature_group_id: int,
        data_source: str,
        table: str,
        created: bool,
    ) -> None: ...


@dataclass(frozen=True)
class _Key:
    kind: str
    table: tuple[str | None, str]
    columns: tuple[str, ...]
    referenced: tuple[str | None, str] | None = None
    referenced_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class NotData:
    """The tables of a project's online database that hold no data of the
    project's. ``apps`` is ``None`` when the apps' registry could not be
    read, and an app's prefix then stands in for it."""

    apps: AppTables | None
    own: re.Pattern[str] | None = None

    def why(self, table: str) -> str | None:
        """What ``table`` is, or ``None`` for data."""
        if self.own is not None and self.own.match(table):
            return "the ontology's own"
        if self.apps is None:
            if _APP_TABLE.match(table):
                return "an app's"
        elif table in self.apps.names or table.startswith(self.apps.prefixes):
            return "an app's"
        if _AGENT_TABLES.match(table):
            return "an agent's or a deployment's"
        if table in _PLATFORM_TABLES:
            return "the platform's"
        return None


def excluded(patterns: Iterable[str], *names: str) -> bool:
    """Whether one of ``patterns`` matches one of ``names``."""
    return any(fnmatchcase(name, pattern) for pattern in patterns for name in names)


def online_table(group: FeatureGroupInfo) -> str:
    """A cached or stream feature group's table in the project's online
    database (``Utils.getFeaturegroupName``)."""
    return f"{group.name}_{group.version}"


def record_of(entry: SourceEntry) -> dict[str, Any]:
    """``entry`` as its catalog schema records it."""
    if isinstance(entry, FeatureGroupsEntry):
        if entry.feature_groups is None:
            found: dict[str, Any] = {
                "feature_groups": "all",
                "exclude": list(entry.exclude),
            }
            if entry.implied_by:
                found["implied_by"] = entry.implied_by
            return found
        return {
            "feature_groups": [
                {"name": ref.name, "version": ref.version}
                for ref in entry.feature_groups
            ]
        }
    found = {
        "data_source": entry.data_source,
        "tables": list(entry.tables) if entry.tables is not None else "all",
        "database": entry.database,
    }
    if entry.exclude:
        found["exclude"] = list(entry.exclude)
    return found


@dataclass
class SourcesStage:
    """The stage over one feature store (``store``, a
    :class:`~auto_ontology.hopsworks.feature_groups.HopsworksFeatureStore`),
    running its statements through ``trino`` as the member who runs the job."""

    store: Any
    trino: Statements
    record: Record
    describe: bool = False
    #: The tables no source may select: the system's own operational tables
    #: and the online tables of every system's entity feature groups, which
    #: share the project's online database with the data
    #: (:func:`auto_ontology.hopsworks.launch.own_tables`).
    own_tables: re.Pattern[str] | None = None
    wait_seconds: float = CATALOG_WAIT_SECONDS
    poll_seconds: float = CATALOG_POLL_SECONDS
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    _platform_intelligence: bool = field(default=True, init=False)
    _not_data: NotData | None = field(default=None, init=False)
    _groups: list[FeatureGroupInfo] | None = field(default=None, init=False)

    def run(
        self, entries: Sequence[SourceEntry], only: str | None = None
    ) -> tuple[list[SourceOutcome], list[str]]:
        """The outcome of each entry, with the one :meth:`implied` adds, or
        of the one filed under ``only``, and the schemas of the entries that
        failed, each logged. Raises ``ValueError`` when no entry is filed
        under ``only``."""
        entries = self.implied(entries)
        selected = [e for e in entries if only is None or e.schema == only]
        if only is not None and not selected:
            raise ValueError(f"ontology.yaml has no source {only!r}")
        outcomes: list[SourceOutcome] = []
        failed: list[str] = []
        for entry in selected:
            try:
                if isinstance(entry, FeatureGroupsEntry):
                    outcomes.append(self.feature_groups(entry, self.claimed(entries)))
                else:
                    outcomes.append(self.data_source(entry))
            except SourceStopped as stopped:
                logger.error(
                    "The sources stage stopped for %s: %s", entry.schema, stopped
                )
                failed.append(entry.schema)
            except Exception:
                logger.exception("The sources stage failed for %s", entry.schema)
                failed.append(entry.schema)
        return outcomes, failed

    def implied(self, entries: Sequence[SourceEntry]) -> list[SourceEntry]:
        """``entries`` and, where they have no ``feature_groups`` entry, the
        ``feature_groups: all`` that a ``tables: all`` over the project's own
        online database stands for, with that entry's ``exclude``: its
        online tables are feature groups, read through their offline tables,
        and the feature groups without one belong with them."""
        found = list(entries)
        if any(isinstance(entry, FeatureGroupsEntry) for entry in found):
            return found
        for entry in found:
            if (
                isinstance(entry, DataSourceEntry)
                and entry.tables is None
                and self.online_database(entry)
            ):
                logger.info(
                    "%s lists the project's online database: every feature group "
                    "of %s is read, through its offline table",
                    entry.data_source,
                    self.store.name,
                )
                found.append(FeatureGroupsEntry(None, entry.exclude, entry.data_source))
                break
        return found

    def online_database(self, entry: DataSourceEntry) -> bool:
        """Whether ``entry`` reads the project's own online database: the one
        database it names or its data source lists is the feature store's
        online database. ``False`` when the data source cannot be listed,
        which its own run reports."""
        try:
            databases = (
                [entry.database]
                if entry.database
                else list(self.store.databases(entry.data_source))
            )
        except Exception:
            logger.debug("Could not list %s", entry.data_source, exc_info=True)
            return False
        return databases == [self.store.online_database]

    def not_data(self) -> NotData:
        """What of the project's online database holds no data, read once."""
        if self._not_data is None:
            try:
                apps: AppTables | None = self.store.app_tables()
            except Exception:
                logger.warning(
                    "Could not read the apps' tables; the tables named like an "
                    "app's are left out",
                    exc_info=True,
                )
                apps = None
            self._not_data = NotData(apps, self.own_tables)
        return self._not_data

    def every_group(self) -> list[FeatureGroupInfo]:
        """Every feature group of the store, without features, read once."""
        if self._groups is None:
            self._groups = list(self.store.feature_groups())
        return self._groups

    def claimed(self, entries: Sequence[SourceEntry]) -> set[int]:
        """The ids of the feature groups the ``data_source`` entries among
        ``entries`` read: the mount each selected table is read through, and
        a feature group whose online table a list names. Not one of them is
        read under ``feature_groups`` too, whichever entries run."""
        found: set[int] = set()
        recorded = self.record.recorded_mounts()
        for entry in entries:
            if not isinstance(entry, DataSourceEntry):
                continue
            mounts = _chosen_mounts(
                [
                    g
                    for g in self.every_group()
                    if g.kind == EXTERNAL and g.data_source == entry.data_source
                ],
                recorded,
            )
            for (schema, table), mount in mounts.items():
                if table is not None and self.selects(entry, schema, table):
                    found.add(mount.id)
            if entry.tables is not None and self.online_database(entry):
                found |= {
                    group.id
                    for group in self.every_group()
                    if group.kind != EXTERNAL
                    and group.online
                    and online_table(group) in entry.tables
                }
        return found

    def selects(self, entry: DataSourceEntry, schema: str | None, table: str) -> bool:
        """Whether ``entry`` selects ``table`` of ``schema``, as
        :meth:`tables` lists it."""
        if self.own_tables is not None and self.own_tables.match(table):
            return False
        if entry.tables is not None:
            return any(
                wanted.rpartition(".")[2] == table
                and wanted.rpartition(".")[0] in ("", schema)
                for wanted in entry.tables
            )
        if excluded(entry.exclude, table, f"{schema}.{table}"):
            return False
        return not (self.online_database(entry) and self.not_data().why(table))

    # region feature groups

    def feature_groups(
        self, entry: FeatureGroupsEntry, claimed: AbstractSet[int] = frozenset()
    ) -> SourceOutcome:
        """The picked feature groups that exist, or with ``all`` every
        feature group but those ``claimed`` (:meth:`claimed`); one that does
        not exist, or cannot be read, is logged and left out, so its table
        leaves the catalog."""
        if entry.feature_groups is None:
            return self.every_feature_group(entry, claimed)
        outcome = SourceOutcome(entry.schema, record_of(entry))
        for ref in entry.feature_groups:
            try:
                found = self.store.feature_group(ref.name, ref.version)
            except ValueError as refused:
                logger.error("%s version %d: %s", ref.name, ref.version, refused)
                continue
            if found is None:
                logger.error(
                    "Feature group %s version %d does not exist", ref.name, ref.version
                )
                continue
            outcome.groups.append(found)
        return outcome

    def every_feature_group(
        self, entry: FeatureGroupsEntry, claimed: AbstractSet[int]
    ) -> SourceOutcome:
        """``feature_groups: all``: every feature group of the store that
        ``exclude`` does not match by its name or its table, and that is not
        an app's, an agent's or the platform's. An external one is read
        through its data source's catalog, found or created as for a
        ``data_source`` entry; one over a query, or whose catalog cannot be
        had, is left out. Several external feature groups over one table are
        each read: each is a feature group of its own."""
        outcome = SourceOutcome(entry.schema, record_of(entry))
        online = self.store.online_database
        catalogs: dict[str, bool] = {}
        for group in sorted(self.every_group(), key=lambda g: (g.name, g.version)):
            if group.id in claimed:
                continue
            table = (
                (group.table or "") if group.kind == EXTERNAL else online_table(group)
            )
            if excluded(entry.exclude, group.name, table):
                logger.info("%s is excluded", group.name)
                continue
            if group.kind != EXTERNAL or online in (group.database, group.group):
                why = self.not_data().why(table)
                if why is not None:
                    logger.info("%s is left out: %s is %s", group.name, table, why)
                    continue
            if group.kind == EXTERNAL and not self._readable(group, catalogs):
                continue
            found = self.store.feature_group(group.name, group.version)
            if found is not None:
                outcome.groups.append(found)
        return outcome

    def _readable(self, group: FeatureGroupInfo, catalogs: dict[str, bool]) -> bool:
        if group.query or not group.table or not group.data_source:
            logger.info(
                "%s is left out: it reads a query, which Trino cannot name", group.name
            )
            return False
        if group.data_source not in catalogs:
            try:
                self.catalog(group.data_source)
                catalogs[group.data_source] = True
            except SourceStopped as stopped:
                logger.error(
                    "The external feature groups of %s are left out: %s",
                    group.data_source,
                    stopped,
                )
                catalogs[group.data_source] = False
        return catalogs[group.data_source]

    # endregion
    # region data sources

    def data_source(self, entry: DataSourceEntry) -> SourceOutcome:
        """Mount the entry's tables and read their feature groups. Raises
        :class:`SourceStopped` when the source cannot be ingested now."""
        catalog = self.catalog(entry.data_source)
        tables = self.tables(entry)
        # Of several mounts of one table a data_source entry reads one;
        # feature_groups: all reads each, as a feature group of its own.
        mounts = _chosen_mounts(
            self.store.mounts_of(entry.data_source), self.record.recorded_mounts()
        )
        created = self.record.created_mounts()
        groups = self.online_groups(entry)
        keys = self.declared_keys(catalog, tables)
        outcome = SourceOutcome(entry.schema, record_of(entry))
        names: dict[tuple[str | None, str], tuple[str, dict[str, str]]] = {}
        left: list[str] = []
        for table in tables:
            group = groups.get(table.table)
            if group is not None:
                if entry.tables is None:
                    left.append(table.table)
                    continue
                info = self.store.feature_group(group.name, group.version)
                if info is None:
                    raise SourceStopped(f"feature group {group.name} is gone")
                outcome.groups.append(info)
                names[_table_key(table)] = (
                    info.name,
                    {feature.column: feature.name for feature in info.features},
                )
                continue
            relation = table_relation(
                catalog,
                mounted_schema(catalog, table.database, table.group),
                table.table,
            )
            columns = self.columns(relation)
            declared = _primary(keys, table)
            mount = mounts.get((table.schema, table.table))
            new = mount is None
            if mount is None:
                mount = self.mount(
                    entry.data_source, table, relation, columns, declared
                )
            is_created = new or (mount.name, mount.version) in created
            self.record.mount(
                mount.name,
                mount.version,
                mount.id,
                entry.data_source,
                f"{table.schema}.{table.table}" if table.schema else table.table,
                is_created,
            )
            info = self.store.feature_group(mount.name, mount.version)
            if info is None:
                raise SourceStopped(f"feature group {mount.name} is gone")
            if is_created and not new:
                info = self.extend(info, columns, declared)
            outcome.groups.append(info)
            names[_table_key(table)] = (
                info.name,
                {feature.column: feature.name for feature in info.features},
            )
        if left:
            logger.info(
                "%s: %d online table(s) of feature groups are read as feature "
                "groups, not mounted",
                entry.data_source,
                len(left),
            )
        outcome.foreign_keys = _foreign_keys(keys, names)
        return outcome

    def online_groups(self, entry: DataSourceEntry) -> dict[str, FeatureGroupInfo]:
        """The cached and stream feature groups of the store with an online
        table, by that table, when ``entry`` reads the project's own online
        database; none otherwise."""
        if not self.online_database(entry):
            return {}
        return {
            online_table(group): group
            for group in self.every_group()
            if group.kind != EXTERNAL and group.online
        }

    def catalog(self, data_source: str) -> Catalog:
        """The project catalog of ``data_source``, created if there is none,
        once a statement on it succeeds. Raises :class:`SourceStopped`."""
        found = catalog_of(self.store.catalogs(), data_source, self.store.id)
        created = False
        if found is None:
            capabilities = self.store.capabilities()
            try:
                answer = self.store.create_catalog(data_source)
            except CatalogRefused:
                raise SourceStopped(
                    f"data source {data_source} has no Trino catalog, and the "
                    "member running the job may not create one: a Data owner "
                    "of the project has to create it (Data sources, Create "
                    "Trino catalog), or run this job"
                ) from None
            except ValueError as unsupported:
                raise SourceStopped(str(unsupported)) from None
            found = Catalog(
                str(answer["name"]),
                str(answer.get("connectorType") or ""),
                data_source,
                created=True,
            )
            created = True
            self.record.catalog(found.name, data_source, True)
            logger.info("Created Trino catalog %s from %s", found.name, data_source)
        else:
            self.record.catalog(found.name, data_source, False)
            capabilities = None
            if found.failure is not None:
                raise SourceStopped(
                    f"Trino refused catalog {found.name}: {found.failure}. A Data "
                    "owner has to correct it under Data sources"
                )
        if self._answers(found):
            return found
        capabilities = capabilities or self.store.capabilities()
        if not capabilities.get("dynamicCatalogs"):
            restart = capabilities.get("nextScheduledRestart")
            raise SourceStopped(
                f"Trino catalog {found.name} is loaded at Trino's next restart"
                f"{f', at {restart}' if restart else ', which an administrator has to start'}. "
                "An administrator can apply it at once; the next ingest goes on from here"
            )
        if capabilities.get("nextScheduledRestart") is None:
            raise SourceStopped(
                f"Trino catalog {found.name} waits for an administrator's approval"
            )
        deadline = self.clock() + self.wait_seconds
        while self.clock() < deadline:
            self.sleep(self.poll_seconds)
            if self._answers(found):
                logger.info(
                    "Trino catalog %s answers%s",
                    found.name,
                    " (new)" if created else "",
                )
                return found
        raise SourceStopped(
            f"Trino catalog {found.name} did not answer within "
            f"{self.wait_seconds / 60:.0f} minutes; an administrator can apply "
            "it at once"
        )

    def _answers(self, catalog: Catalog) -> bool:
        try:
            self.trino.execute(
                f"SHOW SCHEMAS FROM {quoted_identifier(catalog.name, DIALECT)}"
            )
        except Exception as err:
            logger.info("Trino catalog %s does not answer yet: %s", catalog.name, err)
            return False
        return True

    def tables(self, entry: DataSourceEntry) -> list[TableListing]:
        """The entry's tables as the data source lists them. Raises
        :class:`SourceStopped` for a name that fits none or several."""
        if entry.database is not None:
            databases = [entry.database]
        else:
            databases = list(self.store.databases(entry.data_source))
        if entry.tables is None and len(databases) != 1:
            raise SourceStopped(
                f"data source {entry.data_source} lists the databases "
                f"{', '.join(databases)}: give the source a database for "
                "'tables: all'"
            )
        listed = [
            table
            for database in databases
            for table in self.store.tables(entry.data_source, database)
            if self.own_tables is None or not self.own_tables.match(table.table)
        ]
        if entry.tables is None:
            return [
                table
                for table in listed
                if self.selects(entry, table.schema, table.table)
            ]
        chosen: list[TableListing] = []
        for wanted in entry.tables:
            schema, _, name = wanted.rpartition(".")
            fits = [
                table
                for table in listed
                if table.table == name and (not schema or table.schema == schema)
            ]
            if len(fits) != 1:
                raise SourceStopped(
                    f"table {wanted} fits {len(fits)} tables of {entry.data_source}"
                    + (": name it as <schema>.<table>" if fits else "")
                )
            chosen.append(fits[0])
        return chosen

    def columns(self, relation: str) -> list[tuple[str, str, str | None]]:
        """``(column, Trino type, comment)`` of the table at ``relation``."""
        described = self.trino.execute(f"DESCRIBE {relation}")
        return [
            (
                str(row[0]),
                str(row[1]),
                (str(row[3]) or None) if len(row) > 3 and pd.notna(row[3]) else None,
            )
            for row in described.itertuples(index=False)
        ]

    # endregion
    # region keys

    def declared_keys(self, catalog: Catalog, tables: list[TableListing]) -> list[_Key]:
        """The source's declared primary and foreign keys of ``tables``, read
        through the catalog's query pass-through; none where the source type
        has no statement or Trino refuses it to the member."""
        build = _KEY_STATEMENTS.get(catalog.connector_type)
        schemas = sorted({table.schema for table in tables if table.schema})
        if build is None or not schemas:
            return []
        inner = build(schemas)
        statement = (
            "SELECT table_schema, table_name, column_name, key_kind, key_position, "
            "referenced_table_schema, referenced_table_name, referenced_column_name "
            f"FROM TABLE({quoted_identifier(catalog.name, DIALECT)}.system.query("
            f"query => '{inner.replace(chr(39), chr(39) * 2)}'))"
        )
        try:
            rows = self.trino.execute(statement)
        except Exception as refused:
            logger.info(
                "The declared keys of %s are not readable as this member (%s); "
                "the keys are inferred",
                catalog.data_source,
                refused,
            )
            return []
        return _keys(rows)

    def primary_key(
        self,
        relation: str,
        table: TableListing,
        columns: list[tuple[str, str, str | None]],
        declared: tuple[str, ...],
        suggested: tuple[str, ...],
    ) -> tuple[str, ...]:
        """The first candidate the probe shows unique and never null: the
        declared key, the model's, a column named like a key; else none."""
        names = {column for column, _, _ in columns}
        candidates = [declared, suggested, _named_key(table.table, names)]
        for candidate in candidates:
            if not candidate or not set(candidate) <= names:
                continue
            if self.unique(relation, candidate):
                return candidate
            logger.info(
                "%s: (%s) is not unique and never null; not a key",
                table.table,
                ", ".join(candidate),
            )
        return ()

    def unique(self, relation: str, columns: tuple[str, ...]) -> bool:
        """Whether ``columns`` are unique and never null at ``relation``."""
        listed = ", ".join(quoted_identifier(column, DIALECT) for column in columns)
        nulls = " OR ".join(
            f"{quoted_identifier(column, DIALECT)} IS NULL" for column in columns
        )
        found = self.trino.execute(
            f"SELECT (SELECT count(*) FROM {relation}) AS total_rows, "
            f"(SELECT count(*) FROM (SELECT DISTINCT {listed} FROM {relation}) d) "
            f"AS distinct_rows, "
            f"(SELECT count(*) FROM {relation} WHERE {nulls}) AS null_rows"
        )
        total, distinct, null = (int(value) for value in found.iloc[0, :3])
        return total == distinct and null == 0

    # endregion
    # region mounting

    def mount(
        self,
        data_source: str,
        table: TableListing,
        relation: str,
        columns: list[tuple[str, str, str | None]],
        declared: tuple[str, ...],
    ) -> FeatureGroupInfo:
        """Create the feature group of ``table``, version 1, once a row of it
        reads through the catalog. Raises what Trino raises when it does not."""
        listed = ", ".join(quoted_identifier(c, DIALECT) for c, _, _ in columns)
        self.trino.execute(f"SELECT {listed} FROM {relation} LIMIT 1")
        names = _feature_names(column for column, _, _ in columns)
        for column, feature in names.items():
            if feature != column:
                logger.warning(
                    "%s.%s is mounted as feature %s; the semantic layer gets no "
                    "dimension for it",
                    table.table,
                    column,
                    feature,
                )
        inferred = self.infer(data_source, relation, columns, needed=not declared)
        suggested = _suggested_key(inferred)
        key = self.primary_key(relation, table, columns, declared, suggested)
        descriptions = {
            found.get("originalName"): found.get("description")
            for found in (inferred or {}).get("features") or ()
        }
        event_time = _event_time(inferred, columns, table.table)
        name = feature_group_name(
            Table(schema=table.schema, name=table.table, columns=()), self.store.taken()
        )
        mounted = self.store.create_external(
            name,
            table,
            data_source,
            [
                Feature(
                    name=names[column],
                    type=column_type,
                    description=cut(
                        (descriptions.get(column) if self.describe else None) or comment
                    ),
                    column_name=column,
                    primary=column in key,
                )
                for column, column_type, comment in columns
            ],
            cut(inferred.get("suggestedDescription"))
            if self.describe and inferred
            else None,
            names[event_time] if event_time else None,
        )
        logger.info(
            "Mounted %s as feature group %s version %d (key: %s)",
            table.table,
            mounted.name,
            mounted.version,
            ", ".join(key) or "none verified",
        )
        return mounted

    def infer(
        self,
        data_source: str,
        relation: str,
        columns: list[tuple[str, str, str | None]],
        *,
        needed: bool,
    ) -> dict[str, Any] | None:
        """The Platform Intelligence model's answer for a new table, asked
        when a key is ``needed`` or with ``describe_tables``; ``None`` when it
        is off or fails. Only with ``describe_tables`` is it sent rows."""
        if not self._platform_intelligence or not (needed or self.describe):
            return None
        values: dict[str, list[str]] = {column: [] for column, _, _ in columns}
        if self.describe:
            listed = ", ".join(quoted_identifier(c, DIALECT) for c in values)
            sample = self.trino.execute(
                f"SELECT {listed} FROM {relation} LIMIT {DESCRIBE_SAMPLE_ROWS}"
            )
            for column, series in zip(values, sample.columns, strict=False):
                values[column] = [
                    "" if pd.isna(value) else str(value)[:120]
                    for value in sample[series].tolist()
                ]
        try:
            return self.store.infer_metadata(
                data_source,
                [
                    {"name": column, "type": column_type, "values": values[column]}
                    for column, column_type, _ in columns
                ],
            )
        except PlatformIntelligenceOff:
            logger.info("Platform Intelligence is off on this cluster")
            self._platform_intelligence = False
        except Exception:
            logger.warning(
                "Platform Intelligence could not describe a table", exc_info=True
            )
        return None

    def extend(
        self,
        info: FeatureGroupInfo,
        columns: list[tuple[str, str, str | None]],
        declared: tuple[str, ...],
    ) -> FeatureGroupInfo:
        """Append to a mount the system created the columns the source
        gained. Raises :class:`SourceStopped` when a column's type or the
        declared key changed."""
        by_column = {feature.column: feature for feature in info.features}
        for column, column_type, _ in columns:
            feature = by_column.get(column)
            if feature is not None and feature.type != column_type:
                raise SourceStopped(
                    f"{info.name}.{feature.name} was {feature.type} and is "
                    f"{column_type} at the source; it needs a new version of the "
                    "feature group"
                )
        key = tuple(column for column, feature in by_column.items() if feature.primary)
        if declared and key and set(declared) != set(key):
            raise SourceStopped(
                f"the declared key of {info.name} changed from ({', '.join(key)}) "
                f"to ({', '.join(declared)}); it needs a new version of the "
                "feature group"
            )
        added = [(c, t, comment) for c, t, comment in columns if c not in by_column]
        if not added:
            return info
        names = _feature_names(
            (column for column, _, _ in added),
            [feature.name for feature in info.features],
        )
        self.store.append_features(
            info.name,
            info.version,
            [
                Feature(names[c], t, cut(comment), column_name=c)
                for c, t, comment in added
            ],
        )
        logger.info("Appended %d feature(s) to %s", len(added), info.name)
        return self.store.feature_group(info.name, info.version) or info

    # endregion


def _chosen_mounts(
    mounts: Sequence[FeatureGroupInfo], recorded: set[tuple[str, int]]
) -> dict[tuple[str | None, str | None], FeatureGroupInfo]:
    """The mount each table is read through, by ``(schema, table)``. Of
    several feature groups over one table: the one ``system.yaml`` records,
    else the one named after the table, else the oldest; never whichever the
    listing gives last, which can be a mount of some of its columns."""
    chosen: dict[tuple[str | None, str | None], FeatureGroupInfo] = {}

    def rank(mount: FeatureGroupInfo) -> tuple[bool, bool, int]:
        return (
            (mount.name, mount.version) not in recorded,
            mount.name != valid_name(mount.table or ""),
            mount.id,
        )

    for mount in mounts:
        key = (mount.group or mount.database, mount.table)
        held = chosen.get(key)
        if held is not None:
            logger.warning(
                "%s is mounted as %s and %s", mount.table, held.name, mount.name
            )
        if held is None or rank(mount) < rank(held):
            chosen[key] = mount
    return chosen


def _keys(rows: pd.DataFrame) -> list[_Key]:
    """Declared keys from the pass-through's rows, a composite one as one."""
    grouped: dict[tuple[Any, ...], list[tuple[int, str, str | None]]] = {}
    for row in rows.itertuples(index=False):
        schema, table, column, kind, position, ref_schema, ref_table, ref_column = row
        referenced = (
            (_folded(ref_schema), str(ref_table).lower()) if kind == "f" else None
        )
        grouped.setdefault(
            (kind, _folded(schema), str(table).lower(), referenced), []
        ).append(
            (int(position or 0), str(column).lower(), str(ref_column or "").lower())
        )
    keys = []
    for (kind, schema, table, referenced), parts in grouped.items():
        parts.sort()
        keys.append(
            _Key(
                kind=kind,
                table=(schema, table),
                columns=tuple(part[1] for part in parts),
                referenced=referenced,
                referenced_columns=tuple(part[2] for part in parts)
                if referenced
                else (),
            )
        )
    return keys


def _folded(name: Any) -> str | None:
    """A source name as Trino addresses it: lower case."""
    return str(name).lower() if name else None


def _table_key(table: TableListing) -> tuple[str | None, str]:
    return (_folded(table.schema), table.table.lower())


def _primary(keys: list[_Key], table: TableListing) -> tuple[str, ...]:
    for key in keys:
        if key.kind == "p" and key.table == _table_key(table):
            return key.columns
    return ()


def _foreign_keys(
    keys: list[_Key], names: dict[tuple[str | None, str], tuple[str, dict[str, str]]]
) -> list[ForeignKey]:
    """The declared foreign keys between two mounted tables, in features."""
    found = []
    for key in keys:
        if key.kind != "f" or key.referenced is None:
            continue
        source, target = names.get(key.table), names.get(key.referenced)
        if source is None or target is None:
            continue
        try:
            found.append(
                ForeignKey(
                    table=source[0],
                    columns=tuple(source[1][c] for c in key.columns),
                    referenced_table=target[0],
                    referenced_columns=tuple(
                        target[1][c] for c in key.referenced_columns
                    ),
                )
            )
        except KeyError:
            continue
    return found


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return f"{word[:-3]}y"
    return word[:-1] if word.endswith("s") else word


def _named_key(table: str, columns: set[str]) -> tuple[str, ...]:
    """A column named as a key of ``table`` is: ``id``, ``<table>_id`` with
    the table's name in the singular or not, else one ending in
    ``<last word of the table>_id``, as ``order_line_id`` of
    ``sales_order_lines``."""
    stem = table.lower()
    singular = _singular(stem)
    by_lower = {column.lower(): column for column in sorted(columns)}
    for candidate in ("id", f"{singular}_id", f"{stem}_id", f"{singular}id"):
        if candidate in by_lower:
            return (by_lower[candidate],)
    last = _singular(stem.rsplit("_", 1)[-1])
    ending = [c for lower, c in by_lower.items() if lower.endswith(f"{last}_id")]
    return (ending[0],) if len(ending) == 1 else ()


def _suggested_key(inferred: dict[str, Any] | None) -> tuple[str, ...]:
    """The model's key, in the source's column names."""
    if not inferred:
        return ()
    original = {
        found.get("newName"): found.get("originalName")
        for found in inferred.get("features") or ()
    }
    key = [original.get(name) for name in inferred.get("suggestedPrimaryKey") or ()]
    return tuple(key) if key and all(key) else ()


def _event_time(
    inferred: dict[str, Any] | None,
    columns: list[tuple[str, str, str | None]],
    table: str,
) -> str | None:
    """The model's event time, as a source column, when it is a date or a
    timestamp and the PII rules do not flag it."""
    from auto_ontology.pii_detection.models import ColumnInput
    from auto_ontology.pii_detection.rules import evaluate_rules

    if not inferred or not inferred.get("suggestedEventTime"):
        return None
    original = {
        found.get("newName"): found.get("originalName")
        for found in inferred.get("features") or ()
    }
    column = original.get(inferred["suggestedEventTime"])
    types = {name: column_type for name, column_type, _ in columns}
    if column is None or not _DATE_TYPE.match(types.get(column, "")):
        return None
    decision = evaluate_rules(ColumnInput(column, table))
    if decision is not None and decision.is_pii:
        return None
    return column


def _in_list(values: list[str]) -> str:
    return ", ".join("'" + value.replace("'", "''") + "'" for value in values)


def _mysql_keys(schemas: list[str]) -> str:
    return (
        "SELECT k.table_schema, k.table_name, k.column_name, "
        "CASE WHEN k.constraint_name = 'PRIMARY' THEN 'p' ELSE 'f' END AS key_kind, "
        "k.ordinal_position AS key_position, k.referenced_table_schema, "
        "k.referenced_table_name, k.referenced_column_name "
        "FROM information_schema.key_column_usage k "
        f"WHERE k.table_schema IN ({_in_list(schemas)}) "
        "AND (k.constraint_name = 'PRIMARY' OR k.referenced_table_name IS NOT NULL) "
        "ORDER BY k.table_name, k.constraint_name, k.ordinal_position"
    )


def _postgres_keys(schemas: list[str]) -> str:
    return (
        "SELECT k.table_schema, k.table_name, k.column_name, "
        "CASE WHEN c.constraint_type = 'PRIMARY KEY' THEN 'p' ELSE 'f' END AS key_kind, "
        "k.ordinal_position AS key_position, "
        "r.table_schema AS referenced_table_schema, "
        "r.table_name AS referenced_table_name, "
        "r.column_name AS referenced_column_name "
        "FROM information_schema.table_constraints c "
        "JOIN information_schema.key_column_usage k "
        "ON k.constraint_schema = c.constraint_schema "
        "AND k.constraint_name = c.constraint_name "
        "LEFT JOIN information_schema.referential_constraints f "
        "ON f.constraint_schema = c.constraint_schema "
        "AND f.constraint_name = c.constraint_name "
        "LEFT JOIN information_schema.key_column_usage r "
        "ON r.constraint_schema = f.unique_constraint_schema "
        "AND r.constraint_name = f.unique_constraint_name "
        "AND r.ordinal_position = k.position_in_unique_constraint "
        "WHERE c.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY') "
        f"AND k.table_schema IN ({_in_list(schemas)}) "
        "ORDER BY k.table_name, c.constraint_name, k.ordinal_position"
    )


#: The statement each source type runs on itself, through the catalog's
#: ``system.query``, for the declared keys of the schemas named. Its columns:
#: ``table_schema``, ``table_name``, ``column_name``, ``key_kind`` (``p`` or
#: ``f``), ``key_position``, ``referenced_table_schema``,
#: ``referenced_table_name``, ``referenced_column_name``. Other types fall
#: back to the other candidates.
_KEY_STATEMENTS: dict[str, Callable[[list[str]], str]] = {
    "mysql": _mysql_keys,
    "mariadb": _mysql_keys,
    "postgresql": _postgres_keys,
}


def configured_stage() -> SourcesStage:
    """The stage of the system the process runs for, as its Hopsworks login."""
    from auto_ontology.hopsworks.config import load
    from auto_ontology.hopsworks.feature_groups import configured_feature_store
    from auto_ontology.hopsworks.system_record import configured_record
    from auto_ontology.hopsworks.trino_reader import TrinoReader, trino_connection

    store = configured_feature_store()
    own = os.environ.get("ONTOLOGY_OWN_TABLES")
    return SourcesStage(
        store=store,
        trino=TrinoReader(store.name, (), trino_connection()),
        record=configured_record(),
        describe=load().describe_tables,
        own_tables=re.compile(own) if own else None,
    )
