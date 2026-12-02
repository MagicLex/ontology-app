// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ButtonHTMLAttributes, ReactNode } from 'react';

import { SelectButtonTheme } from '@/enums/button';

/**
 * Unlike `Button`, a select button's appearance also depends on whether it is
 * currently the chosen option, so each theme carries its own state classes.
 */
type ThemeClasses = {
	base: string;
	selected?: string;
	unselected?: string;
	danger?: string;
};

const listItemBase =
	'flex w-full cursor-pointer text-left text-sm transition-colors outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50';
// The selected row of a navigation list, as the Hopsworks side navigation marks it.
const navSelected = 'bg-sidebar-accent font-medium text-sidebar-accent-foreground';

const themeClasses: Record<SelectButtonTheme, ThemeClasses> = {
	[SelectButtonTheme.Avatar]: {
		base: 'flex size-8 items-center justify-center rounded-full bg-quartz-primary-shade2 text-xs font-semibold text-primary-strong ring-1 ring-border transition-all outline-none hover:ring-ring focus-visible:ring-3 focus-visible:ring-ring/50',
	},
	[SelectButtonTheme.ListItem]: {
		base: `${listItemBase} items-center gap-1.5 rounded-md px-1.5 py-1 [&_svg]:size-4 [&_svg]:shrink-0`,
		selected: 'bg-accent font-medium text-accent-foreground',
		unselected: 'text-foreground hover:bg-accent hover:text-accent-foreground',
		danger: 'text-destructive-foreground hover:bg-destructive/10 dark:hover:bg-destructive/20',
	},
	[SelectButtonTheme.ListItemLink]: {
		base: `${listItemBase} items-center justify-between gap-2 rounded-md px-3 py-2`,
		selected: navSelected,
		unselected: 'text-foreground hover:bg-accent',
	},
	[SelectButtonTheme.ListItemTwoLine]: {
		// The extra right padding keeps the two text rows clear of the trailing
		// action button that these rows are overlaid with.
		//
		// The rows stretch to the row's width rather than shrinking to their
		// text (`items-start`), so a long value has a width to be clipped
		// against instead of running past the edge.
		base: `${listItemBase} flex-col items-stretch rounded-md px-2 py-1.5 pr-8`,
		selected: navSelected,
		unselected: 'text-foreground hover:bg-accent',
	},
	[SelectButtonTheme.SelectField]: {
		base: 'flex min-h-8 w-full cursor-pointer items-center justify-between gap-2 rounded-lg border border-input bg-muted px-2.5 py-1 text-left text-sm text-foreground transition-colors outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 dark:bg-input/30 dark:hover:bg-input/50',
	},
};

const getStateClasses = (classes: ThemeClasses, selected: boolean, danger: boolean): string => {
	if (danger) return classes.danger ?? '';
	if (selected) return classes.selected ?? '';
	return classes.unselected ?? '';
};

export type SelectButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'className'> & {
	children: ReactNode;
	theme: SelectButtonTheme;
	selected?: boolean;
	danger?: boolean;
};

export const SelectButton = ({
	children,
	theme,
	selected = false,
	danger = false,
	type = 'button',
	...props
}: SelectButtonProps) => {
	const classes = themeClasses[theme];

	return (
		<button
			{...props}
			type={type}
			aria-pressed={selected || undefined}
			className={[classes.base, getStateClasses(classes, selected, danger)]
				.filter(Boolean)
				.join(' ')}
		>
			{children}
		</button>
	);
};
