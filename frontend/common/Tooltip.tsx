// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

const OPEN_DELAY_MS = 400;
// Long enough to move the pointer from the trigger onto the tooltip, which can scroll.
const CLOSE_DELAY_MS = 100;
const GAP_PX = 4;

type Placement = { left: number; top?: number; bottom?: number; transform?: string };

const placeBelowOrAbove = (rect: DOMRect): Placement =>
	rect.bottom > window.innerHeight * 0.6
		? { left: rect.left, bottom: window.innerHeight - rect.top + GAP_PX }
		: { left: rect.left, top: rect.bottom + GAP_PX };

const placeRight = (rect: DOMRect): Placement => ({
	left: rect.right + GAP_PX * 2,
	top: rect.top + rect.height / 2,
	transform: 'translateY(-50%)',
});

// The Hopsworks tooltip: small inverted text on a rounded panel.
const PANEL_CLASS = 'z-[1000] rounded-md bg-foreground px-3 py-1.5 text-xs text-background';

type TooltipProps = {
	content: ReactNode;
	/** Classes added to the floating panel; a width cap here replaces the default one. */
	className?: string;
	/** `right` beside the element, for a rail of icons; below it (or above) by default. */
	side?: 'bottom' | 'right';
	children: ReactNode;
};

/**
 * Shows `content` under the wrapped element on hover or keyboard focus,
 * aligned to its start edge, or above it near the bottom of the viewport.
 */
export const Tooltip = ({ content, className, side = 'bottom', children }: TooltipProps) => {
	const id = useId();
	const triggerRef = useRef<HTMLSpanElement | null>(null);
	const timer = useRef<number | undefined>(undefined);
	const [placement, setPlacement] = useState<Placement | null>(null);

	const schedule = useCallback((fn: () => void, delay: number) => {
		window.clearTimeout(timer.current);
		timer.current = window.setTimeout(fn, delay);
	}, []);

	const open = useCallback(() => {
		schedule(() => {
			const target = triggerRef.current?.firstElementChild;
			if (target == null) return;
			const rect = target.getBoundingClientRect();
			setPlacement(side === 'right' ? placeRight(rect) : placeBelowOrAbove(rect));
		}, OPEN_DELAY_MS);
	}, [schedule, side]);

	const close = useCallback(() => schedule(() => setPlacement(null), CLOSE_DELAY_MS), [schedule]);
	const keepOpen = useCallback(() => window.clearTimeout(timer.current), []);

	useEffect(() => () => window.clearTimeout(timer.current), []);

	useEffect(() => {
		if (placement == null) return;
		const dismiss = () => setPlacement(null);
		const onKey = (event: KeyboardEvent) => {
			if (event.key === 'Escape') dismiss();
		};
		window.addEventListener('scroll', dismiss, true);
		window.addEventListener('keydown', onKey);
		return () => {
			window.removeEventListener('scroll', dismiss, true);
			window.removeEventListener('keydown', onKey);
		};
	}, [placement]);

	return (
		<>
			<span
				ref={triggerRef}
				className="contents"
				onPointerEnter={open}
				onPointerLeave={close}
				onFocus={open}
				onBlur={close}
				aria-describedby={placement == null ? undefined : id}
			>
				{children}
			</span>
			{placement != null &&
				createPortal(
					<div
						id={id}
						role="tooltip"
						onPointerEnter={keepOpen}
						onPointerLeave={close}
						className={`fixed ${PANEL_CLASS} ${className ?? 'max-w-xs'}`}
						style={placement}
					>
						{content}
					</div>,
					document.body,
				)}
		</>
	);
};
