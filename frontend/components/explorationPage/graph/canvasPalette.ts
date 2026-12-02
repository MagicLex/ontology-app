// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { NODE_TYPE_ACCENT_COLOR, NODE_TYPES, type NodeType } from './nodeTypeColors';

type Rgb = readonly [number, number, number];

/**
 * The graph's colours for the theme the page shows, resolved from the
 * Hopsworks tokens: Sigma draws with WebGL and Canvas2D, which read neither
 * CSS variables nor Tailwind classes, only plain colours.
 */
export type CanvasPalette = {
	dark: boolean;
	background: string;
	label: string;
	/** Behind a node's caption, so it reads over the node's own colour. */
	labelHalo: string;
	hoverRing: string;
	shadow: string;
	nodeFill: Record<NodeType, string>;
	nodeFillDimmed: Record<NodeType, string>;
	nodeBorder: Record<NodeType, string>;
	nodeBorderDimmed: Record<NodeType, string>;
	/** A Term a document made: the ring inside its border. */
	documentMarker: string;
	documentMarkerDimmed: string;
	edge: string;
	edgeDimmed: string;
	edgeCites: string;
	edgeLabel: string;
};

// How much of a type's colour tints its node: pale on the light canvas,
// deeper on the dark one so nodes read as coloured shapes, not grey discs.
const FILL_LIGHT = 0.2;
const FILL_DARK = 0.32;
// How much of a colour a dimmed node keeps: low, so the nodes in play stand out.
const DIMMED = 0.22;
// Edges are thin, so they keep more of the brand green than a node's fill.
const EDGE_ALPHA_LIGHT = 0.85;
const EDGE_ALPHA_DARK = 0.7;
const EDGE_DIMMED_LIGHT = 0.6;
const EDGE_DIMMED_DARK = 0.5;
const CITES_STRENGTH = 0.45;

let probe: { element: HTMLElement; context: CanvasRenderingContext2D | null } | null = null;

/** A CSS colour, var() and color-mix() included, as sRGB bytes. */
const resolve = (color: string): Rgb => {
	if (probe == null) {
		const element = document.createElement('span');
		element.style.display = 'none';
		document.body.appendChild(element);
		const canvas = document.createElement('canvas');
		canvas.width = 1;
		canvas.height = 1;
		probe = { element, context: canvas.getContext('2d', { willReadFrequently: true }) };
	}
	probe.element.style.color = '';
	probe.element.style.color = color;
	const computed = getComputedStyle(probe.element).color;
	const context = probe.context;
	if (context == null) return [128, 128, 128];
	context.clearRect(0, 0, 1, 1);
	context.fillStyle = computed;
	context.fillRect(0, 0, 1, 1);
	const [r, g, b] = context.getImageData(0, 0, 1, 1).data;
	return [r, g, b];
};

const hex = ([r, g, b]: Rgb): string =>
	`#${[r, g, b].map((value) => Math.round(value).toString(16).padStart(2, '0')).join('')}`;

const mix = (color: Rgb, toward: Rgb, amount: number): Rgb => [
	color[0] * amount + toward[0] * (1 - amount),
	color[1] * amount + toward[1] * (1 - amount),
	color[2] * amount + toward[2] * (1 - amount),
];

const rgba = ([r, g, b]: Rgb, alpha: number): string =>
	`rgba(${Math.round(r)}, ${Math.round(g)}, ${Math.round(b)}, ${alpha})`;

const byType = (value: (kind: NodeType) => string) =>
	Object.fromEntries(NODE_TYPES.map((kind) => [kind, value(kind)])) as Record<NodeType, string>;

export const readCanvasPalette = (): CanvasPalette => {
	const dark = document.documentElement.classList.contains('dark');
	const background = resolve('var(--background)');
	const foreground = resolve('var(--foreground)');
	const muted = resolve('var(--muted-foreground)');
	const primary = resolve('var(--primary)');
	const accents = byType((kind) => hex(resolve(NODE_TYPE_ACCENT_COLOR[kind])));
	const fill = (kind: NodeType): Rgb =>
		mix(resolve(NODE_TYPE_ACCENT_COLOR[kind]), background, dark ? FILL_DARK : FILL_LIGHT);
	const marker = resolve(NODE_TYPE_ACCENT_COLOR.document);
	return {
		dark,
		background: hex(background),
		label: hex(foreground),
		labelHalo: hex(background),
		hoverRing: hex(resolve('var(--popover)')),
		shadow: hex(dark ? background : foreground),
		nodeFill: byType((kind) => hex(fill(kind))),
		nodeFillDimmed: byType((kind) => hex(mix(fill(kind), background, DIMMED))),
		nodeBorder: accents,
		nodeBorderDimmed: byType((kind) =>
			hex(mix(resolve(NODE_TYPE_ACCENT_COLOR[kind]), background, DIMMED)),
		),
		documentMarker: hex(marker),
		documentMarkerDimmed: hex(mix(marker, background, DIMMED)),
		edge: rgba(primary, dark ? EDGE_ALPHA_DARK : EDGE_ALPHA_LIGHT),
		edgeDimmed: hex(mix(primary, background, dark ? EDGE_DIMMED_DARK : EDGE_DIMMED_LIGHT)),
		edgeCites: hex(mix(muted, background, CITES_STRENGTH)),
		edgeLabel: hex(muted),
	};
};
