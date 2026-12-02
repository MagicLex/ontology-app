// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it } from 'vitest';

import { SearchObjectType } from '@/enums/search';
import type { GlobalSearchItem } from '@/types/search';
import { GlobalSearchResults } from './GlobalSearchResults';

const hit = (id: string, name: string, glossary: boolean | null): GlobalSearchItem => ({
	id,
	name,
	type: SearchObjectType.Term,
	description: null,
	certified: null,
	parent_id: null,
	breadcrumbs: [],
	glossary,
});

afterEach(cleanup);

describe('a Term among the search results', () => {
	it('says whether it is in the glossary or only stands for a table', () => {
		render(
			<MemoryRouter>
				<GlobalSearchResults
					items={[
						hit('t-wave', 'Pick wave', true),
						hit('t-order', 'Sales Order', false),
						hit('t-old', 'Older', null),
					]}
					query="e"
					descriptionSearched={false}
					onNavigate={() => {}}
				/>
			</MemoryRouter>,
		);

		const [wave, order, older] = screen.getAllByRole('link');
		expect(wave.textContent).toContain('Glossary term');
		expect(order.textContent).toContain('Term from data');
		expect(older.textContent).not.toContain('Glossary');
		expect(older.textContent).not.toContain('from data');
	});
});
