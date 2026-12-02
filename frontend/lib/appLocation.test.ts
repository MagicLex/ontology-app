// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from 'vitest';

import { appLocation } from './appLocation';

describe('appLocation', () => {
	it('reads the project and app from the app proxy path', () => {
		expect(appLocation('/hopsworks-api/pythonapp/ontology%20demo/sales-ontology/')).toEqual({
			project: 'ontology demo',
			app: 'sales-ontology',
		});
	});

	it('is null when the page is not served through the proxy', () => {
		expect(appLocation('/')).toBeNull();
	});
});
