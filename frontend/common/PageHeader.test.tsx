// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { IconName } from '@/common/icons';
import { PageHeader } from './PageHeader';

afterEach(cleanup);

describe('PageHeader', () => {
	it('heads the page with its title, what it is for, its actions and tabs', () => {
		render(
			<PageHeader
				title="Analytics"
				icon={IconName.ChartLine}
				description="Every question asked in the chat."
				actions={<button type="button">Download CSV</button>}
				tabs={<div role="tablist" aria-label="Views" />}
			/>,
		);
		expect(screen.getByRole('heading', { level: 1, name: 'Analytics' })).toBeTruthy();
		expect(screen.getByText('Every question asked in the chat.')).toBeTruthy();
		expect(screen.getByRole('button', { name: 'Download CSV' })).toBeTruthy();
		expect(screen.getByRole('tablist', { name: 'Views' })).toBeTruthy();
	});
});
