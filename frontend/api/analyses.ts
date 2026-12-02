// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { pageQuery, requests } from './requests';
import type { AnalysisState } from '@/enums/analysis';
import type { CustomAnalysis, SavedQueryRows, SuggestionDecision } from '@/types/analysis';
import type { ApiPagedResponse, PageParams, ResponseWithCount, ResponseWithError } from './types';

/** One page of the list: `count` is this page, `total` every match. */
type ListResult = ResponseWithCount<CustomAnalysis[]> & { total: number };
type ListResponse = ApiPagedResponse<CustomAnalysis[]>;

export type CustomAnalysesListParams = PageParams & {
	/** Case-insensitive substring filter on the analysis name. */
	query?: string;
};

type SuggestionsResponse = ResponseWithError<ResponseWithCount<CustomAnalysis[]>>;
type DecisionResponse = ResponseWithError<{ data: SuggestionDecision }>;
type RunResponse = ResponseWithError<{ data: SavedQueryRows }>;

export const analyses = {
	list: (params?: CustomAnalysesListParams): Promise<ListResponse> =>
		requests.get<ListResult>('custom-analyses', {
			...(params?.query ? { query: params.query } : {}),
			...pageQuery(params),
		}),
	/** The questions the ontology suggested, of every database. */
	suggestions: (states?: AnalysisState[]): Promise<SuggestionsResponse> =>
		requests.get<ResponseWithCount<CustomAnalysis[]>>('custom-analyses/suggestions', {
			...(states?.length ? { state: states } : {}),
		}),
	certify: (id: string): Promise<DecisionResponse> =>
		requests.post<{ data: SuggestionDecision }>(
			`custom-analyses/${encodeURIComponent(id)}/certify`,
		),
	reject: (id: string): Promise<DecisionResponse> =>
		requests.post<{ data: SuggestionDecision }>(
			`custom-analyses/${encodeURIComponent(id)}/reject`,
		),
	/** Runs a suggestion's saved query in the semantic layer. */
	run: (id: string): Promise<RunResponse> =>
		requests.post<{ data: SavedQueryRows }>(`custom-analyses/${encodeURIComponent(id)}/run`),
};
