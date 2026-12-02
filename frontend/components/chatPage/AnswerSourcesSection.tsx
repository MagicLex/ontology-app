// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from 'react';
import { formatDate } from '@/common/date';
import { IconName } from '@/common/icons';
import { AnswerCard } from './AnswerCard';
import type {
	AnswerSources,
	SourceEntityResolution,
	SourceEntitySpelling,
	SourceModels,
} from '@/types/answerSources';

const TIME = 'MMM DD YYYY HH:mm:ss';

const seconds = (from: string, to: string): string =>
	`${((new Date(to).getTime() - new Date(from).getTime()) / 1000).toFixed(1)} s`;

const modelsText = (models: SourceModels): string => {
	const named = [
		models.reasoning_llm ? `${models.reasoning_llm} (reasoning)` : null,
		models.non_reasoning_llm ? `${models.non_reasoning_llm} (non-reasoning)` : null,
		models.embedding ? `${models.embedding} (embeddings)` : null,
	].filter(Boolean);
	return named.length > 0 ? named.join(', ') : 'none';
};

const METHODS: Record<string, string> = {
	normalised: 'matched a stored spelling',
	embedding: 'nearest stored name',
};

const spellingText = (spelling: SourceEntitySpelling): string => {
	const where = [spelling.database, spelling.schema_name, spelling.table, spelling.column]
		.filter(Boolean)
		.join('.');
	return `${where}: ${spelling.values.map((value) => `'${value}'`).join(', ')}`;
};

const resolutionText = (resolution: SourceEntityResolution): string => {
	const entity = resolution.canonical_name
		? `${resolution.term} "${resolution.canonical_name}"`
		: `a ${resolution.term} (name withheld: personal data)`;
	const method = METHODS[resolution.method] ?? resolution.method;
	const score = resolution.method === 'embedding' ? `, similarity ${resolution.score}` : '';
	return `"${resolution.mention}" is ${entity}, ${method}${score}.`;
};

const Resolution = ({ resolution }: { resolution: SourceEntityResolution }) => (
	<li>
		{resolutionText(resolution)}
		{(resolution.spellings.length > 0 || resolution.omitted > 0) && (
			<ul className="list-disc pl-5">
				{resolution.spellings.map((spelling) => (
					<li key={`${spelling.database}.${spelling.table}.${spelling.column}`}>
						<span className="font-mono">{spellingText(spelling)}</span>
					</li>
				))}
				{resolution.omitted > 0 && <li>{resolution.omitted} more spellings not given</li>}
			</ul>
		)}
	</li>
);

const Row = ({ label, children }: { label: string; children: ReactNode }) => (
	<div>
		<dt className="inline text-muted-foreground">{label}: </dt>
		<dd className="inline">{children}</dd>
	</div>
);

type AnswerSourcesSectionProps = {
	sources: AnswerSources;
	className?: string;
};

/** The collapsed "Sources" card under an answer. */
export const AnswerSourcesSection = ({ sources, className }: AnswerSourcesSectionProps) => {
	const semantic = sources.semantic_query;
	const passages = sources.passages ?? [];
	const cited = passages.filter((passage) => passage.number != null).length;

	return (
		<AnswerCard label="Sources" icon={IconName.Database} collapsible className={className}>
			<dl className="space-y-1 leading-relaxed text-foreground">
				<Row label="Question">{sources.question}</Row>
				<Row label="Asked">
					{formatDate(sources.started_at, TIME)}, answered in{' '}
					{seconds(sources.started_at, sources.finished_at)}
				</Row>
				<Row label="Ontology generation">
					{sources.ontology_generation ?? 'none published'}
				</Row>
				<Row label="Semantic layer">
					{semantic ? (
						<>
							saved query <span className="font-mono">{semantic.saved_query}</span> of
							project <span className="font-mono">{semantic.project}</span>,{' '}
							{semantic.build == null ? 'build not known' : `build ${semantic.build}`}
						</>
					) : (
						'no query ran for this answer'
					)}
				</Row>
				<Row label="Models">{modelsText(sources.models)}</Row>
				{passages.length > 0 && (
					<Row label="Documents">
						{cited === 1 ? '1 passage cited' : `${cited} passages cited`}
						{passages.length > cited
							? `, ${passages.length - cited} used to plan the query`
							: ''}
					</Row>
				)}
				<Row label="Entity resolutions">
					{sources.entity_resolutions.length === 0
						? 'none'
						: `${sources.entity_resolutions.length} applied`}
					{sources.entity_resolution_skipped
						? `; skipped: ${sources.entity_resolution_skipped}`
						: ''}
				</Row>
			</dl>
			{sources.entity_resolutions.length > 0 && (
				<ul
					aria-label="Entity resolutions"
					className="list-disc space-y-1 pl-5 leading-relaxed text-foreground"
				>
					{sources.entity_resolutions.map((resolution) => (
						<Resolution
							key={`${resolution.mention}-${resolution.entity_id}`}
							resolution={resolution}
						/>
					))}
				</ul>
			)}
		</AnswerCard>
	);
};
