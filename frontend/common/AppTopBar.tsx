// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Link } from 'react-router';

import { Breadcrumbs } from '@/common/Breadcrumbs';
import { GlobalSearch } from '@/common/GlobalSearch';
import { Icon, IconName } from '@/common/icons';
import { UserMenu } from '@/common/UserMenu';
import { useBreadcrumbs } from '@/contexts/BreadcrumbContext';
import { appLocation } from '@/lib/appLocation';

/**
 * The app's header, laid out as the Hopsworks one: the app and the system it
 * belongs to on the left, where the page is, then search and the member.
 */
export const AppTopBar = () => {
	const { items, rightSlot } = useBreadcrumbs();
	const location = appLocation();

	return (
		<header className="relative z-30 flex h-14 shrink-0 items-center gap-3 border-b border-border bg-background px-4">
			<Link
				to="/"
				className="flex shrink-0 items-center gap-2 rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
			>
				<Icon name={IconName.Logo} className="size-6 text-primary" aria-hidden />
				<span className="text-sm font-semibold text-foreground">Ontology</span>
			</Link>
			{location != null && (
				<span
					className="hidden min-w-0 max-w-80 shrink items-center gap-1.5 rounded-md border border-border px-2 py-0.5 text-xs text-muted-foreground lg:inline-flex"
					title={`App ${location.app} in project ${location.project}`}
				>
					<span className="truncate font-medium text-foreground">{location.app}</span>
					<span aria-hidden>·</span>
					<span className="truncate">{location.project}</span>
				</span>
			)}
			{items.length > 0 && (
				<span aria-hidden className="hidden h-5 w-px shrink-0 bg-border sm:block" />
			)}
			<div className="flex min-w-0 flex-1 items-center">
				<Breadcrumbs items={items} />
			</div>
			<div className="flex shrink-0 items-center gap-3">
				{rightSlot ? <div className="flex items-center gap-2">{rightSlot}</div> : null}
				<GlobalSearch />
				<UserMenu />
			</div>
		</header>
	);
};
