// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ExplorationLayer } from '@/enums/exploration';
import { link, node } from '@/test/documents';
import { DocumentLegend } from './DocumentLegend';
import { TermSource } from './documentViews';
import { mergeDocumentGraph } from './ExplorationSemantic';
import { ViewTabs } from './graph/ViewTabs';

const customer = node('t-customer', 'Term', 'Customer', { source: 'semantic' });
const corporate = node('t-corporate', 'Term', 'Corporate customer');
const order = node('t-order', 'Term', 'Order', { source: 'semantic', glossary: true });
const clerk = node('r-clerk', 'Role', 'Finance clerk');
const graph = mergeDocumentGraph(
	{ nodes: [], links: [] },
	{
		nodes: [customer, corporate, order, clerk],
		links: [link('IS_A', corporate, customer)],
	},
);

afterEach(cleanup);

describe('the legend of what documents add', () => {
	it('counts the kinds and sources present and filters them when clicked', () => {
		const onKinds = vi.fn();
		const onSources = vi.fn();
		const onCites = vi.fn();
		render(
			<DocumentLegend
				graph={graph}
				hiddenKinds={new Set(['role'])}
				hiddenSources={new Set()}
				showCites={false}
				onHiddenKindsChange={onKinds}
				onHiddenSourcesChange={onSources}
				onShowCitesChange={onCites}
			/>,
		);
		expect(screen.getByRole('button', { name: 'Terms 3' }).getAttribute('aria-pressed')).toBe(
			'true',
		);
		expect(screen.getByRole('button', { name: 'Roles 1' }).getAttribute('aria-pressed')).toBe(
			'false',
		);
		expect(screen.queryByRole('button', { name: /Systems/ })).toBeNull();

		fireEvent.click(screen.getByRole('button', { name: 'Roles 1' }));
		expect(onKinds).toHaveBeenCalledWith(new Set());
		expect(screen.getByRole('button', { name: 'Terms from data 1' })).toBeTruthy();
		fireEvent.click(screen.getByRole('button', { name: 'Glossary terms 2' }));
		expect(onSources).toHaveBeenCalledWith(new Set([TermSource.Glossary]));
		fireEvent.click(screen.getByRole('checkbox', { name: 'Show citations of documents' }));
		expect(onCites).toHaveBeenCalledWith(true);
	});
});

describe('the view tabs', () => {
	it('offer the two layers and only the document views there is something to show in', () => {
		const onChange = vi.fn();
		render(
			<ViewTabs
				layer={ExplorationLayer.Semantic}
				offered={[ExplorationLayer.Taxonomy]}
				onChange={onChange}
			/>,
		);
		expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
			'Semantic objects',
			'Data objects',
			'Taxonomy',
		]);
		fireEvent.click(screen.getByRole('tab', { name: 'Taxonomy' }));
		expect(onChange).toHaveBeenCalledWith(ExplorationLayer.Taxonomy);
	});
});
