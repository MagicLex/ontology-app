// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { CertificationBadge } from '@/common/CertificationBadge';
import { Icon, IconName } from '@/common/icons';
import { AnalysisState, SuggestionPublication } from '@/enums/analysis';
import { CertificationStatus } from '@/enums/certification';
import type { StructuredQuery } from '@/types/analysis';

/** What a member is told after a certify or a reject, by whether the job started. */
export const PUBLICATION_MESSAGE: Record<SuggestionPublication, string> = {
	[SuggestionPublication.Started]:
		'The semantic layer is being updated; this takes a few minutes.',
	[SuggestionPublication.JobActive]:
		'A compile job is running; the semantic layer gets this change from it or from the next one.',
	[SuggestionPublication.NotStarted]:
		'Could not start the compile job; the semantic layer gets this change with the next compile.',
};

export const SuggestionBadge = ({ state }: { state: AnalysisState }) =>
	state === AnalysisState.Certified ? (
		<CertificationBadge status={CertificationStatus.Certified} />
	) : (
		<span
			title="Suggested by the ontology and not yet certified"
			className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-warning/40 bg-warning/15 px-2.5 py-1 text-xs font-medium text-warning-foreground"
		>
			<Icon name={IconName.Lightning} className="h-3.5 w-3.5" />
			Suggested
		</span>
	);

const describeOrder = (name: string) =>
	name.startsWith('-') ? `${name.slice(1)} (descending)` : name;

const Row = ({ label, value }: { label: string; value: string }) => (
	<div className="flex gap-2">
		<dt className="w-24 shrink-0 text-muted-foreground">{label}</dt>
		<dd className="min-w-0 break-words font-mono text-foreground">{value}</dd>
	</div>
);

/** The semantic-layer query a suggestion is answered by, and where it came from. */
export const SuggestionQuery = ({
	query,
	className = '',
}: {
	query: StructuredQuery;
	className?: string;
}) => (
	<div className={`rounded-lg border border-border bg-muted/50 px-3 py-2 text-xs ${className}`}>
		<div className="mb-1.5 font-medium text-muted-foreground">
			Semantic layer query <span className="font-mono">{query.name}</span> of {query.database}
		</div>
		<dl className="flex flex-col gap-1">
			<Row label="Metrics" value={query.metrics.join(', ')} />
			{query.group_by.length > 0 && (
				<Row label="Grouped by" value={query.group_by.join(', ')} />
			)}
			{query.where.length > 0 && <Row label="Where" value={query.where.join(' AND ')} />}
			{query.order_by.length > 0 && (
				<Row label="Ordered by" value={query.order_by.map(describeOrder).join(', ')} />
			)}
			{query.limit != null && <Row label="Limit" value={String(query.limit)} />}
		</dl>
		<p className="mt-1.5 text-muted-foreground">
			{query.source === 'query_history'
				? 'From the questions members asked the semantic layer most.'
				: `Suggested by ${query.model ?? 'the model'}.`}
		</p>
	</div>
);
