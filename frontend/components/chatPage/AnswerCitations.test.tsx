// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { toMessage } from '@/api/conversations';
import { ReviewState } from '@/enums/documents';
import type { AnswerSources, SourcePassage } from '@/types/answerSources';
import { MessageBubble } from './MessageBubble';

const passage = (overrides: Partial<SourcePassage>): SourcePassage => ({
	number: 1,
	passage_id: 'p1',
	document_id: 'd1',
	name: 'wwi_handbook.md',
	path: 'Resources/wwi/wwi_handbook.md',
	folder: 'Resources/wwi',
	page: null,
	heading: 'Wide World Importers sales handbook > 1. Glossary',
	sheet: null,
	cell_range: null,
	quote: 'Backorder: An order line that waits for stock.',
	distance: 0.12,
	origin: 'text',
	found_by: 'meaning',
	items: [],
	project_id: 119,
	link: '/p/119/settings/fb/path/Resources/wwi?file=wwi_handbook.md',
	...overrides,
});

const answered = (passages?: SourcePassage[]): AnswerSources => ({
	question: 'What is a backorder?',
	ontology_generation: null,
	semantic_query: { project: 'sales_ontology', build: 4, kind: 'document' },
	models: { reasoning_llm: 'gpt-5.4', non_reasoning_llm: null, embedding: null },
	entity_resolutions: [],
	...(passages ? { passages } : {}),
	started_at: '2026-12-01T10:00:00Z',
	finished_at: '2026-12-01T10:00:04Z',
});

const bubble = (sources: AnswerSources) =>
	render(
		<MessageBubble
			message={toMessage({
				id: 'm-2',
				conversation_id: 'c-1',
				role: 'assistant',
				content: 'A backorder is an order line that waits for stock [1].',
				sql_code: null,
				sql_response: null,
				created_at: '2026-12-01T10:00:04Z',
				sources,
			})}
		/>,
	);

afterEach(() => {
	cleanup();
});

describe('citations under an answer', () => {
	it('lists each cited passage by number with its document, place, quote, state and file link', () => {
		bubble(
			answered([
				passage({
					number: 2,
					passage_id: 'p2',
					name: 'Kund #1 + åäö.pdf',
					path: 'Resources/a b+c/Kund #1 + åäö.pdf',
					page: 2,
					heading: null,
					origin: 'scan',
					quote: 'Goods may be returned within 30 days of delivery.',
					link: '/p/119/settings/fb/path/Resources/a%20b%2Bc?file=Kund%20%231%20%2B%20%C3%A5%C3%A4%C3%B6.pdf&page=2',
				}),
				passage({
					items: [
						{
							kind: 'Term',
							id: 't1',
							name: 'Backorder',
							state: ReviewState.Extracted,
							used_for: 'answer',
						},
						{
							kind: 'IS_A',
							id: 'r1',
							name: 'Backorder IS_A Order line',
							state: ReviewState.Certified,
							used_for: 'answer',
						},
					],
				}),
			]),
		);

		const citations = screen.getByRole('region', { name: 'Citations' });
		const [first, second] = Array.from(
			citations.querySelector('ol')?.children ?? [],
		) as HTMLElement[];
		expect(first.textContent).toContain('[1]');
		expect(first.textContent).toContain('wwi_handbook.md');
		expect(first.textContent).toContain('Wide World Importers sales handbook > 1. Glossary');
		expect(first.textContent).toContain('Backorder: An order line that waits for stock.');
		expect(first.textContent).toContain('Term BackorderExtracted');
		expect(first.textContent).toContain('Backorder is a kind of Order lineCertified');
		expect(first.textContent).not.toContain('Read from a scan');

		expect(second.textContent).toContain('[2]');
		expect(second.textContent).toContain('page 2');
		expect(second.textContent).toContain('Read from a scan');
		const link = within(second).getByRole('link', { name: 'Open file' });
		// Passed through as the backend encoded it: a raw `+` would read as a space.
		expect(link.getAttribute('href')).toBe(
			'/p/119/settings/fb/path/Resources/a%20b%2Bc?file=Kund%20%231%20%2B%20%C3%A5%C3%A4%C3%B6.pdf&page=2',
		);
		expect(link.getAttribute('target')).toBe('_blank');
		expect(link.getAttribute('rel')).toBe('noopener noreferrer');
	});

	it('lists a passage only the query used apart, without a number', () => {
		bubble(
			answered([
				passage({}),
				passage({
					number: null,
					passage_id: 'p9',
					name: 'wwi_codes.xlsx',
					sheet: 'Order status',
					cell_range: 'A1:D4',
					heading: null,
				}),
			]),
		);

		const planned = screen.getByText('Documents the query was planned with').parentElement!;
		expect(planned.textContent).toContain('wwi_codes.xlsx');
		expect(planned.textContent).toContain('sheet Order status, cells A1:D4');
		expect(planned.textContent).not.toContain('[');
	});

	it('leaves a passage without a known project unlinked', () => {
		bubble(answered([passage({ link: null, project_id: null })]));
		expect(screen.queryByRole('link', { name: 'Open file' })).toBeNull();
	});

	it('shows nothing new for a turn without passages, stored before or after documents', () => {
		for (const sources of [answered(), answered([])]) {
			bubble(sources);
			expect(screen.queryByRole('region', { name: 'Citations' })).toBeNull();
			fireEvent.click(screen.getByRole('button', { name: 'Sources' }));
			expect(screen.queryByText(/Documents:/)).toBeNull();
			cleanup();
		}
	});

	it('counts the cited and the planning passages in the sources', () => {
		const { container } = bubble(
			answered([passage({}), passage({ number: null, passage_id: 'p9' })]),
		);
		fireEvent.click(screen.getByRole('button', { name: 'Sources' }));
		expect(container.textContent).toContain(
			'Documents: 1 passage cited, 1 used to plan the query',
		);
	});
});
