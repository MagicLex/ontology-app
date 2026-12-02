// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import type { ButtonHTMLAttributes, ReactNode } from 'react';

import { TabsVariant } from '@/enums/tabs';

// The Hopsworks tabs. Line tabs head a page and mark the current one with a bar
// under it; segmented tabs switch between views of one thing, inside a muted track.
const LIST_CLASS: Record<TabsVariant, string> = {
	[TabsVariant.Line]: 'flex w-fit max-w-full flex-wrap items-center gap-1',
	[TabsVariant.Segmented]:
		'inline-flex h-8 w-fit max-w-full items-center overflow-x-auto rounded-lg border border-border bg-muted p-[3px]',
};

const TAB_BASE =
	"relative inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md border text-sm font-medium whitespace-nowrap transition-all outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4";

const TAB_CLASS: Record<TabsVariant, { base: string; selected: string; unselected: string }> = {
	[TabsVariant.Line]: {
		base: `${TAB_BASE} h-8 px-1.5 after:absolute after:inset-x-0 after:-bottom-[5px] after:h-0.5 after:bg-foreground after:opacity-0 after:transition-opacity`,
		selected: 'border-transparent text-foreground after:opacity-100',
		unselected:
			'border-transparent text-foreground/60 hover:text-foreground dark:text-muted-foreground dark:hover:text-foreground',
	},
	[TabsVariant.Segmented]: {
		base: `${TAB_BASE} h-full px-2`,
		selected: 'border-border bg-background text-foreground dark:border-input dark:bg-input/30',
		unselected:
			'border-transparent text-foreground/60 hover:text-foreground dark:text-muted-foreground dark:hover:text-foreground',
	},
};

export const tabClass = (selected: boolean, variant: TabsVariant = TabsVariant.Line): string => {
	const classes = TAB_CLASS[variant];
	return `${classes.base} ${selected ? classes.selected : classes.unselected}`;
};

type TabListProps = {
	label: string;
	variant?: TabsVariant;
	children: ReactNode;
};

export const TabList = ({ label, variant = TabsVariant.Line, children }: TabListProps) => (
	<div role="tablist" aria-label={label} className={LIST_CLASS[variant]}>
		{children}
	</div>
);

type TabProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'className' | 'role'> & {
	selected: boolean;
	variant?: TabsVariant;
};

export const Tab = ({
	selected,
	variant = TabsVariant.Line,
	type = 'button',
	...props
}: TabProps) => (
	<button
		{...props}
		type={type}
		role="tab"
		aria-selected={selected}
		className={tabClass(selected, variant)}
	/>
);
