// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ownersApi } from '@/api/owners';
import { termsApi } from '@/api/terms';
import { CertificationStatus } from '@/enums/certification';
import { TermsView as View } from '@/enums/terms';
import { ADMIN, renderWithMe } from '@/test/renderWithMe';
import type { Term } from '@/types/terms';
import { TermsView } from './TermsView';

const term = (id: string, name: string, glossary: boolean): Term => ({
	id,
	name,
	description: null,
	synonyms: [],
	name_certified: false,
	description_certified: false,
	certification: CertificationStatus.Pending,
	glossary,
});

const page = (terms: Term[], glossary: number, data: number) => ({
	terms,
	total: terms.length,
	column_attribute_counts: [],
	metric_counts: [],
	related_counts: [],
	view_totals: { [View.Glossary]: glossary, [View.Data]: data },
});

beforeEach(() => {
	vi.spyOn(ownersApi, 'list').mockResolvedValue({ data: [], count: 0 });
	vi.stubGlobal(
		'IntersectionObserver',
		class {
			observe() {}
			unobserve() {}
			disconnect() {}
		},
	);
});

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

const renderTerms = (path = '/terms') =>
	renderWithMe(
		<Routes>
			<Route path="/terms" element={<TermsView />} />
		</Routes>,
		ADMIN,
		path,
	);

describe('the Terms page', () => {
	it('shows the glossary by default and the Terms from data on their tab', async () => {
		const list = vi
			.spyOn(termsApi, 'list')
			.mockImplementation(async (params) =>
				params?.view === View.Data
					? page([term('t-order', 'Sales Order', false)], 1, 1)
					: page([term('t-wave', 'Pick wave', true)], 1, 1),
			);
		renderTerms();

		expect(await screen.findByText('Pick wave')).toBeTruthy();
		expect(list.mock.calls[0][0]?.view).toBe(View.Glossary);
		const glossaryTab = screen.getByRole('tab', { name: /Glossary/ });
		expect(glossaryTab.getAttribute('aria-selected')).toBe('true');
		expect(glossaryTab.textContent).toContain('1');
		expect(screen.queryByText('Sales Order')).toBeNull();

		fireEvent.click(screen.getByRole('tab', { name: /Terms from data/ }));

		expect(await screen.findByText('Sales Order')).toBeTruthy();
		expect(list.mock.calls.at(-1)?.[0]?.view).toBe(View.Data);
		expect(
			screen.getByRole('tab', { name: /Terms from data/ }).getAttribute('aria-selected'),
		).toBe('true');
	});

	it('says when there is no glossary yet and points to the Terms from data', async () => {
		vi.spyOn(termsApi, 'list').mockImplementation(async (params) =>
			params?.view === View.Data
				? page([term('t-order', 'Sales Order', false)], 0, 1)
				: page([], 0, 1),
		);
		renderTerms();

		expect(await screen.findByText('No Glossary Yet')).toBeTruthy();
		fireEvent.click(screen.getByRole('button', { name: /Terms from data/ }));

		await waitFor(() => expect(screen.getByText('Sales Order')).toBeTruthy());
	});

	it('opens on the Terms from data when the address asks for them', async () => {
		const list = vi.spyOn(termsApi, 'list').mockResolvedValue(page([], 0, 0));
		renderTerms('/terms?view=data');

		await waitFor(() => expect(list).toHaveBeenCalled());
		expect(list.mock.calls[0][0]?.view).toBe(View.Data);
	});
});
