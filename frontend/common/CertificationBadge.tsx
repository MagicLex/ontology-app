// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Icon, IconName } from '@/common/icons';
import { badgeClass } from '@/common/Badge';
import { BadgeVariant } from '@/enums/badge';
import { CertificationStatus } from '@/enums/certification';

/** Status text the badge shows, which a control wrapping one names itself with. */
export const CERTIFICATION_LABEL: Record<CertificationStatus, string> = {
	[CertificationStatus.Pending]: 'Pending Approval',
	[CertificationStatus.Partial]: 'Partially Certified',
	[CertificationStatus.Certified]: 'Certified',
};

const VARIANT: Record<CertificationStatus, BadgeVariant> = {
	[CertificationStatus.Certified]: BadgeVariant.Success,
	[CertificationStatus.Partial]: BadgeVariant.Notice,
	[CertificationStatus.Pending]: BadgeVariant.Secondary,
};

const ICON_CLASS: Record<CertificationStatus, string> = {
	[CertificationStatus.Certified]: 'text-primary',
	[CertificationStatus.Partial]: 'text-warning',
	[CertificationStatus.Pending]: 'text-muted-foreground',
};

export type CertificationBadgeProps = {
	status: CertificationStatus;
	/** Render only the colored icon (no pill / text). */
	iconOnly?: boolean;
	/**
	 * Set when an enclosing control already names the status and owns the focus.
	 * The icon then renders as a plain graphic: naming itself would repeat the
	 * control, and taking focus would nest a tab stop inside it.
	 */
	decorative?: boolean;
	/**
	 * Clear inside an element that is already a single tab stop, such as a
	 * clickable row. The icon keeps its name — which an enclosing widget folds
	 * into its own — but stops adding a tab stop of its own to every row.
	 */
	focusable?: boolean;
	className?: string;
};

export const CertificationBadge = ({
	status,
	iconOnly = false,
	decorative = false,
	focusable = true,
	className = '',
}: CertificationBadgeProps) => {
	const title = CERTIFICATION_LABEL[status];

	if (iconOnly) {
		if (decorative) {
			return (
				<Icon
					name={IconName.Certification}
					aria-hidden
					className={`h-4 w-4 shrink-0 ${ICON_CLASS[status]} ${className}`}
				/>
			);
		}

		return (
			<span
				role="img"
				aria-label={title}
				// A status carried by colour alone has to be readable without a
				// mouse, which on its own the badge answers by taking focus to
				// reveal its tooltip.
				tabIndex={focusable ? 0 : undefined}
				className={`group relative inline-flex shrink-0 rounded outline-none focus-visible:ring-3 focus-visible:ring-ring/50 ${className}`}
			>
				<Icon
					name={IconName.Certification}
					aria-hidden
					className={`h-4 w-4 ${ICON_CLASS[status]}`}
				/>
				<span
					aria-hidden
					className="pointer-events-none absolute bottom-full left-1/2 z-[1000] mb-1.5 -translate-x-1/2 rounded-md bg-foreground px-3 py-1.5 text-xs whitespace-nowrap text-background opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-visible:opacity-100"
				>
					{title}
				</span>
			</span>
		);
	}

	return (
		<span title={title} className={`${badgeClass(VARIANT[status])} ${className}`}>
			<Icon name={IconName.Certification} />
			{title}
		</span>
	);
};
