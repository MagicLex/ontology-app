// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Icon } from '@/common/icons';
import { tabClass } from '@/common/Tabs';
import {
	SEARCH_TYPE_ICON,
	SEARCH_TYPE_TAB_LABEL,
	SEARCH_TYPE_TAB_ORDER,
} from '@/common/globalSearchMeta';
import { SkeletonBlock } from '@/common/Skeleton';
import { GLOBAL_SEARCH_ALL_TAB } from '@/constants/search';
import { SearchObjectType } from '@/enums/search';
import { SkeletonVariant } from '@/enums/skeleton';

type GlobalSearchTabsProps = {
	counts: Record<string, number>;
	selected: string;
	onSelect: (tabId: string) => void;
};

export const totalGlobalSearchCount = (counts: Record<string, number>): number =>
	Object.values(counts).reduce((sum, value) => sum + value, 0);

const TAB_SKELETON_WIDTHS = ['w-16', 'w-20', 'w-28', 'w-24', 'w-16', 'w-20'] as const;

export const GlobalSearchTabsSkeleton = () => (
	<div className="flex flex-wrap gap-3 px-3 py-1.5" aria-hidden>
		{TAB_SKELETON_WIDTHS.map((width, index) => (
			<SkeletonBlock
				key={`${width}-${index}`}
				variant={SkeletonVariant.RECTANGLE}
				className={`h-8 ${width}`}
			/>
		))}
	</div>
);

export const GlobalSearchTabs = ({ counts, selected, onSelect }: GlobalSearchTabsProps) => {
	const allCount = totalGlobalSearchCount(counts);
	const typeTabs = SEARCH_TYPE_TAB_ORDER.filter((type) => (counts[type] ?? 0) > 0);

	if (allCount === 0) return null;

	return (
		<div
			role="tablist"
			aria-label="Search result types"
			className="flex flex-wrap gap-x-3 gap-y-1 px-3 pt-1 pb-1.5"
		>
			<button
				type="button"
				role="tab"
				aria-selected={selected === GLOBAL_SEARCH_ALL_TAB}
				onClick={() => onSelect(GLOBAL_SEARCH_ALL_TAB)}
				className={tabClass(selected === GLOBAL_SEARCH_ALL_TAB)}
			>
				All
				<span className="text-xs font-normal text-muted-foreground tabular-nums">
					{allCount.toLocaleString()}
				</span>
			</button>
			{typeTabs.map((type) => {
				const isSelected = selected === type;
				return (
					<button
						key={type}
						type="button"
						role="tab"
						aria-selected={isSelected}
						onClick={() => onSelect(type)}
						className={tabClass(isSelected)}
					>
						<Icon name={SEARCH_TYPE_ICON[type]} />
						{SEARCH_TYPE_TAB_LABEL[type]}
						<span className="text-xs font-normal text-muted-foreground tabular-nums">
							{(counts[type] ?? 0).toLocaleString()}
						</span>
					</button>
				);
			})}
		</div>
	);
};

export const isSearchObjectType = (value: string): value is SearchObjectType =>
	(Object.values(SearchObjectType) as string[]).includes(value);
