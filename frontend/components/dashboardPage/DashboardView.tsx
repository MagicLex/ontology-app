// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';

import { dashboardApi } from '@/api/dashboard';
import { Button } from '@/common/Button';
import { EmptyState } from '@/common/EmptyState';
import { Icon, IconName } from '@/common/icons';
import { notify } from '@/common/notifier';
import { PageHeader } from '@/common/PageHeader';
import { SkeletonCard } from '@/common/Skeleton';
import { ButtonTheme, Size } from '@/enums/button';
import { EmptyStateVariant } from '@/enums/emptyState';
import type { Dashboard, DashboardTile } from '@/types/dashboard';
import { TileCard } from './TileCard';
import { TileQueryModal } from './TileQueryModal';

// As many columns as fit tiles at least 28rem wide; one column in a narrow window.
const GRID_CLASS = 'grid gap-4 grid-cols-[repeat(auto-fill,minmax(min(100%,28rem),1fr))]';

/**
 * The system's dashboard: the chat answers its members saved, each as a tile
 * with its chart or table, refreshed by running its semantic query again.
 */
export const DashboardView = () => {
	const navigate = useNavigate();
	const [dashboard, setDashboard] = useState<Dashboard | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [refreshing, setRefreshing] = useState<ReadonlySet<string>>(new Set());
	const [refreshingAll, setRefreshingAll] = useState(false);
	const [queryOf, setQueryOf] = useState<string | null>(null);

	// Counts the reads asked for: Retry asks for another.
	const [attempt, setAttempt] = useState(0);

	useEffect(() => {
		let active = true;
		void dashboardApi.get().then((res) => {
			if (!active) return;
			if (res.error) {
				setError(res.message ?? 'Failed to load the dashboard');
				return;
			}
			setDashboard(res.data);
		});
		return () => {
			active = false;
		};
	}, [attempt]);

	const retry = () => {
		setError(null);
		setAttempt((count) => count + 1);
	};

	const putTile = (tile: DashboardTile) =>
		setDashboard(
			(prev) =>
				prev && { ...prev, tiles: prev.tiles.map((t) => (t.id === tile.id ? tile : t)) },
		);

	const dropTile = (id: string) =>
		setDashboard((prev) => prev && { ...prev, tiles: prev.tiles.filter((t) => t.id !== id) });

	/** Runs one tile's query; resolves to the tile as it is now, or why it could not be asked. */
	const refresh = async (id: string): Promise<{ tile: DashboardTile } | { failure: string }> => {
		setRefreshing((prev) => new Set(prev).add(id));
		const res = await dashboardApi.refreshTile(id);
		setRefreshing((prev) => {
			const next = new Set(prev);
			next.delete(id);
			return next;
		});
		if (res.error) return { failure: res.message ?? 'The refresh failed' };
		putTile(res.data);
		return { tile: res.data };
	};

	const refreshOne = async (tile: DashboardTile) => {
		const outcome = await refresh(tile.id);
		if ('failure' in outcome) {
			notify.error('Could not refresh the tile', outcome.failure);
		} else if (outcome.tile.refresh_error) {
			notify.error('The tile is not current', outcome.tile.refresh_error.message);
		} else {
			notify.success('Tile refreshed', outcome.tile.title);
		}
	};

	const refreshAll = async () => {
		if (dashboard == null) return;
		setRefreshingAll(true);
		const waiting = dashboard.tiles.map((tile) => tile.id);
		let current = 0;
		let stale = 0;
		// As many at a time as the app runs: more would only wait for their turn there.
		const worker = async () => {
			for (let id = waiting.shift(); id != null; id = waiting.shift()) {
				const outcome = await refresh(id);
				if ('tile' in outcome && outcome.tile.refresh_error == null) current += 1;
				else stale += 1;
			}
		};
		const workers = Math.max(1, Math.min(dashboard.limits.refreshes, waiting.length));
		await Promise.all(Array.from({ length: workers }, worker));
		setRefreshingAll(false);
		if (stale === 0) {
			notify.success('Dashboard refreshed', `${current} of ${current} tiles are current`);
		} else {
			notify.error(
				'Some tiles are not current',
				`${current} of ${current + stale} tiles were refreshed`,
			);
		}
	};

	const rename = async (tile: DashboardTile, title: string) => {
		const res = await dashboardApi.renameTile(tile.id, title);
		if (res.error) {
			notify.error('Could not rename the tile', res.message);
			return;
		}
		// A rename answers without the result, which the tile goes on showing.
		setDashboard(
			(prev) =>
				prev && {
					...prev,
					tiles: prev.tiles.map((t) =>
						t.id === tile.id ? { ...t, title: res.data.title } : t,
					),
				},
		);
		notify.success('Tile renamed', res.data.title);
	};

	const remove = async (tile: DashboardTile) => {
		const res = await dashboardApi.removeTile(tile.id);
		if (res.error) {
			notify.error('Could not remove the tile', res.message);
			return;
		}
		dropTile(tile.id);
		notify.success('Tile removed', tile.title);
	};

	const tiles = dashboard?.tiles ?? [];
	const busy = refreshingAll || refreshing.size > 0;

	return (
		<div className="flex h-full w-full flex-col bg-background">
			<PageHeader
				title="Dashboard"
				icon={IconName.Dashboard}
				description="Answers from the chat, kept as tiles for every member who may chat and refreshed from the semantic layer."
				actions={
					tiles.length > 0 && dashboard != null ? (
						<>
							<span className="text-xs text-muted-foreground">
								{tiles.length} of {dashboard.limits.tiles} tiles
							</span>
							<Button
								theme={ButtonTheme.Secondary}
								size={Size.REGULAR}
								onClick={() => void refreshAll()}
								loading={refreshingAll}
								disabled={busy}
							>
								{!refreshingAll && <Icon name={IconName.Refresh} />}
								Refresh all
							</Button>
						</>
					) : undefined
				}
			/>

			<div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
				{dashboard == null && error == null && (
					<div className={GRID_CLASS} role="status" aria-label="Loading the dashboard">
						<SkeletonCard rows={5} />
						<SkeletonCard rows={5} />
					</div>
				)}

				{error != null && (
					<EmptyState
						variant={EmptyStateVariant.Borderless}
						icon={IconName.Warning}
						title="Could not load the dashboard"
						description={error}
						action={{
							label: 'Retry',
							onClick: retry,
							theme: ButtonTheme.Secondary,
						}}
					/>
				)}

				{dashboard != null && error == null && tiles.length === 0 && (
					<EmptyState
						variant={EmptyStateVariant.Dashed}
						icon={IconName.Dashboard}
						title="No tiles yet"
						description="Ask a question in the chat. When its answer has a chart or a table, choose Add to dashboard under it, and it is kept here for every member who may chat."
						action={{
							label: 'Open the chat',
							icon: IconName.ChatBubble,
							onClick: () => navigate('/chat'),
						}}
					/>
				)}

				{error == null && tiles.length > 0 && (
					<div className={GRID_CLASS}>
						{tiles.map((tile) => (
							<TileCard
								key={tile.id}
								tile={tile}
								refreshing={refreshing.has(tile.id)}
								onRefresh={() => void refreshOne(tile)}
								onOpenQuery={() => setQueryOf(tile.id)}
								onRename={(title) => void rename(tile, title)}
								onRemove={() => void remove(tile)}
							/>
						))}
					</div>
				)}
			</div>

			<TileQueryModal
				tile={tiles.find((tile) => tile.id === queryOf) ?? null}
				onClose={() => setQueryOf(null)}
			/>
		</div>
	);
};
