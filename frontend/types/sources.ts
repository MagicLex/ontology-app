// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

/** Tables of a Hopsworks data source, mounted as feature groups. */
export type DataSourceSelection = {
	data_source: string;
	tables: 'all' | string[];
	/** Null when the data source names a single database. */
	database: string | null;
	exclude?: string[];
};

export type FeatureGroupRef = {
	name: string;
	version: number;
};

/** Feature groups picked directly. */
export type FeatureGroupSelection = {
	feature_groups: 'all' | FeatureGroupRef[];
	exclude?: string[];
	/**
	 * The data source entry over the project's online database whose
	 * `tables: all` stands for this entry, when `ontology.yaml` has no
	 * `feature_groups` entry of its own.
	 */
	implied_by?: string;
};

export type SourceSelection = DataSourceSelection | FeatureGroupSelection;

/** One schema of the system as it was ingested, with the `ontology.yaml` entry that selected it. */
export type Source = {
	schema: string;
	database_name: string;
	/** Tables ingested from the schema. */
	tables: number;
	source: SourceSelection;
};
