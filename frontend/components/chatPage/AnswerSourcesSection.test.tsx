// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { toMessage } from '@/api/conversations';
import type { AnswerSources } from '@/types/answerSources';
import { AnswerSourcesSection } from './AnswerSourcesSection';
import { MessageBubble } from './MessageBubble';

const answered: AnswerSources = {
	question: 'Who rented most?',
	ontology_generation: 'checkpoint-20261129T094500Z-ab12',
	semantic_query: { project: 'pagila', saved_query: 'rentals_by_customer', build: 3 },
	models: { reasoning_llm: 'r-model', non_reasoning_llm: 'n-model', embedding: 'e-model' },
	entity_resolutions: [],
	started_at: '2026-11-29T10:00:00Z',
	finished_at: '2026-11-29T10:00:14Z',
};

afterEach(() => {
	cleanup();
});

describe('AnswerSourcesSection', () => {
	it('is collapsed until opened', () => {
		render(<AnswerSourcesSection sources={answered} />);

		const toggle = screen.getByRole('button', { name: 'Sources' });
		expect(toggle.getAttribute('aria-expanded')).toBe('false');
		expect(screen.queryByText(/Who rented most/)).toBeNull();

		fireEvent.click(toggle);
		expect(toggle.getAttribute('aria-expanded')).toBe('true');
		fireEvent.click(toggle);
		expect(screen.queryByText(/Who rented most/)).toBeNull();
	});

	it('says in plain words what the answer read, where and when', () => {
		const { container } = render(<AnswerSourcesSection sources={answered} />);
		fireEvent.click(screen.getByRole('button', { name: 'Sources' }));
		const text = container.textContent ?? '';

		expect(text).toContain('Question: Who rented most?');
		expect(text).toContain('answered in 14.0 s');
		expect(text).toContain('Ontology generation: checkpoint-20261129T094500Z-ab12');
		expect(text).toContain(
			'Semantic layer: saved query rentals_by_customer of project pagila, build 3',
		);
		expect(text).toContain(
			'r-model (reasoning), n-model (non-reasoning), e-model (embeddings)',
		);
		expect(text).toContain('Entity resolutions: none');
	});

	it('says when no semantic layer query ran, and when its build is not known', () => {
		const { container, rerender } = render(
			<AnswerSourcesSection
				sources={{
					...answered,
					semantic_query: null,
					ontology_generation: null,
					models: { reasoning_llm: null, non_reasoning_llm: null, embedding: null },
				}}
			/>,
		);
		fireEvent.click(screen.getByRole('button', { name: 'Sources' }));
		expect(container.textContent).toContain('Semantic layer: no query ran for this answer');
		expect(container.textContent).toContain('Ontology generation: none published');
		expect(container.textContent).toContain('Models: none');

		rerender(
			<AnswerSourcesSection
				sources={{
					...answered,
					semantic_query: {
						project: 'sales_retail',
						saved_query: 'by_country',
						build: null,
					},
				}}
			/>,
		);
		expect(container.textContent).toContain(
			'saved query by_country of project sales_retail, build not known',
		);
	});

	it('names each entity a name in the question was resolved to, with its spellings', () => {
		const { container } = render(
			<AnswerSourcesSection
				sources={{
					...answered,
					entity_resolutions: [
						{
							mention: 'I.B.M.',
							term_id: 't-1',
							term: 'Customer',
							entity_id: 'e-1',
							canonical_name: 'IBM',
							method: 'normalised',
							score: 1,
							spellings: [
								{
									database: 'crm',
									schema_name: 'public',
									table: 'accounts',
									column: 'name',
									values: ['IBM', 'I.B.M.'],
								},
							],
							omitted: 0,
						},
						{
							mention: 'Jo Smyth',
							term_id: 't-2',
							term: 'Contact',
							entity_id: 'e-2',
							canonical_name: null,
							method: 'embedding',
							score: 0.91,
							spellings: [],
							omitted: 3,
						},
					],
					entity_resolution_skipped: 'names were not looked up by embedding: timeout',
				}}
			/>,
		);
		fireEvent.click(screen.getByRole('button', { name: 'Sources' }));
		const text = container.textContent ?? '';

		expect(text).toContain(
			'Entity resolutions: 2 applied; skipped: names were not looked up by embedding: timeout',
		);
		expect(text).toContain('"I.B.M." is Customer "IBM", matched a stored spelling.');
		expect(text).toContain("crm.public.accounts.name: 'IBM', 'I.B.M.'");
		expect(text).toContain(
			'"Jo Smyth" is a Contact (name withheld: personal data), nearest stored name, similarity 0.91.',
		);
		expect(screen.getByRole('list', { name: 'Entity resolutions' }).children).toHaveLength(2);
	});
});

describe('an answer bubble', () => {
	it('carries the sources of an answer reloaded from history, and a question none', () => {
		const stored = {
			id: 'm-2',
			conversation_id: 'c-1',
			role: 'assistant' as const,
			content: 'Mary rented most.',
			sql_code: null,
			sql_response: null,
			created_at: '2026-11-29T10:00:14Z',
			sources: answered,
		};
		expect(toMessage(stored).sources).toEqual(answered);
		expect(toMessage({ ...stored, sources: null }).sources).toBeUndefined();

		render(<MessageBubble message={toMessage(stored)} />);
		expect(screen.getByRole('button', { name: 'Sources' })).toBeTruthy();

		cleanup();
		render(
			<MessageBubble
				message={{ ...toMessage(stored), role: 'user', content: 'Who rented most?' }}
			/>,
		);
		expect(screen.queryByRole('button', { name: 'Sources' })).toBeNull();
	});
});
