// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { useId, useState, type ReactNode } from 'react';

import { Icon, IconName } from '@/common/icons';

type Tone = 'default' | 'notice' | 'fail';

const TONE_CLASS: Record<Tone, string> = {
	default: 'border-border',
	notice: 'border-warning/60',
	fail: 'border-destructive/40',
};

type AnswerCardProps = {
	/** Names the card for assistive technology, and heads it unless `title` is given. */
	label: string;
	title?: ReactNode;
	icon: IconName;
	/** Right of the title: a state, a count. */
	meta?: ReactNode;
	tone?: Tone;
	/** Starts closed, opened by its title, as the factory chat's tool cards do. */
	collapsible?: boolean;
	className?: string;
	children: ReactNode;
};

/**
 * One part of an answer (its query, its rows, its citations), as a card in
 * the conversation, the way the factory chat shows a tool call.
 */
export const AnswerCard = ({
	label,
	title,
	icon,
	meta,
	tone = 'default',
	collapsible = false,
	className = '',
	children,
}: AnswerCardProps) => {
	const [open, setOpen] = useState(!collapsible);
	const bodyId = useId();
	const heading = (
		<>
			<Icon name={icon} className="size-3.5 shrink-0 text-muted-foreground" />
			<span className="min-w-0 flex-1 truncate font-medium text-foreground">
				{title ?? label}
			</span>
			{meta}
		</>
	);
	return (
		<section
			aria-label={label}
			className={`min-w-0 rounded-md border bg-card text-xs ${TONE_CLASS[tone]} ${className}`}
		>
			{collapsible ? (
				<button
					type="button"
					aria-expanded={open}
					aria-controls={bodyId}
					onClick={() => setOpen((value) => !value)}
					className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
				>
					<Icon
						name={IconName.ChevronRight}
						className={`size-3.5 shrink-0 text-muted-foreground transition-transform ${open ? 'rotate-90' : ''}`}
					/>
					{heading}
				</button>
			) : (
				<div className="flex items-center gap-2 px-2.5 py-1.5">{heading}</div>
			)}
			{open && (
				<div
					id={bodyId}
					className="flex min-w-0 flex-col gap-2 border-t border-border px-2.5 py-2"
				>
					{children}
				</div>
			)}
		</section>
	);
};
