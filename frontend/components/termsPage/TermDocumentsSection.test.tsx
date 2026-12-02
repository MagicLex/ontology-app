// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { documentsApi } from '@/api/documents';
import { item } from '@/test/documents';
import { TermDocumentsSection } from './TermDocumentsSection';

const ORDER_LINE = { kind: 'Term', id: 'term-order-line', name: 'Order line' };

const STATED = [
	item({
		id: ORDER_LINE.id,
		name: 'Order line',
		text: 'One product on a sales order, with its quantity and unit price.',
		synonyms: ['line item', 'orderrad'],
		languages: { orderrad: 'sv' },
		codes: ['OL'],
	}),
	item({
		kind: 'IS_A',
		id: 'isa-backorder',
		name: 'Backorder IS_A Order line',
		text: null,
		synonyms: [],
		source: { kind: 'Term', id: 'term-backorder', name: 'Backorder' },
		target: ORDER_LINE,
	}),
	item({
		kind: 'PART_OF',
		id: 'partof-order',
		name: 'Order line PART_OF Sales order',
		text: null,
		synonyms: [],
		source: ORDER_LINE,
		target: { kind: 'Term', id: 'term-sales-order', name: 'Sales order' },
	}),
	item({
		kind: 'RELATED_TO',
		id: 'rel-product',
		name: 'appears on',
		text: 'one to many',
		synonyms: [],
		source: { kind: 'Term', id: 'term-product', name: 'Product' },
		target: ORDER_LINE,
	}),
];

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
});

describe("a Term's documents section", () => {
	it('shows the definition with its translations and the broader, narrower and related Terms', async () => {
		const items = vi.spyOn(documentsApi, 'items').mockResolvedValue({ data: STATED, count: 4 });
		const onOpenTerm = vi.fn();
		render(
			<TermDocumentsSection
				termId={ORDER_LINE.id}
				canDecide={false}
				onOpenTerm={onOpenTerm}
			/>,
		);

		const definition = await screen.findByRole('list', { name: 'Definition' });
		expect(items).toHaveBeenCalledWith({ node_id: ORDER_LINE.id });
		expect(definition.textContent).toContain('One product on a sales order');
		expect(definition.textContent).toContain('Synonyms: line item, orderrad (sv)');
		expect(definition.textContent).toContain('Codes: OL');
		expect(definition.textContent).toContain('wwi_handbook.md');
		expect(screen.getByRole('list', { name: 'Broader Terms' }).textContent).toContain(
			'Order line is part of Sales order',
		);
		const narrower = screen.getByRole('list', { name: 'Narrower Terms' });
		expect(narrower.textContent).toContain('Backorder is a kind of Order line');
		const related = screen.getByRole('list', { name: 'Related Terms' });
		expect(related.textContent).toContain('Product appears on Order line');
		expect(related.textContent).toContain('Cardinality: one to many');
		fireEvent.click(within(related).getByRole('button', { name: 'Open Product' }));
		expect(onOpenTerm).toHaveBeenCalledWith('term-product');
		expect(screen.queryByRole('button', { name: /^Certify/ })).toBeNull();
	});

	it('gives an owner certify and reject on each statement', async () => {
		vi.spyOn(documentsApi, 'items').mockResolvedValue({ data: STATED, count: 4 });
		render(<TermDocumentsSection termId={ORDER_LINE.id} canDecide onOpenTerm={vi.fn()} />);

		expect(await screen.findByRole('button', { name: 'Certify Order line' })).toBeTruthy();
		expect(
			screen.getByRole('button', { name: 'Reject Backorder is a kind of Order line' }),
		).toBeTruthy();
	});

	it('is not shown for a Term no document mentions', async () => {
		const items = vi.spyOn(documentsApi, 'items').mockResolvedValue({ data: [], count: 0 });
		const { container } = render(
			<TermDocumentsSection termId="term-x" canDecide onOpenTerm={vi.fn()} />,
		);
		await vi.waitFor(() => expect(items).toHaveBeenCalled());
		expect(container.innerHTML).toBe('');
	});
});
