// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Outlet } from 'react-router';

import { IconName } from '@/common/icons';
import { PageHeader } from '@/common/PageHeader';
import { SettingsNav } from '@/components/settings/SettingsNav';

/** Settings as Hopsworks lays out its settings: one header whose tabs are the pages. */
export const SettingsPanelLayout = () => (
	<div className="flex h-full w-full min-w-0 flex-col bg-background">
		<PageHeader title="Settings" icon={IconName.Settings} tabs={<SettingsNav />} />
		<div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
			<Outlet />
		</div>
	</div>
);
