// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from 'react';

import { Icon, type IconName } from '@/common/icons';

type PageHeaderProps = {
	title: ReactNode;
	icon?: IconName;
	/** One line on what the page is for, under the title. */
	description?: ReactNode;
	/** Right of the title: the page's actions, a count. */
	actions?: ReactNode;
	/** A row of tabs under the title. */
	tabs?: ReactNode;
	/** A row of search and filters under the title (and tabs). */
	toolbar?: ReactNode;
};

/**
 * The strip at the top of a page, as Hopsworks heads its pages: the title
 * with the page's actions, then tabs and a toolbar, each row on the card
 * surface with a line under it.
 */
export const PageHeader = ({
	title,
	icon,
	description,
	actions,
	tabs,
	toolbar,
}: PageHeaderProps) => (
	<div className="flex shrink-0 flex-col border-b border-border bg-card">
		<div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 pt-4 pb-3">
			<div className="flex min-w-0 flex-1 items-start gap-2">
				{icon != null && (
					<Icon
						name={icon}
						className="mt-0.5 size-4 shrink-0 text-muted-foreground"
						aria-hidden
					/>
				)}
				<div className="flex min-w-0 flex-col gap-0.5">
					<h1 className="truncate text-base font-semibold text-foreground">{title}</h1>
					{description != null && (
						<p className="text-sm text-muted-foreground">{description}</p>
					)}
				</div>
			</div>
			{actions != null && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
		</div>
		{tabs != null && <div className="border-t border-border px-5 pt-1.5 pb-[5px]">{tabs}</div>}
		{toolbar != null && <div className="border-t border-border px-5 py-3">{toolbar}</div>}
	</div>
);
