// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { useState } from 'react';
import { Link } from 'react-router';

import { dashboardApi } from '@/api/dashboard';
import { Button } from '@/common/Button';
import { Icon, IconName } from '@/common/icons';
import { notify } from '@/common/notifier';
import { ButtonTheme, Size } from '@/enums/button';
import type { DashboardTile } from '@/types/dashboard';

export type AddToDashboardProps = {
	conversationId: string;
	/** The answer's message, by the id the server keeps it under. */
	messageId: string;
	/** The answer is a tile of the dashboard already. */
	added: boolean;
	onAdded: (tile: DashboardTile) => void;
};

/**
 * Under an answer's chart or table: saves the answer as a tile of the
 * dashboard, and says so once it is one.
 */
export const AddToDashboard = ({
	conversationId,
	messageId,
	added,
	onAdded,
}: AddToDashboardProps) => {
	const [adding, setAdding] = useState(false);

	if (added) {
		return (
			<p className="flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
				<Icon name={IconName.Check} className="size-3.5 text-primary-strong" aria-hidden />
				On the dashboard.
				<Link
					to="/dashboard"
					className="text-primary-strong underline underline-offset-2 outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
				>
					Open dashboard
				</Link>
			</p>
		);
	}

	const add = async () => {
		setAdding(true);
		const res = await dashboardApi.addTile(conversationId, messageId);
		setAdding(false);
		if (res.error) {
			notify.error('Could not add to the dashboard', res.message);
			return;
		}
		onAdded(res.data);
		notify.success('Added to the dashboard', res.data.title);
	};

	return (
		<div>
			<Button
				theme={ButtonTheme.Secondary}
				size={Size.SMALL}
				loading={adding}
				onClick={() => void add()}
			>
				{!adding && <Icon name={IconName.Dashboard} />}
				Add to dashboard
			</Button>
		</div>
	);
};
