// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

/** Mirrors `AnswerSources` in `auto_ontology/server/models.py`. Times are ISO 8601 UTC. */

import type { ReviewState } from '@/enums/documents';
import type { SemanticQuery } from '@/types/semanticQuery';

/** A saved query the semantic layer ran, or the query chat wrote. */
export type SourceSemanticQuery = SemanticQuery;

export type SourceModels = {
	reasoning_llm: string | null;
	non_reasoning_llm: string | null;
	embedding: string | null;
};

/** The spellings of a resolved entity one column stores, as the agent was given them. */
export type SourceEntitySpelling = {
	database: string;
	schema_name: string | null;
	table: string;
	column: string;
	values: string[];
};

/** A name in the question resolved to an entity before the agent ran. */
export type SourceEntityResolution = {
	mention: string;
	term_id: string;
	term: string;
	entity_id: string;
	/** Null for an entity with a spelling of personal data. */
	canonical_name: string | null;
	/** `normalised` or `embedding`. */
	method: string;
	score: number;
	spellings: SourceEntitySpelling[];
	/** Spellings left out over the limit. */
	omitted: number;
};

/** A statement of a document an answer rests on. */
export type SourcePassageItem = {
	kind: string;
	id: string;
	name: string | null;
	state: ReviewState;
	/** `answer` when the answer names it, `query` when the query was planned with it. */
	used_for: 'answer' | 'query';
};

/** A passage of a document an answer rests on (HWORKS-3942 plan D8). */
export type SourcePassage = {
	/** The citation's number in the answer, null for a passage only the query used. */
	number: number | null;
	passage_id: string;
	document_id: string;
	name: string;
	path: string;
	folder: string;
	/** A PDF's 1-based page. */
	page: number | null;
	heading: string | null;
	sheet: string | null;
	cell_range: string | null;
	quote: string;
	distance: number | null;
	/** `text`, or `scan` when a vision model read a page without text. */
	origin: string;
	found_by: string;
	items: SourcePassageItem[];
	project_id: number | null;
	/** The Hopsworks file browser's address of the file at its page. */
	link: string | null;
};

/** Where one answer came from and when. */
export type AnswerSources = {
	question: string;
	/** The published ontology checkpoint; null when none was published. */
	ontology_generation: string | null;
	semantic_query: SourceSemanticQuery | null;
	models: SourceModels;
	/** The names in the question resolved to entities before the agent ran. */
	entity_resolutions: SourceEntityResolution[];
	/** Why that lookup, or its part by embedding, did not run; absent from older answers. */
	entity_resolution_skipped?: string | null;
	/** The cited passages by number, then those the query used; absent from older answers. */
	passages?: SourcePassage[];
	started_at: string;
	finished_at: string;
};
