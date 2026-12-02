// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { IconName } from '@/common/icons';
import { SqlBlock } from '@/common/SqlBlock';
import type { SemanticQuery, SemanticRequest } from '@/types/semanticQuery';
import { AnswerCard } from './AnswerCard';

const KINDS: Record<string, string> = {
	metric_query: 'Metric query',
	listing: 'Listing',
	draft: 'No metric fits: a metric was drafted',
	no_metric_fits: 'No metric fits',
	no_dimension: 'No dimension or join for this',
	information: 'Answered from the ontology',
	document: 'Answered from the documents',
	refused: 'No query the semantic layer accepts',
	redraw: 'Shown again from an earlier result, no query run',
	about_result: 'Answered from an earlier result, no query run',
	no_earlier_turn: 'Nothing earlier in the conversation to refer to',
};

// The kinds whose answer says why no query ran: shown as a notice.
const REFUSALS = new Set(['no_metric_fits', 'no_dimension', 'refused', 'no_earlier_turn']);

const valueText = (value: unknown): string =>
	typeof value === 'string' ? `'${value}'` : JSON.stringify(value);

const orderText = (name: string): string =>
	name.startsWith('-') ? `${name.slice(1)} descending` : name;

const requestRows = (request: SemanticRequest): [string, string][] => {
	const rows: [string, string][] = [];
	const listing = request.metrics.length === 0;
	if (!listing) rows.push(['Metrics', request.metrics.join(', ')]);
	if (request.group_by.length > 0) {
		const how = request.apply_group_by ? 'each distinct value' : 'every row';
		rows.push(
			listing
				? ['Listing', `${request.group_by.join(', ')} (${how})`]
				: ['Grouped by', request.group_by.join(', ')],
		);
	}
	const filters = [
		...request.filters.map((f) => `${f.group_by} ${f.op} ${valueText(f.value)}`),
		...request.where,
	];
	if (filters.length > 0) rows.push(['Filters', filters.join('; ')]);
	if (request.having.length > 0) {
		rows.push([
			'Having',
			request.having.map((h) => `${h.metric} ${h.op} ${valueText(h.value)}`).join('; '),
		]);
	}
	if (request.time_range) {
		const { start, end } = request.time_range;
		rows.push(['Time range', `${start ?? 'any start'} to ${end ?? 'any end'}`]);
	}
	if (request.order_by.length > 0) {
		rows.push(['Order', request.order_by.map(orderText).join(', ')]);
	}
	if (request.limit != null) rows.push(['Limit', String(request.limit)]);
	return rows;
};

const runRows = (query: SemanticQuery): [string, string][] => {
	const rows: [string, string][] = [];
	if (query.refers_to) rows.push(['From', `“${query.refers_to.question}”`]);
	const where = [query.project, query.build != null ? `build ${query.build}` : null]
		.filter(Boolean)
		.join(', ');
	rows.push(['Semantic project', where]);
	if (query.rows != null) {
		const kept = query.cut ? `, the first 1000 kept` : '';
		rows.push(['Rows', `${query.rows}${kept}`]);
	}
	const notes = [
		query.truncated ? 'cut at the gateway’s row cap' : null,
		query.cache ? `cache ${query.cache}` : null,
		query.served_from ? `read from ${query.served_from}` : null,
		query.stale ? 'the build is older than the newest compile' : null,
	].filter(Boolean);
	if (notes.length > 0) rows.push(['Run', notes.join(', ')]);
	if (query.missing) rows.push(['To be added', query.missing]);
	if (query.with_documents) rows.push(['Documents', 'the answer also says what they state']);
	if (query.documents_left_out) rows.push(['Documents left out', query.documents_left_out]);
	if (query.document_items?.length) {
		rows.push([
			'Planned with',
			query.document_items.map((item) => item.name ?? item.id).join('; '),
		]);
	}
	return rows;
};

type SemanticQuerySectionProps = {
	query: SemanticQuery;
	/** The SQL the gateway planned; the query's own when not given. */
	sql?: string;
	className?: string;
};

/** What an answer asked of the semantic layer, and the SQL the gateway planned for it. */
export const SemanticQuerySection = ({ query, sql, className }: SemanticQuerySectionProps) => {
	const planned = sql || query.sql || undefined;
	const rows = [...(query.request ? requestRows(query.request) : []), ...runRows(query)];
	const kind = query.kind ? (KINDS[query.kind] ?? query.kind) : 'Saved query';
	const refused = query.kind != null && REFUSALS.has(query.kind);
	return (
		<AnswerCard
			label="Semantic query"
			title={`Semantic query · ${kind}`}
			icon={refused ? IconName.Warning : IconName.Connection}
			tone={refused ? 'notice' : 'default'}
			className={className}
		>
			{query.explanation && <p className="text-foreground">{query.explanation}</p>}
			<dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-0.5">
				{rows.map(([term, text]) => (
					<div key={term} className="contents">
						<dt className="text-muted-foreground">{term}</dt>
						<dd className="wrap-anywhere text-foreground">{text}</dd>
					</div>
				))}
			</dl>
			{planned && <SqlBlock sql={planned} label="Planned SQL" />}
		</AnswerCard>
	);
};
