// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { TabsVariant } from '@/enums/tabs';
import { Tab, TabList } from './Tabs';

afterEach(cleanup);

describe('Tabs', () => {
	it('marks the selected tab for assistive technology and underlines it', () => {
		const onClick = vi.fn();
		render(
			<TabList label="Views">
				<Tab selected onClick={onClick}>
					Documents
				</Tab>
				<Tab selected={false}>Extracted items</Tab>
			</TabList>,
		);
		expect(screen.getByRole('tablist', { name: 'Views' })).toBeTruthy();
		const [current, other] = screen.getAllByRole('tab');
		expect(current.getAttribute('aria-selected')).toBe('true');
		expect(other.getAttribute('aria-selected')).toBe('false');
		expect(current.className).toContain('after:opacity-100');
		expect(other.className).not.toContain('after:opacity-100');
		fireEvent.click(current);
		expect(onClick).toHaveBeenCalled();
	});

	it('raises the selected segment', () => {
		render(
			<TabList label="Layers" variant={TabsVariant.Segmented}>
				<Tab selected variant={TabsVariant.Segmented}>
					Semantic
				</Tab>
				<Tab selected={false} variant={TabsVariant.Segmented} disabled>
					Data
				</Tab>
			</TabList>,
		);
		const [current, other] = screen.getAllByRole('tab');
		expect(current.className).toContain('bg-background');
		expect(other.className).not.toContain(' bg-background');
		expect((other as HTMLButtonElement).disabled).toBe(true);
	});
});
