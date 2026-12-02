// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import type { ComponentProps } from 'react';

import { BadgeVariant } from '@/enums/badge';

// The Hopsworks badge. Status badges tint their background with the status
// colour and set their text in its readable shade.
const VARIANT_CLASS: Record<BadgeVariant, string> = {
	[BadgeVariant.Default]: 'border-transparent bg-primary text-primary-foreground',
	[BadgeVariant.Secondary]: 'border-transparent bg-secondary text-secondary-foreground',
	[BadgeVariant.Outline]: 'border-border bg-background text-foreground',
	[BadgeVariant.Success]:
		'border-transparent bg-success/10 text-success-foreground dark:bg-success/20',
	[BadgeVariant.Notice]:
		'border-transparent bg-warning/10 text-warning-foreground dark:bg-warning/20',
	[BadgeVariant.Fail]:
		'border-transparent bg-destructive/10 text-destructive-foreground dark:bg-destructive/20',
	[BadgeVariant.Info]: 'border-transparent bg-info/10 text-info-foreground dark:bg-info/20',
};

const BADGE_BASE =
	'inline-flex h-5 w-fit max-w-full shrink-0 items-center justify-center gap-1 overflow-hidden rounded-4xl border px-2 py-0.5 text-xs font-medium whitespace-nowrap [&>svg]:pointer-events-none [&>svg]:size-3';

export const badgeClass = (variant: BadgeVariant = BadgeVariant.Secondary): string =>
	`${BADGE_BASE} ${VARIANT_CLASS[variant]}`;

type BadgeProps = Omit<ComponentProps<'span'>, 'className'> & {
	variant?: BadgeVariant;
};

export const Badge = ({ variant = BadgeVariant.Secondary, ...props }: BadgeProps) => (
	<span data-slot="badge" className={badgeClass(variant)} {...props} />
);
