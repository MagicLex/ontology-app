// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { requests } from './requests';
import type { ResponseWithCount } from './types';
import type {
	DocumentGraph,
	DocumentItem,
	DocumentItemQuery,
	DocumentProcess,
	DocumentSummary,
} from '@/types/documents';

/** The system's documents, what they state, and an owner's review and requests (HWORKS-3942). */
export const documentsApi = {
	list: () => requests.get<ResponseWithCount<DocumentSummary[]>>('documents'),

	/** 409 with the reason when no page can be scanned. */
	scan: (documentId: string) =>
		requests.post<{ data: DocumentSummary }>(
			`documents/${encodeURIComponent(documentId)}/scan`,
		),

	/** `null` gives the document back the kinds of its `documents` entry. */
	setKinds: (documentId: string, kinds: string[] | null) =>
		requests.put<{ data: DocumentSummary }>(
			`documents/${encodeURIComponent(documentId)}/kinds`,
			{ kinds },
		),

	items: ({ document_id, state, kind, node_id }: DocumentItemQuery = {}) =>
		requests.get<ResponseWithCount<DocumentItem[]>>('documents/items', {
			document_id,
			state,
			kind,
			node_id,
		}),

	certify: (item: Pick<DocumentItem, 'kind' | 'id'>) =>
		requests.post<{ data: DocumentItem }>(
			`documents/items/${encodeURIComponent(item.kind)}/${encodeURIComponent(item.id)}/certify`,
		),

	reject: (item: Pick<DocumentItem, 'kind' | 'id'>) =>
		requests.post<{ data: DocumentItem }>(
			`documents/items/${encodeURIComponent(item.kind)}/${encodeURIComponent(item.id)}/reject`,
		),

	graph: () => requests.get<{ data: DocumentGraph }>('documents/graph'),

	/** The processes, and `rules`: the business rules their documents state, each once. */
	processes: () =>
		requests.get<ResponseWithCount<DocumentProcess[]> & { rules: DocumentItem[] }>(
			'documents/processes',
		),
};
