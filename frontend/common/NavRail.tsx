// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useState } from 'react';
import { Link, useLocation } from 'react-router';

import { Button } from '@/common/Button';
import { Icon, IconName } from '@/common/icons';
import { Tooltip } from '@/common/Tooltip';
import { ButtonTheme, Size } from '@/enums/button';
import { Permission } from '@/enums/auth';
import { useMe } from '@/hooks/useMe';

type NavItem = {
	icon: IconName;
	href: string;
	label: string;
	adminOnly?: boolean;
	permission?: Permission;
};

const navItems: NavItem[] = [
	{ icon: IconName.ChatBubble, href: '/chat', label: 'Chat', permission: Permission.ChatUse },
	// Tiles show data, as chat answers do: for the members who may chat.
	{
		icon: IconName.Dashboard,
		href: '/dashboard',
		label: 'Dashboard',
		permission: Permission.ChatUse,
	},
	{ icon: IconName.Discovery, href: '/discovery', label: 'Discovery' },
	{ icon: IconName.Terms, href: '/terms', label: 'Terms' },
	{ icon: IconName.ChartBar, href: '/analysis', label: 'Analysis' },
	{ icon: IconName.Exploration, href: '/exploration', label: 'Exploration' },
	{ icon: IconName.Database, href: '/data', label: 'Data' },
	{ icon: IconName.ChartLine, href: '/analytics', label: 'Analytics', adminOnly: true },
	{ icon: IconName.Settings, href: '/settings', label: 'Settings' },
];

const COLLAPSED_KEY = 'ontology.nav.collapsed';
// Below this width the navigation starts as icons, leaving the page the room.
const WIDE_PX = 1024;

const initiallyCollapsed = (): boolean => {
	try {
		const stored = window.localStorage.getItem(COLLAPSED_KEY);
		if (stored != null) return stored === 'true';
	} catch {
		// Without storage the width decides.
	}
	return window.innerWidth < WIDE_PX;
};

/**
 * The app's sections, as the Hopsworks side navigation lists them: icon and
 * name, the current one marked, collapsible to a rail of icons whose names
 * show beside them.
 */
export const NavRail = () => {
	const { pathname } = useLocation();
	const { isAdmin, can } = useMe();
	const [collapsed, setCollapsed] = useState(initiallyCollapsed);
	const visibleItems = navItems.filter(
		(item) => (!item.adminOnly || isAdmin) && (item.permission == null || can(item.permission)),
	);

	const toggle = () => {
		setCollapsed((value) => {
			try {
				window.localStorage.setItem(COLLAPSED_KEY, String(!value));
			} catch {
				// The choice lasts until the page is reloaded.
			}
			return !value;
		});
	};

	return (
		<nav
			aria-label="Sections"
			className={`flex h-full shrink-0 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[width] duration-200 ease-out ${
				collapsed ? 'w-12' : 'w-52'
			}`}
		>
			<div
				className={`flex h-12 shrink-0 items-center ${collapsed ? 'justify-center' : 'px-2'}`}
			>
				<Button
					theme={ButtonTheme.IconNeutral}
					size={Size.SMALL}
					iconOnly
					onClick={toggle}
					aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'}
				>
					<Icon name={IconName.PanelLeft} />
				</Button>
			</div>
			<ul
				className={`flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto pb-3 ${collapsed ? 'items-center' : 'px-2'}`}
			>
				{visibleItems.map((item) => {
					const isActive = pathname.startsWith(item.href);
					const link = (
						<Link
							to={item.href}
							aria-current={isActive ? 'page' : undefined}
							className={`flex h-8 shrink-0 items-center gap-2 rounded-md text-sm outline-none transition-colors focus-visible:ring-2 focus-visible:ring-sidebar-ring ${
								collapsed ? 'w-8 justify-center' : 'w-full px-2'
							} ${
								isActive
									? 'bg-sidebar-accent font-medium text-sidebar-accent-foreground'
									: 'text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground'
							}`}
						>
							<Icon name={item.icon} className="size-4 shrink-0" />
							<span className={collapsed ? 'sr-only' : 'truncate'}>{item.label}</span>
						</Link>
					);
					return (
						<li key={item.href} className={collapsed ? undefined : 'w-full'}>
							{collapsed ? (
								<Tooltip content={item.label} side="right">
									{link}
								</Tooltip>
							) : (
								link
							)}
						</li>
					);
				})}
			</ul>
		</nav>
	);
};
