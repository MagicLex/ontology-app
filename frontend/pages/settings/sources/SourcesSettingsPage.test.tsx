// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { cleanup, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { sourcesApi } from '@/api/sources';
import { ADMIN, renderWithMe } from '@/test/renderWithMe';
import type { Source } from '@/types/sources';
import { SourcesSettingsPage } from './SourcesSettingsPage';

const SOURCES: Source[] = [
	{
		schema: 'sales_mysql',
		database_name: 'sales',
		tables: 12,
		source: {
			data_source: 'sales_mysql',
			tables: 'all',
			database: 'sales',
			exclude: ['tmp_*'],
		},
	},
	{
		schema: 'crm_pg',
		database_name: 'crm',
		tables: 2,
		source: { data_source: 'crm_pg', tables: ['accounts', 'contacts'], database: null },
	},
	{
		schema: 'feature_groups',
		database_name: 'shop_featurestore',
		tables: 3,
		source: { feature_groups: 'all', exclude: ['scratch'], implied_by: 'shop_online' },
	},
	{
		schema: 'feature_groups',
		database_name: 'bank_featurestore',
		tables: 1,
		source: { feature_groups: [{ name: 'transactions', version: 2 }] },
	},
];

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
});

describe('SourcesSettingsPage', () => {
	it('lists each schema ingested and the ontology.yaml entry that selected it', async () => {
		vi.spyOn(sourcesApi, 'list').mockResolvedValue(SOURCES);
		renderWithMe(<SourcesSettingsPage />, ADMIN);

		expect(
			await screen.findByText(
				'Data source sales_mysql, database sales: all tables, except tmp_*',
			),
		).toBeTruthy();
		expect(screen.getByText('12')).toBeTruthy();
		expect(screen.getByText('Data source crm_pg: tables accounts, contacts')).toBeTruthy();
		expect(
			screen.getByText('All feature groups, except scratch (implied by shop_online)'),
		).toBeTruthy();
		expect(screen.getByText('Feature groups transactions v2')).toBeTruthy();
		expect(screen.getByText('shop_featurestore')).toBeTruthy();
	});

	it('offers no way to add or remove a source', async () => {
		vi.spyOn(sourcesApi, 'list').mockResolvedValue(SOURCES);
		renderWithMe(<SourcesSettingsPage />, ADMIN);

		await screen.findByText('shop_featurestore');
		expect(screen.queryByRole('button')).toBeNull();
		expect(screen.getByText('ontology.yaml')).toBeTruthy();
	});

	it('shows why the list could not be read', async () => {
		vi.spyOn(sourcesApi, 'list').mockResolvedValue(
			Object.assign([], { error: true, message: 'Request failed with status code 500' }),
		);
		renderWithMe(<SourcesSettingsPage />, ADMIN);

		expect(await screen.findByText('Could not load sources')).toBeTruthy();
		expect(screen.getByText('Request failed with status code 500')).toBeTruthy();
	});
});
