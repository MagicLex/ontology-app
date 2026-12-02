// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Link, useLocation } from 'react-router';

import { tabClass } from '@/common/Tabs';
import { useMe } from '@/hooks/useMe';

type NavItem = { label: string; href: string; everyone?: boolean };

const NAV_ITEMS: NavItem[] = [
	{ label: 'Sources', href: '/settings/sources' },
	{ label: 'Documents', href: '/settings/documents', everyone: true },
	{ label: 'Tags', href: '/settings/tags' },
	{ label: 'Rules', href: '/settings/rules' },
	{ label: 'PII', href: '/settings/pii' },
	{ label: 'Semantic input', href: '/settings/semantic-input' },
	{ label: 'Semantic compilation', href: '/settings/semantic-compilation' },
	{ label: 'Agent', href: '/settings/agent-settings' },
];

export const SettingsNav = () => {
	const { pathname } = useLocation();
	const { isAdmin } = useMe();

	return (
		<nav className="flex flex-wrap items-center gap-x-1 gap-y-1" aria-label="Settings sections">
			{NAV_ITEMS.filter((item) => isAdmin || item.everyone).map((item) => {
				const selected = pathname === item.href || pathname.startsWith(`${item.href}/`);
				return (
					<Link
						key={item.href}
						to={item.href}
						aria-current={selected ? 'page' : undefined}
						className={tabClass(selected)}
					>
						{item.label}
					</Link>
				);
			})}
		</nav>
	);
};
