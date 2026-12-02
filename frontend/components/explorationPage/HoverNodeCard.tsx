// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Icon, IconName } from '@/common/icons';
import { catalogNodeInfo } from '@/components/dataPage/catalog-node-utils';
import { ExplorationLayer } from '@/enums/exploration';
import type { ExplorationNode } from '@/types/exploration';
import { TermSource, termSource } from './documentViews';
import { STATED_KIND_INFO } from './statedKinds';

type HoverNodeCardProps = {
	node: ExplorationNode;
	x: number;
	y: number;
};

/** Read-only preview card that follows the cursor while hovering a graph node. */
export const HoverNodeCard = ({ node, x, y }: HoverNodeCardProps) => {
	const isSemantic = node.layer === ExplorationLayer.Semantic;
	const stated = isSemantic && node.nodeType !== 'term' ? STATED_KIND_INFO[node.nodeType] : null;
	const term = node.layer === ExplorationLayer.Semantic && node.nodeType === 'term' ? node : null;

	return (
		<aside
			// Graph canvas positions are runtime coordinates and cannot be static Tailwind classes.
			// Read-only preview: pointer-events-none so it never intercepts hover/click
			// on the graph beneath it. Actionable links only live in the click card.
			style={{ left: x, top: y }}
			className="pointer-events-none absolute z-30 w-[min(25rem,calc(100%-2rem))] rounded-lg border border-border bg-card p-3 shadow-xl"
		>
			<div className="flex items-start gap-2">
				<Icon
					name={
						node.layer === ExplorationLayer.Semantic
							? (stated?.icon ?? IconName.Terms)
							: catalogNodeInfo[node.nodeType].icon
					}
					className={`mt-0.5 h-5 w-5 shrink-0 ${
						isSemantic ? 'text-primary' : 'text-(--node-table)'
					}`}
				/>
				<div className="min-w-0 flex-1">
					<div className="flex items-baseline gap-2">
						<h2 className="truncate text-sm font-semibold text-foreground">
							{node.name}
						</h2>
						<span className="shrink-0 text-xs capitalize text-muted-foreground">
							{node.layer === ExplorationLayer.Semantic
								? (stated?.title ??
									(term == null
										? 'Term'
										: termSource(term) === TermSource.Glossary
											? 'Glossary term'
											: 'Term from data'))
								: catalogNodeInfo[node.nodeType].title}
						</span>
					</div>
					{node.layer === ExplorationLayer.Data && (
						<p className="mt-0.5 truncate text-xs text-muted-foreground">
							{node.databaseName} • {node.schemaName}
						</p>
					)}
					{term != null && term.synonyms.length > 0 && (
						<p className="mt-0.5 truncate text-xs text-muted-foreground">
							Synonyms: {term.synonyms.join(', ')}
						</p>
					)}
					<p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">
						{node.description || 'No Description'}
					</p>
				</div>
			</div>

			{node.layer === ExplorationLayer.Data ? (
				<dl className="mt-3 grid grid-cols-3 overflow-hidden rounded-md border border-border text-xs">
					{[
						{ label: 'Columns', value: node.columnsCount },
						{ label: 'Terms', value: node.termsCount },
						{ label: 'Related Tables', value: node.relationshipCount },
					].map((item, index) => (
						<div
							key={item.label}
							className={`px-3 py-2 ${index < 2 ? 'border-r border-border' : ''}`}
						>
							<dt className="text-muted-foreground">{item.label}</dt>
							<dd className="mt-0.5 font-medium text-foreground">{item.value}</dd>
						</div>
					))}
				</dl>
			) : term == null ? null : (
				<dl className="mt-3 grid grid-cols-2 overflow-hidden rounded-md border border-border text-xs">
					{[
						{ label: 'Related Terms', value: term.relationshipCount },
						{ label: 'Attribute Columns', value: term.columnAttributesCount },
					].map((item, index) => (
						<div
							key={item.label}
							className={`px-3 py-2 ${index === 0 ? 'border-r border-border' : ''}`}
						>
							<dt className="text-muted-foreground">{item.label}</dt>
							<dd className="mt-0.5 font-medium text-foreground">{item.value}</dd>
						</div>
					))}
				</dl>
			)}
		</aside>
	);
};
