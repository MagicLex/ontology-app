// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { IconName } from '@/common/icons';
import { PassageCitation } from '@/components/documents/PassageCitation';
import { ReviewStateChip } from '@/components/documents/ReviewStateChip';
import { statementText } from '@/lib/documents';
import type { SourcePassage } from '@/types/answerSources';
import { AnswerCard } from './AnswerCard';

const Passage = ({ passage }: { passage: SourcePassage }) => (
	<li>
		<PassageCitation
			name={passage.name}
			page={passage.page}
			heading={passage.heading}
			sheet={passage.sheet}
			cell_range={passage.cell_range}
			origin={passage.origin}
			quote={passage.quote}
			link={passage.link}
			marker={
				passage.number != null ? (
					<span className="font-semibold text-foreground">[{passage.number}]</span>
				) : undefined
			}
		>
			{passage.items.length > 0 && (
				<ul aria-label="Statements" className="flex flex-wrap gap-x-3 gap-y-1">
					{passage.items.map((item) => (
						<li
							key={`${item.kind}-${item.id}-${item.used_for}`}
							className="flex items-center gap-1.5 text-muted-foreground"
						>
							{statementText(item.kind, item.name)}
							<ReviewStateChip state={item.state} />
						</li>
					))}
				</ul>
			)}
		</PassageCitation>
	</li>
);

type AnswerCitationsProps = {
	passages: SourcePassage[];
	className?: string;
};

/**
 * The passages of documents an answer cites, by their number in its text,
 * then those its query was planned with. Renders nothing for an answer that
 * rests on no document.
 */
export const AnswerCitations = ({ passages, className }: AnswerCitationsProps) => {
	const cited = passages
		.filter((passage) => passage.number != null)
		.sort((a, b) => (a.number ?? 0) - (b.number ?? 0));
	const planned = passages.filter((passage) => passage.number == null);
	if (cited.length === 0 && planned.length === 0) return null;
	return (
		<AnswerCard
			label="Citations"
			icon={IconName.Document}
			meta={
				<span className="shrink-0 text-muted-foreground">
					{passages.length === 1 ? '1 passage' : `${passages.length} passages`}
				</span>
			}
			className={className}
		>
			{cited.length > 0 && (
				<ol className="space-y-3">
					{cited.map((passage) => (
						<Passage key={passage.passage_id} passage={passage} />
					))}
				</ol>
			)}
			{planned.length > 0 && (
				<div className={cited.length > 0 ? 'border-t border-border pt-2' : undefined}>
					<div className="mb-1.5 font-medium text-muted-foreground">
						Documents the query was planned with
					</div>
					<ul className="space-y-3">
						{planned.map((passage) => (
							<Passage key={passage.passage_id} passage={passage} />
						))}
					</ul>
				</div>
			)}
		</AnswerCard>
	);
};
