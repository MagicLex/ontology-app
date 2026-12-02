// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

/** Statements shaped as the backend gives them for the wwi example documents. */

import { ReviewState } from '@/enums/documents';
import type {
	DocumentGraphLink,
	DocumentGraphNode,
	DocumentItem,
	DocumentSummary,
} from '@/types/documents';

export const ROOT = 'Resources/wwi';

export const item = (overrides: Partial<DocumentItem>): DocumentItem => ({
	kind: 'Term',
	id: 'term-backorder',
	name: 'Backorder',
	state: ReviewState.Extracted,
	decided_by: null,
	decided_at: null,
	source_lost: false,
	source: null,
	target: null,
	text: 'An order line that waits for stock.',
	synonyms: ['restorder'],
	languages: { restorder: 'sv' },
	documents: ['doc-handbook'],
	citations: [
		{
			document_id: 'doc-handbook',
			path: `${ROOT}/wwi_handbook.md`,
			passage_id: 'p-handbook-1',
			quote: 'An order line that waits for stock.',
			page: null,
			heading: 'Wide World Importers sales handbook > 1. Glossary',
			sheet: null,
			cell_range: null,
			origin: 'text',
			link: '/p/119/settings/fb/path/Resources/wwi?file=wwi_handbook.md',
		},
	],
	...overrides,
});

export const summary = (overrides: Partial<DocumentSummary>): DocumentSummary => ({
	id: 'doc-notice',
	path: `${ROOT}/notices/wwi_returns_notice.pdf`,
	name: 'wwi_returns_notice.pdf',
	kinds: ['guide'],
	kinds_set_by: null,
	status: 'read',
	error: null,
	format: 'pdf',
	pages: 2,
	pages_with_text: 1,
	pages_scanned: 0,
	pages_skipped: 1,
	pages_failed: 0,
	passages: 3,
	read_at: '2026-12-01T15:00:00Z',
	scan_requested: false,
	scan_requested_by: null,
	scan_requested_at: null,
	items: { extracted: 2, certified: 0 },
	...overrides,
});

type GraphNode = DocumentGraphNode;
type GraphLink = DocumentGraphLink;

/** A node of the documents' graph, its own statement among its items when a document made it. */
export const node = (
	id: string,
	kind: string,
	name: string,
	overrides: Partial<GraphNode> = {},
): GraphNode => {
	const madeByDocument = kind !== 'Document' && overrides.source !== 'semantic';
	return {
		id,
		kind,
		name,
		text: null,
		source: kind === 'Term' ? 'document' : null,
		state: madeByDocument ? ReviewState.Extracted : null,
		items: madeByDocument ? [item({ kind, id, name, text: null, synonyms: [] })] : [],
		...overrides,
	};
};

/** A stated relationship, with its statement. */
export const link = (
	kind: string,
	source: GraphNode,
	target: GraphNode,
	overrides: Partial<GraphLink> = {},
): GraphLink => ({
	id: `${kind}-${source.id}-${target.id}`,
	kind,
	source: source.id,
	target: target.id,
	name: null,
	cardinality: null,
	state: kind === 'CITES' ? null : ReviewState.Extracted,
	item:
		kind === 'CITES'
			? null
			: item({
					kind,
					id: `${kind}-${source.id}-${target.id}`,
					name: `${source.name} ${kind} ${target.name}`,
					text: overrides.cardinality ?? null,
					synonyms: [],
					source: { kind: source.kind, id: source.id, name: source.name },
					target: { kind: target.kind, id: target.id, name: target.name },
				}),
	...overrides,
});
