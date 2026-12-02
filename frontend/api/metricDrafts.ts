// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { requests } from './requests';
import type { ResponseWithError } from './types';
import type { MetricDraftResult } from '@/types/semanticQuery';

type DraftResponse = ResponseWithError<{ data: MetricDraftResult }>;

/** The metrics chat drafted for the caller, which only the caller confirms. */
export const metricDrafts = {
	get: (id: string): Promise<DraftResponse> =>
		requests.get<{ data: MetricDraftResult }>(`metric-drafts/${encodeURIComponent(id)}`),
	/** Add the draft to the semantic project; repeatable, it answers with where it ended. */
	confirm: (id: string, hash: string): Promise<DraftResponse> =>
		requests.post<{ data: MetricDraftResult }>(
			`metric-drafts/${encodeURIComponent(id)}/confirm`,
			{ hash },
		),
};
