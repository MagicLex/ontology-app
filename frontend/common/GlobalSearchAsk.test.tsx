// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, screen } from '@testing-library/react';
import { Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { searchApi } from '@/api/search';
import { EDITOR, READER, renderWithMe } from '@/test/renderWithMe';
import { GlobalSearchModal } from './GlobalSearch';

const Where = () => {
	const { pathname, search } = useLocation();
	return <output data-testid="where">{`${pathname}${search}`}</output>;
};

const panel = () => (
	<Routes>
		<Route
			path="*"
			element={
				<>
					<GlobalSearchModal open onClose={() => {}} />
					<Where />
				</>
			}
		/>
	</Routes>
);

const typeInto = (text: string) =>
	fireEvent.change(screen.getByRole('textbox', { name: 'Search Ontology' }), {
		target: { value: text },
	});

const askedAt = () => new URLSearchParams(screen.getByTestId('where').textContent!.split('?')[1]);

beforeEach(() => {
	vi.spyOn(searchApi, 'globalSearch').mockResolvedValue({ error: false, data: [] } as never);
	vi.spyOn(searchApi, 'globalSearchCount').mockResolvedValue({ error: false, data: {} } as never);
});

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
});

describe('Ask the chat in the search panel', () => {
	it('hands what was typed to the chat as a question', () => {
		renderWithMe(panel(), EDITOR, '/discovery');
		typeInto('How many orders were placed in March 2025?');

		fireEvent.click(screen.getByRole('button', { name: /Ask the chat/ }));

		expect(screen.getByTestId('where').textContent).toMatch(/^\/chat\?/);
		expect(askedAt().get('ask')).toBe('How many orders were placed in March 2025?');
		expect(askedAt().get('focus')).toBeNull();
	});

	it('keeps the open conversation when asked from the Chat page', () => {
		renderWithMe(panel(), EDITOR, '/chat?focus=conv-7');
		typeInto('graph this');

		fireEvent.click(screen.getByRole('button', { name: /Ask the chat/ }));

		expect(askedAt().get('focus')).toBe('conv-7');
		expect(askedAt().get('ask')).toBe('graph this');
	});

	it('is not offered to a member without the chat, nor before anything is typed', () => {
		renderWithMe(panel(), EDITOR, '/discovery');
		expect(screen.queryByRole('button', { name: /Ask the chat/ })).toBeNull();
		cleanup();

		renderWithMe(panel(), READER, '/discovery');
		typeInto('orders');
		expect(screen.queryByRole('button', { name: /Ask the chat/ })).toBeNull();
	});
});
