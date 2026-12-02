// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { MODE_KEY, SYSTEM_KEY } from '@/lib/theme';
import { EDITOR, renderWithMe } from '@/test/renderWithMe';
import { UserMenu } from './UserMenu';

afterEach(() => {
	cleanup();
	localStorage.clear();
	document.documentElement.classList.remove('dark');
});

describe('UserMenu', () => {
	it('names the member and their role, and sets the theme Hopsworks shows', () => {
		renderWithMe(<UserMenu />, EDITOR);
		fireEvent.click(screen.getByRole('button', { name: 'Signed-in user' }));
		expect(screen.getByText('Data scientist')).toBeTruthy();
		expect(screen.getByRole('radio', { name: 'Light' }).getAttribute('aria-checked')).toBe(
			'true',
		);

		fireEvent.click(screen.getByRole('radio', { name: 'Dark' }));
		expect(localStorage.getItem(MODE_KEY)).toBe('"dark"');
		expect(localStorage.getItem(SYSTEM_KEY)).toBe('false');
		expect(document.documentElement.classList.contains('dark')).toBe(true);

		fireEvent.click(screen.getByRole('button', { name: 'Signed-in user' }));
		expect(screen.getByRole('radio', { name: 'Dark' }).getAttribute('aria-checked')).toBe(
			'true',
		);
	});
});
