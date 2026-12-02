// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

export const NODE_TYPES = [
	'term',
	'table',
	'schema',
	'column',
	'columnAttribute',
	'role',
	'system',
	'businessRule',
	'document',
] as const;

export type NodeType = (typeof NODE_TYPES)[number];

/**
 * Each type's own colour, a token of the Hopsworks palette (`--node-*` in
 * `styles/globals.css`, set for light and dark): a node's border on the canvas
 * and its swatch in the legends, one source so the two never drift apart.
 * CSS values: the DOM uses them as they are, the canvas resolves them
 * (`canvasPalette.ts`).
 */
export const NODE_TYPE_ACCENT_COLOR: Record<NodeType, string> = {
	term: 'var(--node-term)',
	table: 'var(--node-table)',
	schema: 'var(--node-schema)',
	column: 'var(--node-column)',
	columnAttribute: 'var(--node-column-attribute)',
	role: 'var(--node-role)',
	system: 'var(--node-system)',
	businessRule: 'var(--node-business-rule)',
	document: 'var(--node-document)',
};

/** The inner ring that marks a Term a document made, beside the Terms from data. */
export const DOCUMENT_SOURCE_MARKER_COLOR = NODE_TYPE_ACCENT_COLOR.document;

/** A colour's pale tint, the fill of a legend swatch. */
export const nodeTint = (color: string): string => `color-mix(in oklab, ${color} 20%, transparent)`;
