// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

/** Mirrors the document models of `auto_ontology/server/models.py`. Times are ISO 8601 UTC. */

import type { ReviewState } from '@/enums/documents';

/** Where a document states something, and the link that opens the file there. */
export type DocumentCitation = {
	document_id: string;
	path: string | null;
	passage_id: string | null;
	quote: string | null;
	/** A PDF's 1-based page. */
	page?: number | null;
	heading?: string | null;
	sheet?: string | null;
	cell_range?: string | null;
	/** `text` or `scan`; null when the passages feature group could not say. */
	origin?: string | null;
	link?: string | null;
};

/** A node a statement is about or between. */
export type DocumentItemEnd = {
	kind: string | null;
	id: string | null;
	name: string | null;
};

/**
 * A statement a document made: a node (`Term`, `Acronym`, `Role`, `System`,
 * `Process`, `Step`, `BusinessRule`), a relationship (`IS_A`, `PART_OF`,
 * `RELATED_TO`, `PERFORMS`, `USES`, `ABOUT`, `SAME_AS`) from `source` to
 * `target`, or an `addition` to `target`. `text` is a definition, what an
 * addition adds, or a relationship's cardinality.
 */
export type DocumentItem = {
	kind: string;
	id: string;
	name: string | null;
	state: ReviewState;
	decided_by: string | null;
	decided_at: string | null;
	source_lost: boolean;
	source: DocumentItemEnd | null;
	target: DocumentItemEnd | null;
	text: string | null;
	synonyms: string[];
	/** The language of each synonym that is a translation. */
	languages?: Record<string, string>;
	/** The values that stand for a Term in a list of codes (`D` for Delivered). */
	codes?: string[];
	documents: string[];
	citations: DocumentCitation[];
};

/** A document of the system, as `GET api/documents` lists it. */
export type DocumentSummary = {
	id: string;
	path: string;
	name: string | null;
	kinds: string[];
	/** Who set the kinds; null when they are the `documents` entry's. */
	kinds_set_by: string | null;
	status: string | null;
	error: string | null;
	format: string | null;
	/** Page counts are null when the documents feature group cannot be read. */
	pages: number | null;
	pages_with_text: number | null;
	pages_scanned: number | null;
	pages_skipped: number | null;
	pages_failed: number | null;
	passages: number | null;
	read_at: string | null;
	scan_requested: boolean;
	scan_requested_by: string | null;
	scan_requested_at: string | null;
	/** Statements by state; `rejected` only for a caller who may decide. */
	items: Partial<Record<ReviewState, number>>;
};

export type DocumentGraphNode = {
	id: string;
	/** Its label: `Document`, `Term`, `Role`, `System`, `BusinessRule`, `Table`, `Column` or `Schema`. */
	kind: string | null;
	name: string;
	text: string | null;
	/** A Term's: `document` when a document made it, else `semantic`. */
	source: string | null;
	/** A Term's: whether it is in the organisation's glossary (see `Term.glossary`). */
	glossary?: boolean | null;
	state: ReviewState | null;
	items: DocumentItem[];
};

export type DocumentGraphLink = {
	id: string;
	/** `IS_A`, `PART_OF`, `RELATED_TO`, `ABOUT`, `SAME_AS` or `CITES`. */
	kind: string;
	source: string;
	target: string;
	name: string | null;
	cardinality: string | null;
	state: ReviewState | null;
	item: DocumentItem | null;
};

export type DocumentGraph = {
	nodes: DocumentGraphNode[];
	links: DocumentGraphLink[];
};

/** A role performing a step or a system it uses, and the statement saying so. */
export type DocumentProcessActor = {
	id: string;
	name: string | null;
	state: ReviewState;
	via: DocumentItem;
};

export type DocumentProcessStep = {
	id: string;
	position: number;
	text: string | null;
	state: ReviewState;
	item: DocumentItem;
	roles: DocumentProcessActor[];
	systems: DocumentProcessActor[];
};

export type DocumentProcess = {
	id: string;
	name: string | null;
	state: ReviewState;
	documents: string[];
	item: DocumentItem;
	steps: DocumentProcessStep[];
};

/** `GET api/documents/processes`: the processes and their documents' business rules. */
export type DocumentProcesses = {
	processes: DocumentProcess[];
	/** Each rule once, whatever the number of processes; its `documents` say which state it. */
	rules: DocumentItem[];
};

/** Filters of `GET api/documents/items`. */
export type DocumentItemQuery = {
	document_id?: string;
	state?: string[];
	kind?: string[];
	node_id?: string;
};
