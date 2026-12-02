// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useQuery } from '@tanstack/react-query';

import { sourcesApi } from '@/api/sources';
import { EmptyState } from '@/common/EmptyState';
import { SkeletonRows } from '@/common/Skeleton';
import { Table } from '@/common/Table';
import { EmptyStateVariant } from '@/enums/emptyState';
import type { Source, SourceSelection } from '@/types/sources';
import type { TableColumn } from '@/types/table';

const except = (exclude: string[] | undefined): string =>
	exclude?.length ? `, except ${exclude.join(', ')}` : '';

/** The `ontology.yaml` entry that selected a schema, in a line. */
const describeSelection = (selection: SourceSelection): string => {
	if ('data_source' in selection) {
		const database = selection.database == null ? '' : `, database ${selection.database}`;
		const tables =
			selection.tables === 'all' ? 'all tables' : `tables ${selection.tables.join(', ')}`;
		return `Data source ${selection.data_source}${database}: ${tables}${except(selection.exclude)}`;
	}
	const groups =
		selection.feature_groups === 'all'
			? 'All feature groups'
			: `Feature groups ${selection.feature_groups
					.map((group) => `${group.name} v${group.version}`)
					.join(', ')}`;
	const implied = selection.implied_by ? ` (implied by ${selection.implied_by})` : '';
	return `${groups}${except(selection.exclude)}${implied}`;
};

const readSources = async (): Promise<Source[]> => {
	const res = await sourcesApi.list();
	if (res.error) throw new Error(res.message ?? 'Failed to load sources.');
	return res;
};

const COLUMNS: TableColumn<Source>[] = [
	{
		key: 'database',
		header: 'Database',
		truncate: true,
		cell: (source) => source.database_name,
	},
	{
		key: 'schema',
		header: 'Schema',
		truncate: true,
		className: 'font-mono text-xs',
		cell: (source) => source.schema,
	},
	{
		key: 'tables',
		header: 'Tables',
		width: 'w-24',
		cell: (source) => source.tables,
	},
	{
		key: 'selection',
		header: 'Selected by',
		truncate: true,
		cell: (source) => describeSelection(source.source),
	},
];

export const SourcesSettingsPage = () => {
	const {
		data: sources,
		error,
		isPending,
	} = useQuery({
		queryKey: ['sources'],
		queryFn: readSources,
	});

	return (
		<main className="min-h-0 min-w-0 flex-1 overflow-y-auto px-5 py-5">
			<div className="w-full max-w-5xl space-y-4">
				<div>
					<h2 className="text-base font-semibold text-foreground">Sources</h2>
					<p className="mt-1 text-sm text-muted-foreground">
						Sources are set in the system&apos;s <code>ontology.yaml</code> and taken in
						by the next ingest.
					</p>
				</div>

				{isPending ? (
					<SkeletonRows rows={4} />
				) : error != null ? (
					<EmptyState
						variant={EmptyStateVariant.Inline}
						title="Could not load sources"
						description={error.message}
					/>
				) : (
					<Table
						columns={COLUMNS}
						rows={sources ?? []}
						rowKey={(source) => `${source.database_name}|${source.schema}`}
						emptyMessage="No sources ingested yet"
					/>
				)}
			</div>
		</main>
	);
};
