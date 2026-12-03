# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
# All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What the ontology reads of Hopsworks feature groups, and the calls it makes.

A feature group read through the ``hopsworks`` client is turned into a
:class:`FeatureGroupInfo` at once and the client's object dropped: the
object of an external feature group holds its data source's stored login,
which the backend sends with every read of it, and nothing here keeps or uses
it. A data source is named by its name alone: its tables are listed through
the REST paths that take only the name (plan R6.2 fact 25), and a mount names
its connector by name and feature store (``HWORKS-3744_p2b_progress.md``).

:class:`HopsworksFeatureStore` is the one implementation of the calls; the
tests use :mod:`auto_ontology.hopsworks.tests.fakes`.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace
from typing import Any

logger = logging.getLogger(__name__)

EXTERNAL = "external"
CACHED = "cached"
STREAM = "stream"

#: The backend's error codes for a Platform Intelligence model that is not
#: configured: for the cluster (``hsfs/core/data_source_api.py``), and for the
#: project (LLM_NOT_CONFIGURED_FOR_PROJECT, hopsworks-ee#3883).
_LLM_NOT_CONFIGURED = (520012, 520018)


class PlatformIntelligenceOff(RuntimeError):
    """The cluster's Platform Intelligence model is not configured."""


class CatalogRefused(RuntimeError):
    """The member running the job may not create a Trino catalog."""


@dataclass(frozen=True)
class Feature:
    name: str
    type: str | None
    description: str | None = None
    #: The column Trino addresses: the source's for a mounted table, the
    #: feature's own name otherwise.
    column_name: str | None = None
    primary: bool = False

    @property
    def column(self) -> str:
        return self.column_name or self.name


@dataclass(frozen=True)
class FeatureGroupInfo:
    """One feature group, as far as the ontology reads it."""

    id: int
    name: str
    version: int
    feature_store: str
    kind: str
    features: tuple[Feature, ...] = ()
    description: str | None = None
    event_time: str | None = None
    #: ``DELTA``, ``HUDI``, ``ICEBERG`` or ``NONE`` for a cached or stream one.
    time_travel_format: str | None = None
    #: Whether a cached or stream one also has its online table,
    #: ``<name>_<version>`` in the project's online database.
    online: bool = False
    #: The data source an external one reads, and where in it.
    data_source: str | None = None
    database: str | None = None
    group: str | None = None
    table: str | None = None
    query: str | None = None

    @property
    def primary_key(self) -> tuple[str, ...]:
        return tuple(feature.name for feature in self.features if feature.primary)


def feature_group_info(found: Any, feature_store: str) -> FeatureGroupInfo:
    """``found``, a feature group of the ``hopsworks`` client, as the ontology
    reads it. Raises ``ValueError`` for a spine group, which reads nothing."""
    kind_name = type(found).__name__
    if kind_name == "SpineGroup":
        raise ValueError(f"{found.name} is a spine group, which holds no data")
    if kind_name == "ExternalFeatureGroup":
        kind = EXTERNAL
    else:
        kind = STREAM if getattr(found, "stream", False) else CACHED
    source = getattr(found, "data_source", None) if kind == EXTERNAL else None
    connector = getattr(source, "storage_connector", None)
    return FeatureGroupInfo(
        id=int(found.id),
        name=found.name,
        version=int(found.version),
        feature_store=feature_store,
        kind=kind,
        features=tuple(
            Feature(
                name=feature.name,
                type=getattr(feature, "type", None),
                description=getattr(feature, "description", None) or None,
                column_name=getattr(feature, "column_name", None) or None,
                primary=bool(getattr(feature, "primary", False)),
            )
            for feature in getattr(found, "features", None) or ()
        ),
        description=getattr(found, "description", None) or None,
        event_time=getattr(found, "event_time", None) or None,
        time_travel_format=getattr(found, "time_travel_format", None),
        online=bool(getattr(found, "online_enabled", False)),
        data_source=getattr(connector, "name", None),
        database=getattr(source, "database", None) or None,
        group=getattr(source, "group", None) or None,
        table=getattr(source, "table", None) or None,
        query=getattr(source, "query", None) or None,
    )


@dataclass(frozen=True)
class AppTables:
    """The tables Hopsworks apps own in the project's online database: those
    each app registered, and the prefix of every app that manages its
    database, which all of its tables carry."""

    names: frozenset[str]
    prefixes: tuple[str, ...]


@dataclass(frozen=True)
class TableListing:
    """A table as a data source lists it."""

    database: str | None
    group: str | None
    table: str

    @property
    def schema(self) -> str | None:
        """The schema Trino and the catalog file it under: the group where
        the source has one, else the database (MySQL's schema)."""
        return self.group or self.database


@dataclass
class HopsworksFeatureStore:
    """The project's feature store, its data sources and its Trino catalogs,
    as the process's Hopsworks login. Every method raises what the client
    raises unless it says otherwise."""

    feature_store: Any
    project: Any
    _taken: set[str] | None = field(default=None, repr=False)

    @property
    def name(self) -> str:
        return str(self.feature_store.name)

    @property
    def id(self) -> int:
        return int(self.feature_store.id)

    @property
    def project_name(self) -> str:
        return str(self.project.name)

    @property
    def online_database(self) -> str:
        """The project's online database, which holds the online tables of
        its feature groups."""
        found = getattr(self.feature_store, "online_featurestore_name", None)
        return str(found or self.project_name.lower())

    # region feature groups

    def feature_group(self, name: str, version: int) -> FeatureGroupInfo | None:
        """The feature group ``name`` at ``version``, or ``None`` when there
        is none."""
        found = self.feature_store.get_feature_group(name, version)
        return None if found is None else feature_group_info(found, self.name)

    def feature_groups(self) -> list[FeatureGroupInfo]:
        """Every feature group of the store but its spine groups, without
        their features."""
        found = []
        for group in self.feature_store.get_feature_groups():
            try:
                found.append(replace(feature_group_info(group, self.name), features=()))
            except ValueError:
                continue
        return found

    def mounts_of(self, data_source: str) -> list[FeatureGroupInfo]:
        """The external feature groups that read a table of ``data_source``,
        without their features."""
        mounts = []
        for found in self.feature_store.get_feature_groups():
            if type(found).__name__ != "ExternalFeatureGroup":
                continue
            info = feature_group_info(found, self.name)
            if info.data_source == data_source and info.table and not info.query:
                mounts.append(info)
        return mounts

    def taken(self) -> set[str]:
        """The names of every feature group of the store."""
        if self._taken is None:
            self._taken = {
                found.name for found in self.feature_store.get_feature_groups()
            }
        return self._taken

    def create_external(
        self,
        name: str,
        table: TableListing,
        data_source: str,
        features: list[Feature],
        description: str | None,
        event_time: str | None,
    ) -> FeatureGroupInfo:
        """Create version 1 of an external feature group over ``table``,
        naming the connector by its name and feature store only, with no
        statistics. Returns it without features."""
        body = {
            "type": "onDemandFeaturegroupDTO",
            "name": name,
            "version": 1,
            "description": description or "",
            "featurestoreId": self.id,
            "features": [
                {
                    "name": feature.name,
                    "type": feature.type,
                    "description": feature.description,
                    "primary": feature.primary,
                    "partition": False,
                    "columnName": feature.column_name,
                }
                for feature in features
            ],
            "eventTime": event_time,
            "statisticsConfig": {
                "enabled": False,
                "correlations": False,
                "histograms": False,
                "exactUniqueness": False,
                "columns": [],
            },
            "onlineEnabled": False,
            "spine": False,
            "dataSource": {
                "storageConnector": {"name": data_source, "featurestoreId": self.id},
                "database": table.database,
                "group": table.group,
                "table": table.table,
            },
        }
        created = _rest("POST", ["featurestores", self.id, "featuregroups"], body=body)
        self.taken().add(name)
        return FeatureGroupInfo(
            id=int(created["id"]),
            name=created["name"],
            version=int(created["version"]),
            feature_store=self.name,
            kind=EXTERNAL,
            data_source=data_source,
            database=table.database,
            group=table.group,
            table=table.table,
        )

    def append_features(self, name: str, version: int, features: list[Feature]) -> None:
        """Append ``features`` to the external feature group ``name``."""
        from hsfs.feature import Feature as ClientFeature

        found = self.feature_store.get_external_feature_group(name, version)
        found.append_features(
            [
                ClientFeature(
                    name=feature.name,
                    type=feature.type,
                    description=feature.description,
                    column_name=feature.column_name,
                )
                for feature in features
            ]
        )

    def write_descriptions(
        self,
        name: str,
        version: int,
        description: str | None,
        features: dict[str, str],
    ) -> None:
        """Set the feature group's description when ``description`` is given,
        and each named feature's. The caller decides they may be replaced."""
        found = self.feature_store.get_feature_group(name, version)
        if found is None:
            raise LookupError(f"feature group {name} version {version} is gone")
        for feature, text in features.items():
            found.update_feature_description(feature, text)
        if description:
            found.update_description(description)

    def keywords(self, name: str, version: int) -> list[str]:
        return list(self.feature_store.get_feature_group(name, version).get_keywords())

    def set_keywords(self, name: str, version: int, keywords: list[str]) -> None:
        self.feature_store.get_feature_group(name, version).set_keywords(keywords)

    # endregion
    # region data sources

    def _data_source_path(self, data_source: str, *rest: str) -> list[Any]:
        return [
            "featurestores",
            self.id,
            "storageconnectors",
            data_source,
            "data_source",
            *rest,
        ]

    def app_tables(self) -> AppTables:
        """What the project's apps own in its online database, from each
        app's registry of tables (``GET /project/<id>/apps`` and
        ``/apps/<name>/tables``, HWORKS-3537)."""
        listing = _rest("GET", ["apps"])
        apps = listing.get("items") if isinstance(listing, dict) else listing
        names: set[str] = set()
        prefixes: list[str] = []
        for app in apps or ():
            if app.get("tablePrefix"):
                prefixes.append(str(app["tablePrefix"]))
            for table in _rest("GET", ["apps", app["name"], "tables"]) or ():
                names.add(str(table["name"]))
        return AppTables(frozenset(names), tuple(prefixes))

    def databases(self, data_source: str) -> list[str]:
        return list(_rest("GET", self._data_source_path(data_source, "databases")))

    def tables(self, data_source: str, database: str) -> list[TableListing]:
        found = _rest(
            "GET",
            self._data_source_path(data_source, "tables"),
            query={"database": database},
        )
        items = found.get("items") if isinstance(found, dict) else found
        return [
            TableListing(
                item.get("database") or None, item.get("group") or None, item["table"]
            )
            for item in items or ()
            if item.get("table")
        ]

    def infer_metadata(
        self, data_source: str, columns: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """The Platform Intelligence model's answer for ``columns``
        (``{name, type, values}``). Raises :class:`PlatformIntelligenceOff`
        when the model is not configured."""
        try:
            return _rest(
                "POST",
                self._data_source_path(data_source, "infer-metadata"),
                body={"columns": columns},
            )
        except Exception as err:
            if getattr(err, "error_code", None) in _LLM_NOT_CONFIGURED:
                raise PlatformIntelligenceOff(str(err)) from err
            raise

    # endregion
    # region catalogs

    def catalogs(self) -> list[dict[str, Any]]:
        return list(self.project.get_trino_catalog_api().get_catalogs())

    def capabilities(self) -> dict[str, Any]:
        return dict(self.project.get_trino_catalog_api().get_capabilities())

    def create_catalog(self, data_source: str) -> dict[str, Any]:
        """Create the project catalog Hopsworks proposes for ``data_source``.

        Raises :class:`CatalogRefused` when the member may not, and
        ``ValueError`` with Hopsworks' reason when the data source cannot back
        one.
        """
        api = self.project.get_trino_catalog_api()
        try:
            template = api.get_catalog_template(data_source, self.id)
            if not template.get("supported", True):
                raise ValueError(
                    f"data source {data_source} cannot back a Trino catalog: "
                    f"{template.get('reason')}"
                )
            return api.create_catalog(
                name=template["suggestedName"],
                connector_type=template["connectorType"],
                properties=template["properties"],
                data_source_name=data_source,
                featurestore_id=self.id,
                scope=template.get("scope"),
            )
        except ValueError:
            raise
        except Exception as err:
            status = getattr(getattr(err, "response", None), "status_code", None)
            if status == 403:
                raise CatalogRefused(str(err)) from err
            raise

    # endregion


def _rest(
    method: str,
    path: list[Any],
    *,
    query: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> Any:
    """One request under ``/project/<id>/`` with the process's login."""
    from hopsworks_common import client

    instance = client._get_instance()
    return instance._send_request(
        method,
        ["project", instance._project_id, *path],
        query_params=query,
        headers={"content-type": "application/json"} if body is not None else None,
        data=json.dumps(body) if body is not None else None,
    )


def configured_feature_store() -> HopsworksFeatureStore:
    """The system's feature store, as the process's Hopsworks login."""
    from auto_ontology.hopsworks.client import feature_store, login
    from auto_ontology.hopsworks.config import load

    return HopsworksFeatureStore(feature_store(load().feature_store), login())
