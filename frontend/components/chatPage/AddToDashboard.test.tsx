// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { dashboardApi } from '@/api/dashboard';
import { toMessage, type ConversationDetail } from '@/api/conversations';
import { Notifier } from '@/common/notifier';
import { tileAnswerId } from '@/lib/answerMessages';
import { ORDERS_BY_STATUS } from '@/test/dashboard';
import { EDITOR, renderWithMe } from '@/test/renderWithMe';
import type { ChatMessage } from '@/types/chat';
import { MessageList } from './MessageList';

const CONVERSATION = ORDERS_BY_STATUS.source!.conversation_id!;
const ANSWER = ORDERS_BY_STATUS.source!.message_id!;

type Stored = ConversationDetail['messages'][number];

const stored = (id: string, fields: Partial<Stored>): ChatMessage =>
	toMessage({
		id,
		conversation_id: CONVERSATION,
		role: 'assistant',
		content: '',
		sql_code: null,
		sql_response: null,
		created_at: '2026-12-01T09:12:00Z',
		...fields,
	});

const QUESTION = stored('q1', { role: 'user', content: ORDERS_BY_STATUS.title });
// An answer as the chat keeps it: the text with its semantic query, then its chart.
const ANSWERED = stored(ANSWER, {
	content: '31 orders were delivered, 7 shipped and 4 cancelled.',
	sql_code: ORDERS_BY_STATUS.result!.semantic_query.sql ?? null,
	semantic_query: ORDERS_BY_STATUS.result!.semantic_query,
});
const CHART = stored('m2', {
	content: '```chart\n' + JSON.stringify(ORDERS_BY_STATUS.result!.chart) + '\n```',
});
const FROM_DOCUMENTS = [
	stored('q2', { role: 'user', content: 'What is a backorder?' }),
	stored('a2', {
		content: 'A backorder is an order line that waits for stock [1].',
		semantic_query: { project: 'sales_ontology', build: 5140, kind: 'document' },
	}),
];
const DRAFTED = [
	stored('q3', { role: 'user', content: 'What is the average order value?' }),
	stored('a3', {
		content: 'No metric of the semantic project measures this. I drafted one.',
		semantic_query: { project: 'sales_ontology', build: 5140, kind: 'draft' },
	}),
];

/** The chat's message list, keeping which answers are tiles as the chat page does. */
const Chat = ({ messages, tiles = [] }: { messages: ChatMessage[]; tiles?: string[] }) => {
	const [added, setAdded] = useState<ReadonlySet<string>>(new Set(tiles));
	return (
		<>
			<MessageList
				messages={messages}
				isLoading={false}
				steps={[]}
				dashboard={{
					conversationId: CONVERSATION,
					tiles: added,
					onAdded: (tile) =>
						setAdded((prev) => new Set(prev).add(tile.source!.message_id!)),
				}}
			/>
			<Notifier />
		</>
	);
};

beforeAll(() => {
	// jsdom does not lay out, so it has nothing to scroll.
	Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
});

describe('Add to dashboard', () => {
	it('saves an answer that ran a query as a tile, and then says it is one', async () => {
		const add = vi.spyOn(dashboardApi, 'addTile').mockResolvedValue({ data: ORDERS_BY_STATUS });
		renderWithMe(<Chat messages={[QUESTION, ANSWERED, CHART]} />, EDITOR);

		fireEvent.click(screen.getByRole('button', { name: 'Add to dashboard' }));

		expect(await screen.findByText('On the dashboard.')).toBeTruthy();
		expect(add).toHaveBeenCalledWith(CONVERSATION, ANSWER);
		expect(screen.queryByRole('button', { name: 'Add to dashboard' })).toBeNull();
		expect(screen.getByRole('link', { name: 'Open dashboard' }).getAttribute('href')).toBe(
			'/dashboard',
		);
		expect(screen.getByText('Added to the dashboard')).toBeTruthy();
	});

	it('is offered under the answer’s chart or table, once', () => {
		const table = stored('m2', {
			sql_response: JSON.stringify(ORDERS_BY_STATUS.result!.rows),
		});
		renderWithMe(<Chat messages={[QUESTION, ANSWERED, table]} />, EDITOR);

		const buttons = screen.getAllByRole('button', { name: 'Add to dashboard' });
		expect(buttons).toHaveLength(1);
		const results = screen.getByRole('region', { name: 'Query results' });
		expect(
			results.compareDocumentPosition(buttons[0]) & Node.DOCUMENT_POSITION_FOLLOWING,
		).toBeTruthy();
	});

	it('says an answer is on the dashboard already', () => {
		renderWithMe(<Chat messages={[QUESTION, ANSWERED, CHART]} tiles={[ANSWER]} />, EDITOR);

		expect(screen.getByText('On the dashboard.')).toBeTruthy();
		expect(screen.queryByRole('button', { name: 'Add to dashboard' })).toBeNull();
	});

	it('is not offered for an answer from the documents alone or a drafted metric', () => {
		renderWithMe(<Chat messages={[...FROM_DOCUMENTS, ...DRAFTED]} />, EDITOR);

		expect(screen.getByText(/waits for stock/)).toBeTruthy();
		expect(screen.queryByRole('button', { name: 'Add to dashboard' })).toBeNull();
		// Whatever follows such an answer, it has no query a tile could run again.
		expect(tileAnswerId([FROM_DOCUMENTS[1], CHART], 1)).toBeNull();
		expect(tileAnswerId([DRAFTED[1], CHART], 1)).toBeNull();
		expect(tileAnswerId([ANSWERED, CHART], 1)).toBe(ANSWER);
		expect(tileAnswerId([ANSWERED, CHART], 0)).toBeNull();
	});

	it('is offered for an answer that redrew an earlier one', () => {
		const redrawn = stored('a4', {
			content: 'From the result shown: the same orders as a line chart.',
			semantic_query: {
				...ORDERS_BY_STATUS.result!.semantic_query,
				kind: 'redraw',
				refers_to: { turn: 1, message_id: ANSWER, question: ORDERS_BY_STATUS.title },
			},
		});

		expect(tileAnswerId([redrawn, CHART], 1)).toBe('a4');
	});

	it('is not offered for an answer the server does not keep', () => {
		const unkept = { ...ANSWERED, persistedId: undefined };
		renderWithMe(<Chat messages={[QUESTION, unkept, CHART]} />, EDITOR);

		expect(screen.queryByRole('button', { name: 'Add to dashboard' })).toBeNull();
	});

	it('says why an answer could not be added and leaves the offer', async () => {
		vi.spyOn(dashboardApi, 'addTile').mockResolvedValue({
			error: true,
			message: 'The dashboard holds 24 tiles, the most it can: remove one first',
		} as never);
		renderWithMe(<Chat messages={[QUESTION, ANSWERED, CHART]} />, EDITOR);

		fireEvent.click(screen.getByRole('button', { name: 'Add to dashboard' }));

		expect(await screen.findByText('Could not add to the dashboard')).toBeTruthy();
		expect(screen.getByText(/holds 24 tiles/)).toBeTruthy();
		expect(screen.getByRole('button', { name: 'Add to dashboard' })).toBeTruthy();
	});

	it('marks the answer a dashboard tile links to', () => {
		renderWithMe(
			<MessageList
				messages={[QUESTION, ANSWERED, CHART]}
				isLoading={false}
				steps={[]}
				focusMessageId={ANSWER}
			/>,
			EDITOR,
		);

		const answer = document.getElementById(`message-${ANSWER}`)!;
		expect(within(answer).getByText(/31 orders were delivered/)).toBeTruthy();
		expect(answer.className).toContain('outline-primary');
		expect(document.getElementById('message-q1')!.className).not.toContain('outline');
		expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'center' });
	});
});
