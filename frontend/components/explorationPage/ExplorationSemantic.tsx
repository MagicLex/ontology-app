// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from 'react';

import { Button } from '@/common/Button';
import { Size, ButtonTheme } from '@/enums/button';
import { Icon, IconName } from '@/common/icons';
import { DetailLinkButton } from '@/common/DetailLinkButton';
import { PropertyRow } from '@/common/PropertyRow';
import { Text } from '@/common/Text';
import { TextVariant } from '@/enums/text';
import { ExplorationLayer } from '@/enums/exploration';
import type { DocumentGraph, DocumentGraphLink } from '@/types/documents';
import type {
	ExplorationGraph,
	ExplorationLink,
	ExplorationTermNode,
	SemanticExplorationGraph,
} from '@/types/exploration';
import { STATED_NODE_TYPE } from './statedKinds';

/** Build the semantic-layer graph (Terms + their relationships) from the server DTO. */
export const buildSemanticGraph = (graph: SemanticExplorationGraph): ExplorationGraph => ({
	nodes: graph.nodes.map((node) => ({
		id: node.id,
		name: node.name,
		description: node.description,
		synonyms: node.synonyms,
		layer: ExplorationLayer.Semantic as const,
		nodeType: 'term' as const,
		relationshipCount: node.relationship_count,
		columnAttributesCount: node.column_attributes_count,
		glossary: node.glossary ?? false,
	})),
	links: graph.links.map((link) => ({
		source: link.source,
		target: link.target,
		relationshipTypes: link.relationship_types ?? [],
	})),
});

const STATEMENT_LABEL: Record<string, string> = {
	IS_A: 'is a',
	PART_OF: 'part of',
	ABOUT: 'about',
	SAME_AS: 'same as',
};

// A cardinality as the document words it, in the short form an edge's label
// has room for.
const CARDINALITY: Record<string, string> = {
	'one to one': '1:1',
	'one to many': '1:n',
	'many to one': 'n:1',
	'many to many': 'n:m',
};

/** What a stated edge says on the canvas: `is a`, or a relationship's name and cardinality. */
export const statementLabel = (link: DocumentGraphLink): string => {
	if (link.kind !== 'RELATED_TO') return STATEMENT_LABEL[link.kind] ?? link.kind;
	const name = link.name ?? 'related to';
	if (!link.cardinality) return name;
	return `${name} ${CARDINALITY[link.cardinality.toLowerCase()] ?? `(${link.cardinality})`}`;
};

const pairKey = (a: string, b: string) => (a < b ? `${a}|${b}` : `${b}|${a}`);

/**
 * The semantic graph with what documents state drawn into it (plan D13):
 * their Terms beside those from data, marked by `source`; their roles,
 * systems, business rules and documents, and what those link to; the stated
 * relationships as labelled edges, which take the place of a shared-table
 * edge between the same two Terms; and each node's `CITES` to its
 * documents. Without documents the graph is returned as it is.
 */
export const mergeDocumentGraph = (
	graph: ExplorationGraph,
	documents: DocumentGraph | null,
): ExplorationGraph => {
	if (documents == null || documents.nodes.length === 0) return graph;
	const neighbours = new Map<string, Set<string>>();
	const touch = (a: string, b: string) => {
		if (!neighbours.has(a)) neighbours.set(a, new Set());
		neighbours.get(a)?.add(b);
	};
	documents.links.forEach((link) => {
		touch(link.source, link.target);
		touch(link.target, link.source);
	});
	const degree = (id: string) => neighbours.get(id)?.size ?? 0;

	const nodes = new Map(graph.nodes.map((node) => [node.id, node]));
	documents.nodes.forEach((stated) => {
		const nodeType = STATED_NODE_TYPE[stated.kind ?? ''];
		if (nodeType == null) return;
		const existing = nodes.get(stated.id);
		if (nodeType === 'term') {
			const base =
				existing?.layer === ExplorationLayer.Semantic && existing.nodeType === 'term'
					? existing
					: null;
			nodes.set(stated.id, {
				id: stated.id,
				name: base?.name ?? stated.name,
				description: base?.description ?? stated.text,
				synonyms: base?.synonyms ?? [
					...new Set(stated.items.flatMap((item) => item.synonyms)),
				],
				layer: ExplorationLayer.Semantic,
				nodeType: 'term',
				relationshipCount: (base?.relationshipCount ?? 0) + degree(stated.id),
				columnAttributesCount: base?.columnAttributesCount ?? 0,
				source: stated.source,
				glossary: base?.glossary === true || stated.glossary === true,
				statement: stated,
			});
			return;
		}
		if (existing != null) return;
		nodes.set(stated.id, {
			id: stated.id,
			name: stated.name,
			description: stated.text,
			layer: ExplorationLayer.Semantic,
			nodeType,
			relationshipCount: degree(stated.id),
			statement: stated,
		});
	});

	const stated = new Map<string, ExplorationLink>();
	documents.links.forEach((link) => {
		const key = pairKey(link.source, link.target);
		const found = stated.get(key);
		if (link.kind === 'CITES') {
			if (found == null) {
				stated.set(key, {
					source: link.source,
					target: link.target,
					relationshipTypes: [],
					cites: true,
				});
			}
			return;
		}
		if (found == null || found.cites) {
			stated.set(key, {
				source: link.source,
				target: link.target,
				relationshipTypes: [link.kind],
				statements: [link],
				label: statementLabel(link),
			});
			return;
		}
		found.statements = [...(found.statements ?? []), link];
		found.relationshipTypes = [...found.relationshipTypes, link.kind];
		found.label = `${found.label} · ${statementLabel(link)}`;
	});
	const links = graph.links.filter(
		(link) => !stated.get(pairKey(link.source, link.target))?.statements,
	);
	return { nodes: [...nodes.values()], links: [...links, ...stated.values()] };
};

type ActiveTermCardProps = {
	node: ExplorationTermNode;
	onClose: () => void;
	onView: () => void;
	onShowRelationships: () => void;
	onShowColumnAttributes: () => void;
	/** What documents state of the Term, under its own details. */
	children?: ReactNode;
};

/** Detail card shown when a Term node is selected on the semantic graph. */
export const ActiveTermCard = ({
	node,
	onClose,
	onView,
	onShowRelationships,
	onShowColumnAttributes,
	children,
}: ActiveTermCardProps) => (
	<section className="absolute right-4 top-20 bottom-28 z-20 flex w-[380px] flex-col overflow-hidden rounded-lg border border-border bg-card shadow-xl">
		<header className="flex shrink-0 items-center justify-between border-b border-border px-4 py-2.5">
			<p className="text-xs font-semibold text-foreground">
				Showing info on this Semantic Object
			</p>
			<Button
				theme={ButtonTheme.IconNeutral}
				size={Size.SMALL}
				iconOnly
				type="button"
				onClick={onClose}
				aria-label="Close term details"
			>
				<Icon name={IconName.Close} className="h-4 w-4" />
			</Button>
		</header>
		<div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
			<div className="flex items-start gap-2">
				<Icon name={IconName.Terms} className="mt-0.5 h-5 w-5 shrink-0 text-foreground" />
				<div className="min-w-0 flex-1 space-y-1">
					<Text as="h2" text={node.name} variant={TextVariant.Heading} />
					{node.synonyms.length > 0 && (
						<Text as="p" variant={TextVariant.Caption}>
							Synonyms: {node.synonyms.join(', ')}
						</Text>
					)}
				</div>
			</div>
			<div className="self-start">
				<Button
					theme={ButtonTheme.Primary}
					size={Size.SMALL}
					type="button"
					onClick={onView}
				>
					View Term
				</Button>
			</div>
			<div className="flex flex-col gap-2">
				<PropertyRow label="Name" value={node.name} />
				<PropertyRow label="Description" value={node.description ?? ''} />
				<PropertyRow label="ID" value={node.id} monospace />
			</div>
			<div className="grid grid-cols-2 gap-2">
				<span className="flex items-center justify-between gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs text-foreground">
					Related Terms: {node.relationshipCount}
					<DetailLinkButton
						count={node.relationshipCount}
						onClick={onShowRelationships}
						label="View related Terms"
					/>
				</span>
				<span className="flex items-center justify-between gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs text-foreground">
					Attribute Columns: {node.columnAttributesCount}
					<DetailLinkButton
						count={node.columnAttributesCount}
						onClick={onShowColumnAttributes}
						label="View Attribute Columns"
					/>
				</span>
			</div>
			{children}
		</div>
	</section>
);
