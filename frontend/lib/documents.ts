// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import type { DocumentItem } from '@/types/documents';

/** How each kind of statement is named on screen. */
export const ITEM_KIND_LABEL: Record<string, string> = {
	Term: 'Term',
	Acronym: 'Acronym',
	Role: 'Role',
	System: 'System',
	Process: 'Process',
	Step: 'Step',
	BusinessRule: 'Business rule',
	IS_A: 'Is a',
	PART_OF: 'Part of',
	RELATED_TO: 'Related to',
	PERFORMS: 'Performs',
	USES: 'Uses',
	ABOUT: 'About',
	SAME_AS: 'Same as',
	addition: 'Added to',
	Document: 'Document',
	Table: 'Table',
	Column: 'Column',
	Schema: 'Schema',
};

export const itemKindLabel = (kind: string | null | undefined): string =>
	kind == null ? '' : (ITEM_KIND_LABEL[kind] ?? kind);

/** The file name of a project-relative path. */
export const fileName = (path: string | null | undefined): string =>
	path == null ? '' : (path.split('/').pop() ?? path);

type Place = {
	page?: number | null;
	heading?: string | null;
	sheet?: string | null;
	cell_range?: string | null;
};

/** Where in its file a passage is: its page, heading path, and sheet and cells. */
export const passagePlace = ({ page, heading, sheet, cell_range }: Place): string =>
	[
		page != null ? `page ${page}` : null,
		heading || null,
		sheet ? (cell_range ? `sheet ${sheet}, cells ${cell_range}` : `sheet ${sheet}`) : null,
	]
		.filter(Boolean)
		.join(' · ');

/** A statement in a line: a node's name, or what a relationship or addition says. */
export const itemTitle = (item: DocumentItem): string => {
	const source = item.source?.name ?? '';
	const target = item.target?.name ?? '';
	switch (item.kind) {
		case 'IS_A':
			return `${source} is a kind of ${target}`;
		case 'PART_OF':
			return `${source} is part of ${target}`;
		case 'RELATED_TO':
			return `${source} ${item.name ?? 'is related to'} ${target}`;
		case 'PERFORMS':
			return `${source} performs: ${target}`;
		case 'USES':
			return `${source} uses ${target}`;
		case 'ABOUT':
			return `${source.replace(/\.$/, '')}, about ${target}`;
		case 'SAME_AS':
			return `${source} is the same as ${target}`;
		case 'addition':
			return `${itemKindLabel(item.target?.kind)} ${target}`;
		default:
			return item.name ?? '';
	}
};

/** Synonyms with the language of each translation, as "kund (sv)". */
export const synonymsText = (item: Pick<DocumentItem, 'synonyms' | 'languages'>): string =>
	item.synonyms
		.map((synonym) => {
			const language = item.languages?.[synonym];
			return language ? `${synonym} (${language})` : synonym;
		})
		.join(', ');

const RELATION_WORDS: Record<string, string> = {
	IS_A: 'is a kind of',
	PART_OF: 'is part of',
	RELATED_TO: 'is related to',
	PERFORMS: 'performs',
	USES: 'uses',
	ABOUT: 'is about',
	SAME_AS: 'is the same as',
};

/**
 * A statement named by its kind and name, as a chat answer's sources list
 * it; a relationship's name as the backend gives it (`Backorder IS_A Order
 * line`) reads as a sentence.
 */
export const statementText = (kind: string, name: string | null): string => {
	const words = RELATION_WORDS[kind];
	if (words != null && name?.includes(` ${kind} `))
		return name.replace(` ${kind} `, ` ${words} `);
	return `${itemKindLabel(kind)} ${name ?? ''}`.trim();
};
