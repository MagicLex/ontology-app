// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/common/Button';
import { formatDate } from '@/common/date';
import { INPUT_CLASS } from '@/common/fieldClasses';
import { Icon, IconName } from '@/common/icons';
import { ConfirmModal } from '@/common/modal';
import { PopoverMenu } from '@/common/PopoverMenu';
import { Spinner } from '@/common/Spinner';
import { Tab, TabList } from '@/common/Tabs';
import { DynamicTable } from '@/components/chatPage/DynamicTable';
import { ChartBlock, parseChartSpec, parseKpiSpec } from '@/components/ResultChart';
import { ButtonTheme, Size } from '@/enums/button';
import { TabsVariant } from '@/enums/tabs';
import type { ParsedTable } from '@/lib/parseSqlResponse';
import type { DashboardTile, DashboardTileResult } from '@/types/dashboard';

const TIME_FORMAT = 'MMM D, YYYY HH:mm';

type Shown = 'chart' | 'table';

export type TileCardProps = {
	tile: DashboardTile;
	/** The tile's query is running: its result is about to change. */
	refreshing: boolean;
	onRefresh: () => void;
	onOpenQuery: () => void;
	onRename: (title: string) => void;
	onRemove: () => void;
};

const toTable = ({ columns, rows }: DashboardTileResult): ParsedTable => ({
	columns,
	rows: rows.map((row) =>
		Object.fromEntries(
			columns.map((column) => [column, row[column] == null ? '' : String(row[column])]),
		),
	),
});

const rowsText = (result: DashboardTileResult): string => {
	const total = result.semantic_query.rows ?? result.rows.length;
	if (result.semantic_query.cut) {
		return `first ${result.rows.length.toLocaleString()} of ${total.toLocaleString()} rows`;
	}
	return total === 1 ? '1 row' : `${total.toLocaleString()} rows`;
};

const ResultTable = ({ result }: { result: DashboardTileResult }) => {
	const table = useMemo(() => toTable(result), [result]);
	if (table.rows.length === 0) {
		return <p className="text-sm text-muted-foreground">The query returned no rows.</p>;
	}
	if (table.rows.length === 1 && table.columns.length === 1) {
		const [column] = table.columns;
		return (
			<p className="flex flex-wrap items-baseline gap-x-2 text-sm">
				<span className="text-muted-foreground">{column}</span>
				<span className="text-2xl font-semibold text-foreground tabular-nums">
					{table.rows[0][column]}
				</span>
			</p>
		);
	}
	return <DynamicTable table={table} />;
};

const sentence = (message: string) => `${message.replace(/[.\s]+$/, '')}.`;

/** Why the tile shows what it does, above its body. */
const Notice = ({ children }: { children: ReactNode }) => (
	<p
		role="status"
		className="flex items-start gap-2 border-b border-warning/60 bg-warning/10 px-3 py-2 text-xs text-foreground"
	>
		<Icon
			name={IconName.Warning}
			className="mt-0.5 size-3.5 shrink-0 text-warning-foreground"
			aria-hidden
		/>
		<span className="min-w-0 wrap-anywhere">{children}</span>
	</p>
);

/**
 * One tile of the dashboard: a saved answer's chart or table, when it was
 * refreshed, and what can be done with it.
 */
export const TileCard = ({
	tile,
	refreshing,
	onRefresh,
	onOpenQuery,
	onRename,
	onRemove,
}: TileCardProps) => {
	const result = tile.result ?? null;
	// A withheld result is kept, only not shown until it can be checked.
	const kept = result != null || tile.withheld != null;
	const chartRaw = useMemo(
		() => (result?.chart != null ? JSON.stringify(result.chart) : null),
		[result],
	);
	const hasChart = useMemo(
		() => chartRaw != null && (parseChartSpec(chartRaw) ?? parseKpiSpec(chartRaw)) != null,
		[chartRaw],
	);
	const [shown, setShown] = useState<Shown>('chart');
	const [editing, setEditing] = useState(false);
	const [title, setTitle] = useState(tile.title);
	const [confirmRemove, setConfirmRemove] = useState(false);
	const inputRef = useRef<HTMLInputElement>(null);

	useEffect(() => {
		if (editing) inputRef.current?.select();
	}, [editing]);

	const submitTitle = () => {
		const trimmed = title.trim();
		if (trimmed && trimmed !== tile.title) onRename(trimmed);
		setEditing(false);
	};

	return (
		<article
			aria-label={tile.title}
			aria-busy={refreshing || undefined}
			className="flex min-w-0 flex-col rounded-lg border border-border bg-card"
		>
			<header className="flex flex-wrap items-start gap-2 border-b border-border px-3 py-2.5">
				<div className="flex min-w-0 flex-1 basis-48 flex-col gap-0.5">
					{editing ? (
						<form
							onSubmit={(e) => {
								e.preventDefault();
								submitTitle();
							}}
						>
							<input
								ref={inputRef}
								value={title}
								maxLength={200}
								onChange={(e) => setTitle(e.target.value)}
								onBlur={submitTitle}
								onKeyDown={(e) => {
									if (e.key === 'Escape') setEditing(false);
								}}
								className={INPUT_CLASS}
								aria-label="Tile title"
							/>
						</form>
					) : (
						<h2
							className="line-clamp-2 text-sm font-medium wrap-anywhere text-foreground"
							title={tile.title}
						>
							{tile.title}
						</h2>
					)}
					<p className="flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
						{refreshing ? (
							<>
								<Spinner className="size-3" />
								Refreshing
							</>
						) : result ? (
							<>
								<span>
									Refreshed{' '}
									<time dateTime={result.refreshed_at}>
										{formatDate(result.refreshed_at, TIME_FORMAT)}
									</time>
								</span>
								{result.build != null && <span>· build {result.build}</span>}
								<span>· {rowsText(result)}</span>
							</>
						) : tile.withheld != null ? (
							'Result not shown'
						) : (
							'No result kept'
						)}
					</p>
				</div>
				<div className="flex shrink-0 items-center gap-1.5">
					{hasChart && (
						<TabList label={`Show ${tile.title} as`} variant={TabsVariant.Segmented}>
							<Tab
								variant={TabsVariant.Segmented}
								selected={shown === 'chart'}
								onClick={() => setShown('chart')}
							>
								Chart
							</Tab>
							<Tab
								variant={TabsVariant.Segmented}
								selected={shown === 'table'}
								onClick={() => setShown('table')}
							>
								Table
							</Tab>
						</TabList>
					)}
					<PopoverMenu
						items={[
							{
								label: 'Refresh',
								icon: <Icon name={IconName.Refresh} />,
								onClick: onRefresh,
								disabled: refreshing,
							},
							{
								label: 'Open query',
								icon: <Icon name={IconName.Connection} />,
								onClick: onOpenQuery,
							},
							{
								label: 'Rename',
								icon: <Icon name={IconName.Pencil} />,
								onClick: () => {
									setTitle(tile.title);
									setEditing(true);
								},
							},
							{
								label: 'Remove',
								icon: <Icon name={IconName.Trash} />,
								onClick: () => setConfirmRemove(true),
								danger: true,
							},
						]}
						trigger={({ toggle }) => (
							<Button
								theme={ButtonTheme.IconNeutral}
								size={Size.SMALL}
								iconOnly
								onClick={toggle}
								aria-label={`Actions for ${tile.title}`}
							>
								<Icon name={IconName.DotsVertical} />
							</Button>
						)}
					/>
				</div>
			</header>

			{tile.withheld != null && (
				<Notice>
					<span className="font-medium">Not shown.</span> {sentence(tile.withheld)}
				</Notice>
			)}

			{tile.refresh_error && (
				<Notice>
					<span className="font-medium">{kept ? 'Not current.' : 'No result.'}</span>{' '}
					{sentence(tile.refresh_error.message)}
					{kept && (
						<>
							{' '}
							The refresh of{' '}
							<time dateTime={tile.refresh_error.at}>
								{formatDate(tile.refresh_error.at, TIME_FORMAT)}
							</time>{' '}
							left the result as it was.
						</>
					)}
				</Notice>
			)}

			<div className={`min-w-0 flex-1 p-3 ${refreshing ? 'opacity-60' : ''}`}>
				{result == null ? (
					<div className="flex flex-col items-start gap-2 text-sm text-muted-foreground">
						<p>
							{tile.withheld != null
								? 'The result is shown again once it can be checked.'
								: tile.refresh_error != null
									? 'This tile shows nothing until a refresh of its query succeeds.'
									: 'No result is kept for this tile. Refresh it to run its query.'}
						</p>
						<Button
							theme={ButtonTheme.Secondary}
							size={Size.SMALL}
							onClick={onRefresh}
							disabled={refreshing}
						>
							<Icon name={IconName.Refresh} />
							Refresh
						</Button>
					</div>
				) : hasChart && shown === 'chart' && chartRaw != null ? (
					<ChartBlock raw={chartRaw} dataToggle={false} />
				) : (
					<ResultTable result={result} />
				)}
			</div>

			<ConfirmModal
				open={confirmRemove}
				title="Remove tile"
				confirmLabel="Remove"
				message={
					<>
						This removes{' '}
						<span className="font-medium text-foreground">{tile.title}</span> from the
						dashboard for every member. The conversation it came from is kept.
					</>
				}
				onConfirm={() => {
					setConfirmRemove(false);
					onRemove();
				}}
				onCancel={() => setConfirmRemove(false)}
			/>
		</article>
	);
};
