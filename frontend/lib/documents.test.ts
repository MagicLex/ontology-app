// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from 'vitest';

import { item } from '@/test/documents';
import { itemTitle, passagePlace, statementText, synonymsText } from './documents';

const rule = { kind: 'BusinessRule', id: 'b1', name: 'Unit prices are stored in US cents.' };
const column = { kind: 'Column', id: 'c1', name: 'unit_price' };

describe('how statements of documents read', () => {
	it('says where in its file a passage is', () => {
		expect(passagePlace({ page: 2 })).toBe('page 2');
		expect(passagePlace({ heading: 'Handbook > 1. Glossary' })).toBe('Handbook > 1. Glossary');
		expect(passagePlace({ sheet: 'Order status', cell_range: 'A2:D4' })).toBe(
			'sheet Order status, cells A2:D4',
		);
		expect(passagePlace({})).toBe('');
	});

	it('reads a relationship as a sentence', () => {
		expect(itemTitle(item({ kind: 'ABOUT', source: rule, target: column }))).toBe(
			'Unit prices are stored in US cents, about unit_price',
		);
		expect(
			itemTitle(
				item({
					kind: 'RELATED_TO',
					name: 'places',
					source: { kind: 'Term', id: 't1', name: 'Customer' },
					target: { kind: 'Term', id: 't2', name: 'Sales order' },
				}),
			),
		).toBe('Customer places Sales order');
		expect(statementText('IS_A', 'Backorder IS_A Order line')).toBe(
			'Backorder is a kind of Order line',
		);
		expect(statementText('Term', 'Backorder')).toBe('Term Backorder');
	});

	it('marks the synonyms that are translations with their language', () => {
		expect(synonymsText({ synonyms: ['client', 'kund'], languages: { kund: 'sv' } })).toBe(
			'client, kund (sv)',
		);
	});
});
