// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useMemo, type ReactNode } from 'react';
import type { ChatMessage } from '@/types/chat';
import { CodeBlock } from '@/common/CodeBlock';
import { formatDate } from '@/common/date';
import { parseSqlResponse, type ParsedTable } from '@/lib/parseSqlResponse';
import { IconName } from '@/common/icons';
import { SqlBlock } from '@/common/SqlBlock';
import { AnswerCard } from './AnswerCard';
import { AnswerCitations } from './AnswerCitations';
import { AnswerSourcesSection } from './AnswerSourcesSection';
import { DraftMetricCard } from './DraftMetricCard';
import { DynamicTable } from './DynamicTable';
import { FormattedContent } from './FormattedContent';
import { SemanticQuerySection } from './SemanticQuerySection';

type SingleCellResult = { column: string; value: string };

type QueryResultsSectionProps = {
	sqlResponse: string | undefined;
	parsedTable: ParsedTable | null;
	singleCell: SingleCellResult | null;
};

const QueryResultsSection = ({
	sqlResponse,
	parsedTable,
	singleCell,
}: QueryResultsSectionProps) => {
	const rows = parsedTable?.rows.length;
	return (
		<AnswerCard
			label="Query results"
			icon={IconName.Table}
			meta={
				rows != null && !singleCell ? (
					<span className="shrink-0 text-muted-foreground">
						{rows === 1 ? '1 row' : `${rows.toLocaleString()} rows`}
					</span>
				) : undefined
			}
		>
			{!sqlResponse && <p className="text-muted-foreground italic">null</p>}
			{sqlResponse && singleCell && (
				<p className="flex flex-wrap items-baseline gap-x-2">
					<span className="text-muted-foreground">{singleCell.column}</span>
					<span className="text-base font-semibold text-foreground tabular-nums">
						{singleCell.value}
					</span>
				</p>
			)}
			{sqlResponse && parsedTable && !singleCell && <DynamicTable table={parsedTable} />}
			{sqlResponse && !parsedTable && <CodeBlock code={sqlResponse} title="Raw" />}
		</AnswerCard>
	);
};

type MessageBubbleProps = {
	message: ChatMessage;
	/** Under an answer's parts: what can be done with it. */
	footer?: ReactNode;
	/** The message a link led to, which is marked. */
	highlighted?: boolean;
};

/** The id of the element of the message the server keeps under `persistedId`. */
export const messageElementId = (persistedId: string): string => `message-${persistedId}`;

const HIGHLIGHT_CLASS = 'rounded-md outline-2 outline-offset-8 outline-primary/50';

/** True when the assistant message embeds a ResultChart fence (illumex Message 2). */
const hasEmbeddedChart = (content: string): boolean =>
	/(^|\n)```(?:chart|chart-carousel)\b/.test(content);

export const MessageBubble = ({ message, footer, highlighted = false }: MessageBubbleProps) => {
	const isUser = message.role === 'user';
	const elementId =
		message.persistedId != null ? messageElementId(message.persistedId) : undefined;
	const parsedTable = useMemo(() => parseSqlResponse(message.sqlResponse), [message.sqlResponse]);

	const singleCellResult = useMemo<SingleCellResult | null>(() => {
		if (!parsedTable) return null;
		if (parsedTable.rows.length !== 1 || parsedTable.columns.length !== 1) return null;
		const [column] = parsedTable.columns;
		return { column, value: parsedTable.rows[0][column] ?? '' };
	}, [parsedTable]);

	// Illumex layout:
	// Message 1 — text + SQL (no table)
	// Message 2 — charts only, OR table only
	const showCharts = !isUser && hasEmbeddedChart(message.content);
	// An answer through the semantic layer shows its query with the SQL the
	// gateway planned in place of a bare SQL block.
	const semanticQuery = isUser || showCharts ? undefined : message.semanticQuery;
	const draft = isUser ? undefined : (message.draft ?? message.semanticQuery?.draft ?? undefined);
	const showSql = !isUser && Boolean(message.sql) && !showCharts && !semanticQuery;
	const showQueryResults = !isUser && !showCharts && Boolean(message.sqlResponse);
	const showText = Boolean(message.content.trim());
	const sources = isUser ? undefined : message.sources;

	const time = (
		<time className="block text-[11px] text-muted-foreground">
			{formatDate(message.timestamp, 'HH:mm')}
		</time>
	);

	// As the factory chat has it: the member's message a tinted block on the
	// right, the answer plain text on the page with its parts as cards.
	if (isUser) {
		return (
			<div id={elementId} className="ml-10 flex flex-col items-end gap-1">
				<div className="max-w-full rounded-lg bg-primary/10 px-3 py-2 text-sm whitespace-pre-wrap text-foreground wrap-anywhere">
					{message.content}
				</div>
				{time}
			</div>
		);
	}

	return (
		<div
			id={elementId}
			className={`flex min-w-0 flex-col gap-2 ${highlighted ? HIGHLIGHT_CLASS : ''}`}
		>
			{showText && (
				<FormattedContent
					content={message.content}
					className="text-sm leading-relaxed text-foreground"
				/>
			)}
			{draft && <DraftMetricCard draft={draft} />}
			{showQueryResults && (
				<QueryResultsSection
					sqlResponse={message.sqlResponse}
					parsedTable={parsedTable}
					singleCell={singleCellResult}
				/>
			)}
			{sources?.passages && sources.passages.length > 0 && (
				<AnswerCitations passages={sources.passages} />
			)}
			{semanticQuery && <SemanticQuerySection query={semanticQuery} sql={message.sql} />}
			{showSql && <SqlBlock sql={message.sql!} />}
			{sources && <AnswerSourcesSection sources={sources} />}
			{footer}
			{time}
		</div>
	);
};
