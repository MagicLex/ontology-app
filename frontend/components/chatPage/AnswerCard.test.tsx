// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { IconName } from '@/common/icons';
import { AnswerCard } from './AnswerCard';

afterEach(cleanup);

describe('AnswerCard', () => {
	it('shows its body under its title', () => {
		render(
			<AnswerCard label="Query results" icon={IconName.Table} meta={<span>3 rows</span>}>
				<p>rows</p>
			</AnswerCard>,
		);
		const card = screen.getByRole('region', { name: 'Query results' });
		expect(card.textContent).toContain('3 rows');
		expect(screen.getByText('rows')).toBeTruthy();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it('starts closed when collapsible, and opens from its title', () => {
		render(
			<AnswerCard label="Sources" icon={IconName.Database} collapsible>
				<p>the question</p>
			</AnswerCard>,
		);
		const toggle = screen.getByRole('button', { name: 'Sources' });
		expect(toggle.getAttribute('aria-expanded')).toBe('false');
		expect(screen.queryByText('the question')).toBeNull();
		fireEvent.click(toggle);
		expect(toggle.getAttribute('aria-expanded')).toBe('true');
		expect(screen.getByText('the question')).toBeTruthy();
	});
});
