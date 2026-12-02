// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import type { Dashboard, DashboardTile } from '@/types/dashboard';
import type { SemanticRequest } from '@/types/semanticQuery';

// A dashboard of the wwi order desk, as `GET api/dashboard` answers it.

const request = (fields: Partial<SemanticRequest>): SemanticRequest => ({
	metrics: [],
	group_by: [],
	where: [],
	filters: [],
	having: [],
	order_by: [],
	limit: null,
	time_range: null,
	apply_group_by: true,
	...fields,
});

const BY_STATUS = [
	{ order__status: 'Delivered', order_count: 31 },
	{ order__status: 'Shipped', order_count: 7 },
	{ order__status: 'Cancelled', order_count: 4 },
];

const byStatusRequest = request({
	metrics: ['order_count'],
	group_by: ['order__status'],
	time_range: { start: '2025-03-01', end: '2025-03-31' },
});

/** A tile drawn as a bar chart, added by `scientist`, who can open its conversation. */
export const ORDERS_BY_STATUS: DashboardTile = {
	id: '0b0e7a52-6f0c-4c53-9c0a-3f1d1f6b7a11',
	title: 'How many orders were placed in March 2025, by status?',
	kind: 'metric_query',
	request: byStatusRequest,
	charted: true,
	created_by: 'scientist',
	created_at: '2026-12-01T09:12:00Z',
	source: {
		conversation_id: '5d1f3c9e-2a44-4f0b-8a7e-9e2b6c1d4f22',
		message_id: '7c1e2a52-6f0c-4c53-9c0a-3f1d1f6b7a33',
		available: true,
	},
	result: {
		refreshed_at: '2026-12-02T08:30:00Z',
		build: 5140,
		columns: ['order__status', 'order_count'],
		rows: BY_STATUS,
		chart: {
			type: 'bar',
			title: 'Orders by status',
			x: { key: 'order__status', label: 'order__status' },
			y: { label: 'order_count', format: 'compact' },
			series: [{ key: 'order_count', label: 'order_count', color: 'green' }],
			data: BY_STATUS,
		},
		semantic_query: {
			kind: 'metric_query',
			project: 'sales_ontology',
			build: 5140,
			request: byStatusRequest,
			sql: 'SELECT "status" AS "order__status", COUNT(DISTINCT "order_id") AS "order_count" FROM "sales_orders" GROUP BY 1',
			rows: 3,
			cut: false,
			cache: 'miss',
		},
	},
	refresh_error: null,
	withheld: null,
};

const LOW_STOCK = [
	{ product__product_name: 'USB rocket launcher (Gray)', product__stock_on_hand: 12 },
	{ product__product_name: 'Ride on toy sedan car (Red)', product__stock_on_hand: 3 },
];

const lowStockRequest = request({
	group_by: ['product__product_name', 'product__stock_on_hand'],
	filters: [{ group_by: 'product__stock_on_hand', op: '<', value: 20 }],
});

/** A table tile another member added, whose last refresh the served build refused. */
export const LOW_STOCK_TILE: DashboardTile = {
	id: '9e2b6c1d-2a44-4f0b-8a7e-5d1f3c9e4f22',
	title: 'Which products have fewer than 20 in stock?',
	kind: 'listing',
	request: lowStockRequest,
	charted: false,
	created_by: 'owner',
	created_at: '2026-11-30T14:00:00Z',
	source: { conversation_id: null, message_id: null, available: false },
	result: {
		refreshed_at: '2026-11-30T14:00:05Z',
		build: 5139,
		columns: ['product__product_name', 'product__stock_on_hand'],
		rows: LOW_STOCK,
		chart: null,
		semantic_query: {
			kind: 'listing',
			project: 'sales_ontology',
			build: 5139,
			request: lowStockRequest,
			sql: 'SELECT "product_name", "stock_on_hand" FROM "sales_products" WHERE "stock_on_hand" < 20',
			rows: 2,
			cut: false,
		},
	},
	refresh_error: {
		message:
			'The semantic layer no longer accepts this query: product__stock_on_hand is not a group-by a query without metrics can list',
		at: '2026-12-02T08:30:02Z',
	},
	withheld: null,
};

export const DASHBOARD: Dashboard = {
	tiles: [ORDERS_BY_STATUS, LOW_STOCK_TILE],
	limits: { tiles: 24, rows: 1000, refreshes: 2 },
};
