// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState } from 'react';
import { visualizationApi } from '@/api/settings';
import { Toast } from '@/common/Toast';
import { ToastVariant } from '@/enums/toast';
import { Toggle } from '@/common/Toggle';

export function AgentSettingsPage() {
	// Defaults to on (matches a missing `visualization_enabled` configuration)
	// until the server value is fetched, so the switch never flashes "off" first.
	const [visualization, setVisualization] = useState(true);
	const [saving, setSaving] = useState(false);
	const [error, setError] = useState<string | null>(null);

	useEffect(() => {
		let cancelled = false;
		visualizationApi.get().then((res) => {
			if (cancelled || res.error) return;
			setVisualization(res.enabled);
		});
		return () => {
			cancelled = true;
		};
	}, []);

	const handleToggle = async () => {
		if (saving) return;
		const next = !visualization;
		setSaving(true);
		setError(null);
		setVisualization(next);

		const res = await visualizationApi.setEnabled(next);
		setSaving(false);

		if (res.error) {
			setVisualization(!next); // roll back the optimistic update
			setError(res.message ?? 'Failed to update setting. Please try again.');
		}
	};

	return (
		<main className="min-h-0 min-w-0 flex-1 overflow-y-auto bg-background px-5 py-5">
			<div className="w-full max-w-5xl space-y-5">
				<h2 className="text-base font-semibold text-foreground">Agent Settings</h2>

				<div className="rounded-lg border border-border bg-card p-4">
					<div className="flex items-center justify-between gap-4">
						<div className="min-w-0">
							<h3 className="text-sm font-semibold text-foreground">
								Visualize SQL Results
							</h3>
							<p className="mt-1 text-sm text-muted-foreground">
								Auto-generate visualizations for SQL results, for all users
							</p>
						</div>
						<Toggle
							checked={visualization}
							disabled={saving}
							onChange={() => {
								void handleToggle();
							}}
							aria-label="Visualize SQL Results"
						/>
					</div>
				</div>
			</div>

			<Toast
				open={error !== null}
				message={error ?? ''}
				variant={ToastVariant.Error}
				onClose={() => setError(null)}
			/>
		</main>
	);
}
