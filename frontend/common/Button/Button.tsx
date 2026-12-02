// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { forwardRef, type ButtonHTMLAttributes } from 'react';

import { Spinner } from '@/common/Spinner';
import { ButtonTheme, Size } from '@/enums/button';

// The Hopsworks button: one shape, a few looks. Primary is the solid green
// call to action, Secondary and Outline (and Soft, Minimal) the outlined
// button for everything else, the danger themes the red-tinted destructive
// button, and the icon themes the borderless icon button.
const OUTLINE =
	'border border-border bg-background text-foreground hover:bg-muted hover:text-foreground aria-expanded:bg-muted dark:border-input dark:bg-input/30 dark:hover:bg-input/50';
const DESTRUCTIVE =
	'border border-transparent bg-destructive/10 text-destructive-foreground hover:bg-destructive/20 focus-visible:border-destructive/40 focus-visible:ring-destructive/20 dark:bg-destructive/20 dark:hover:bg-destructive/30';
const GHOST_ICON =
	'border border-transparent text-muted-foreground hover:bg-muted hover:text-foreground aria-expanded:bg-muted aria-expanded:text-foreground dark:hover:bg-muted/50';

const themeClasses: Record<ButtonTheme, string> = {
	[ButtonTheme.Primary]:
		'border border-transparent bg-primary text-primary-foreground hover:bg-primary-hover active:bg-primary-active',
	[ButtonTheme.Secondary]: OUTLINE,
	[ButtonTheme.Outline]: OUTLINE,
	[ButtonTheme.Soft]: OUTLINE,
	[ButtonTheme.Minimal]: OUTLINE,
	[ButtonTheme.Danger]: DESTRUCTIVE,
	[ButtonTheme.DangerOutline]: DESTRUCTIVE,
	[ButtonTheme.DangerSubtle]: DESTRUCTIVE,
	[ButtonTheme.Icon]: GHOST_ICON,
	[ButtonTheme.IconNeutral]: GHOST_ICON,
	[ButtonTheme.IconDanger]:
		'border border-transparent text-muted-foreground hover:bg-destructive/10 hover:text-destructive-foreground dark:hover:bg-destructive/20',
};

const sizeClasses: Record<Size, string> = {
	[Size.SMALL]: "h-7 gap-1 rounded-md text-[0.8rem] [&_svg:not([class*='size-'])]:size-3.5",
	[Size.REGULAR]: 'h-8 gap-1.5 rounded-lg text-sm',
	[Size.LARGE]: 'h-9 gap-1.5 rounded-lg text-sm',
};

const iconOnlySizeClasses: Record<Size, string> = {
	[Size.SMALL]: 'w-7',
	[Size.REGULAR]: 'w-8',
	[Size.LARGE]: 'w-9',
};

const setPaddingClasses = (noPadding: boolean): string => (noPadding ? 'p-0' : 'px-2.5');

export type ButtonProps = {
	theme?: ButtonTheme;
	size?: Size;
	loading?: boolean;
	iconOnly?: boolean;
	noPadding?: boolean;
	rounded?: boolean;
	full?: boolean;
};

export const Button = forwardRef<
	HTMLButtonElement,
	ButtonProps & Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'className'>
>(
	(
		{
			children,
			theme = ButtonTheme.Primary,
			size = Size.REGULAR,
			loading = false,
			iconOnly = false,
			noPadding = false,
			rounded = false,
			full = false,
			disabled = false,
			type = 'button',
			...props
		},
		ref,
	) => (
		<button
			{...props}
			ref={ref}
			type={type}
			disabled={disabled || loading}
			aria-busy={loading || undefined}
			className={[
				"inline-flex shrink-0 cursor-pointer items-center justify-center bg-clip-padding font-medium whitespace-nowrap transition-all outline-none select-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 active:translate-y-px disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
				themeClasses[theme],
				sizeClasses[size],
				rounded && 'rounded-full',
				iconOnly ? iconOnlySizeClasses[size] : setPaddingClasses(noPadding),
				iconOnly && 'p-0',
				full && 'w-full',
			]
				.filter(Boolean)
				.join(' ')}
		>
			{loading && <Spinner className="size-4 text-current" />}
			{children}
		</button>
	),
);

Button.displayName = 'Button';
