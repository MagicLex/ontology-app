// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

/** Mirrors `QueryRequest.record()` in `auto_ontology/hopsworks/semantic_project.py`. */
export type SemanticRequest = {
	metrics: string[];
	group_by: string[];
	where: string[];
	filters: { group_by: string; op: string; value: unknown }[];
	having: { metric: string; op: string; value: unknown }[];
	/** A leading `-` sorts descending. */
	order_by: string[];
	limit: number | null;
	time_range: { start: string | null; end: string | null } | null;
	/** `false` lists every row, not each distinct combination. */
	apply_group_by: boolean;
};

/** States of a drafted metric, as `auto_ontology/dal/schema.py` names them. */
export type MetricDraftState =
	| 'pending_confirmation'
	| 'confirming'
	| 'completed'
	| 'pending_promotion'
	| 'failed';

/** Mirrors `MetricDraft` in `auto_ontology/server/models.py`. */
export type MetricDraft = {
	id: string;
	name: string;
	label: string;
	/** What a confirmation names: the sha256 of `definition`. */
	hash: string;
	words: string;
	/** The YAML saved as `models/drafted/<name>.yml` once confirmed. */
	definition: string;
	state: MetricDraftState;
	/** The semantic layer's message when the confirmation failed or waits. */
	message: string | null;
	build_id: number | null;
};

/**
 * What an answer asked of the system's semantic project, and what the
 * gateway said of the run. Mirrors `SourceSemanticQuery` in
 * `auto_ontology/server/models.py`; fields absent from older answers.
 */
export type SemanticQuery = {
	project: string;
	saved_query?: string | null;
	build: number | null;
	/**
	 * `metric_query`, `listing`, `draft`, `no_metric_fits`, `no_dimension`, `information`,
	 * `document`, `redraw`, `about_result`, `no_earlier_turn` or `refused`.
	 */
	kind?: string | null;
	request?: SemanticRequest | null;
	/** The SQL the gateway planned, which is what Trino ran. */
	sql?: string | null;
	rows?: number | null;
	/** The answer keeps fewer rows than came back. */
	cut?: boolean | null;
	/** The gateway's row cap cut the result. */
	truncated?: boolean | null;
	/** `hit`, `miss` or `bypass`. */
	cache?: string | null;
	/** An export the rows were read from, as `export:<name>`. */
	served_from?: string | null;
	stale?: boolean | null;
	/** What a `no_dimension` answer says has to be added. */
	missing?: string | null;
	explanation?: string | null;
	draft?: MetricDraft | null;
	/** Whether a query's answer also says what the documents state; null without documents. */
	with_documents?: boolean | null;
	/** The statements of documents that decided the query. */
	document_items?: { kind: string; id: string; name: string | null; state: string }[] | null;
	/** Why the answer was given without what the documents state. */
	documents_left_out?: string | null;
	/** The earlier turn of the conversation the answer is about, or its query was built from. */
	refers_to?: { turn: number; message_id: string | null; question: string } | null;
};

/** A question answered through the semantic layer, as a confirmed draft answers it. */
export type SemanticAnswer = {
	response?: string | null;
	sql_code?: string | null;
	sql_columns?: string[];
	sql_response_from_db?: string[] | null;
	semantic_query?: SemanticQuery | null;
	error?: string | null;
};

/** `GET /api/metric-drafts/{id}` and `POST .../confirm`. */
export type MetricDraftResult = {
	draft: MetricDraft;
	answer: SemanticAnswer | null;
};
