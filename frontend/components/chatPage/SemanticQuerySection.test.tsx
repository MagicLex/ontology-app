// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { toMessage } from '@/api/conversations';
import type { SemanticQuery } from '@/types/semanticQuery';
import { MessageBubble } from './MessageBubble';
import { SemanticQuerySection } from './SemanticQuerySection';

const PLANNED =
	'SELECT "t2"."city__state_province__state_province_name", COUNT(DISTINCT "t"."__m0") ' +
	'AS "customer_count" FROM "ontmount__sales_mysql"."ontmount"."sales_customers"';

const answered: SemanticQuery = {
	kind: 'metric_query',
	project: 'sales_ontology_p3',
	build: 5140,
	saved_query: null,
	request: {
		metrics: ['customer_count'],
		group_by: ['city__state_province__state_province_name'],
		where: ["{{ Dimension('customer__customer_category') }} = 'Corporate'"],
		filters: [{ group_by: 'customer__account_opened__year', op: '>=', value: 2024 }],
		having: [],
		order_by: ['-customer_count'],
		limit: 1,
		time_range: { start: '2025-03-01', end: '2025-03-31' },
		apply_group_by: true,
	},
	sql: PLANNED,
	rows: 1,
	cut: false,
	truncated: false,
	cache: 'bypass',
	served_from: null,
	stale: false,
	missing: null,
	explanation: 'Customers per state, the most first.',
	draft: null,
};

afterEach(cleanup);

const row = (section: HTMLElement, term: string): string | null =>
	within(section).getByText(term).nextElementSibling?.textContent ?? null;

describe('SemanticQuerySection', () => {
	it('shows the metrics, group-bys, filters, time range and the planned SQL', () => {
		render(<SemanticQuerySection query={answered} />);

		const section = screen.getByRole('region', { name: 'Semantic query' });
		expect(within(section).getByText(/Semantic query · Metric query/)).toBeTruthy();
		expect(row(section, 'Metrics')).toBe('customer_count');
		expect(row(section, 'Grouped by')).toBe('city__state_province__state_province_name');
		expect(row(section, 'Filters')).toBe(
			"customer__account_opened__year >= 2024; {{ Dimension('customer__customer_category') }} = 'Corporate'",
		);
		expect(row(section, 'Time range')).toBe('2025-03-01 to 2025-03-31');
		expect(row(section, 'Order')).toBe('customer_count descending');
		expect(row(section, 'Limit')).toBe('1');
		expect(row(section, 'Semantic project')).toBe('sales_ontology_p3, build 5140');
		expect(row(section, 'Run')).toBe('cache bypass');
		expect(within(section).getByText('Planned SQL')).toBeTruthy();
		expect(within(section).getByText(PLANNED)).toBeTruthy();
	});

	it('says a listing of every row, and a cut or exported result', () => {
		render(
			<SemanticQuerySection
				query={{
					...answered,
					kind: 'listing',
					request: {
						...answered.request!,
						metrics: [],
						group_by: ['product__product_name'],
						apply_group_by: false,
						time_range: null,
					},
					rows: 1500,
					cut: true,
					truncated: true,
					served_from: 'export:products',
					cache: null,
				}}
			/>,
		);

		const section = screen.getByRole('region', { name: 'Semantic query' });
		expect(row(section, 'Listing')).toBe('product__product_name (every row)');
		expect(within(section).queryByText('Metrics')).toBeNull();
		expect(row(section, 'Rows')).toBe('1500, the first 1000 kept');
		expect(row(section, 'Run')).toBe('cut at the gateway’s row cap, read from export:products');
	});

	it('says what a question with no dimension or join needs, with no SQL', () => {
		render(
			<SemanticQuerySection
				query={{
					project: 'sales_ontology_p3',
					build: 5140,
					kind: 'no_dimension',
					request: null,
					sql: null,
					missing: "a dimension for the customer's name",
				}}
			/>,
		);

		const section = screen.getByRole('region', { name: 'Semantic query' });
		expect(within(section).getByText(/No dimension or join for this/)).toBeTruthy();
		expect(row(section, 'To be added')).toBe("a dimension for the customer's name");
		expect(within(section).queryByText('Planned SQL')).toBeNull();
	});

	it('says an earlier result was shown again, from which question, with no SQL', () => {
		render(
			<SemanticQuerySection
				query={{
					...answered,
					kind: 'redraw',
					sql: null,
					rows: 8,
					explanation: null,
					refers_to: {
						turn: 1,
						message_id: 'm1',
						question: 'Which states have the most customers?',
					},
				}}
			/>,
		);

		const section = screen.getByRole('region', { name: 'Semantic query' });
		expect(
			within(section).getByText(/Shown again from an earlier result, no query run/),
		).toBeTruthy();
		expect(row(section, 'From')).toBe('“Which states have the most customers?”');
		expect(row(section, 'Metrics')).toBe('customer_count');
		expect(within(section).queryByText('Planned SQL')).toBeNull();
	});

	it('marks a question that refers to nothing earlier as a notice', () => {
		render(
			<SemanticQuerySection
				query={{ ...answered, kind: 'no_earlier_turn', request: null, sql: null }}
			/>,
		);

		const section = screen.getByRole('region', { name: 'Semantic query' });
		expect(
			within(section).getByText(/Nothing earlier in the conversation to refer to/),
		).toBeTruthy();
		expect(section.className).toContain('border-warning');
	});

	it('replaces the bare SQL block of an answer read back from history', () => {
		const message = toMessage({
			id: 'm1',
			conversation_id: 'c1',
			role: 'assistant',
			content: 'Georgia has the most customers, 7.',
			sql_code: PLANNED,
			sql_response: null,
			created_at: '2026-12-01T10:00:00Z',
			semantic_query: answered,
		});
		render(<MessageBubble message={message} />);

		expect(screen.getByRole('region', { name: 'Semantic query' })).toBeTruthy();
		expect(screen.getAllByText(PLANNED)).toHaveLength(1);
		expect(screen.queryByText('SQL')).toBeNull();
	});
});
