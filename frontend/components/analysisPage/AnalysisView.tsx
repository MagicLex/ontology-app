// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router';

import { Button } from '@/common/Button';
import { EmptyState } from '@/common/EmptyState';
import { Size, ButtonTheme } from '@/enums/button';
import { EmptyStateVariant } from '@/enums/emptyState';
import { Icon, IconName } from '@/common/icons';
import { PageHeader } from '@/common/PageHeader';
import { InfiniteScroll } from '@/common/InfiniteScroll';
import { PopoverMenu } from '@/common/PopoverMenu';
import { SearchInput } from '@/common/SearchInput';
import { SkeletonCard } from '@/common/Skeleton';
import { Text } from '@/common/Text';
import { Toast } from '@/common/Toast';
import { TextVariant } from '@/enums/text';
import { ToastVariant } from '@/enums/toast';
import { AnalysisState } from '@/enums/analysis';
import { analyses } from '@/api/analyses';
import type { CustomAnalysis } from '@/types/analysis';
import { Permission } from '@/enums/auth';
import { useMe } from '@/hooks/useMe';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { DEFAULT_PAGE_SIZE, useInfiniteList } from '@/hooks/useInfiniteList';
import { PUBLICATION_MESSAGE, SuggestionBadge, SuggestionQuery } from './SuggestionDetails';

export type AnalysisViewProps = Record<string, never>;

type Notice = { message: string; variant: ToastVariant };

const SKELETON_CARD_HEIGHT = 184;
const SKELETON_CARD_GAP = 16;
const LOADING_AREA_RESERVED_HEIGHT = 112;
const MAX_LOADING_SKELETON_COUNT = 4;

const getLoadingSkeletonCount = () =>
	Math.max(
		1,
		Math.min(
			MAX_LOADING_SKELETON_COUNT,
			Math.floor(
				(window.innerHeight - LOADING_AREA_RESERVED_HEIGHT + SKELETON_CARD_GAP) /
					(SKELETON_CARD_HEIGHT + SKELETON_CARD_GAP),
			),
		),
	);

export const AnalysisView = () => {
	const canManage = useMe().can(Permission.AnalysisManage);
	const [searchParams] = useSearchParams();
	const focusId = searchParams.get('focus');
	const [searchQuery, setSearchQuery] = useState('');
	const debouncedSearchQuery = useDebouncedValue(searchQuery.trim(), 1000);
	const [hasLoaded, setHasLoaded] = useState(false);
	const [loadingSkeletonCount, setLoadingSkeletonCount] = useState(3);

	const [deciding, setDeciding] = useState<string | null>(null);
	const [notice, setNotice] = useState<Notice | null>(null);

	useEffect(() => {
		const updateLoadingSkeletonCount = () => setLoadingSkeletonCount(getLoadingSkeletonCount());

		updateLoadingSkeletonCount();
		window.addEventListener('resize', updateLoadingSkeletonCount);

		return () => window.removeEventListener('resize', updateLoadingSkeletonCount);
	}, []);

	const fetchAnalysesPage = useCallback(
		async (skip: number, limit: number) => {
			const params = {
				...(debouncedSearchQuery ? { query: debouncedSearchQuery } : {}),
				skip,
				limit,
			};
			const res = await analyses.list(params);
			if (res.error) return { error: res.message ?? 'Failed to load custom analyses' };
			setHasLoaded(true);
			return {
				items: res.data ?? [],
				total: res.total ?? 0,
			};
		},
		[debouncedSearchQuery],
	);

	const {
		items,
		setItems,
		isLoading: loading,
		isLoadingMore,
		error,
		hasMore,
		loadMore,
		reload,
	} = useInfiniteList(fetchAnalysesPage, {
		pageSize: DEFAULT_PAGE_SIZE,
		itemKey: (item) => item.id,
	});

	useEffect(() => {
		// `error` stops this as it stops `InfiniteScroll`'s sentinel: a failed
		// page leaves `hasMore` true and clears `isLoadingMore`, and `loadMore`
		// clears the error before retrying, so without the guard a server that
		// keeps failing is retried in a loop. The Retry control owns that.
		if (focusId == null || loading || isLoadingMore || !hasMore || error != null) return;
		if (items.some((item) => item.id === focusId)) return;
		loadMore();
	}, [focusId, items, loading, isLoadingMore, hasMore, error, loadMore]);

	useEffect(() => {
		if (focusId == null || loading) return;
		document
			.getElementById(`analysis-${focusId}`)
			?.scrollIntoView({ block: 'center', behavior: 'smooth' });
	}, [focusId, items, loading]);

	const handleDecision = async (item: CustomAnalysis, certify: boolean) => {
		setDeciding(item.id);
		const res = certify ? await analyses.certify(item.id) : await analyses.reject(item.id);
		setDeciding(null);
		if (res.error) {
			setNotice({
				message: res.message ?? `Failed to ${certify ? 'certify' : 'reject'} the question`,
				variant: ToastVariant.Error,
			});
			return;
		}
		setNotice({
			message: `${certify ? 'Certified' : 'Rejected'}. ${PUBLICATION_MESSAGE[res.data.publication]}`,
			variant: ToastVariant.Success,
		});
		if (certify) {
			setItems((prev) => prev.map((a) => (a.id === item.id ? res.data.analysis : a)));
		} else {
			// A rejected question leaves the list, which shifts every later row up one.
			reload();
		}
	};

	const menuItems = (a: CustomAnalysis) => {
		const busy = deciding === a.id;
		return [
			...(a.state === AnalysisState.Certified
				? []
				: [
						{
							label: 'Certify',
							icon: <Icon name={IconName.Certification} className="h-3.5 w-3.5" />,
							onClick: () => void handleDecision(a, true),
							disabled: busy,
						},
					]),
			{
				label: 'Reject',
				icon: <Icon name={IconName.Close} className="h-3.5 w-3.5" />,
				onClick: () => void handleDecision(a, false),
				disabled: busy,
			},
		];
	};

	return (
		<div className="flex h-full w-full flex-col bg-background">
			<PageHeader
				title="Analysis"
				icon={IconName.ChartBar}
				description="Questions the semantic layer answers with a saved query, suggested by the ontology and certified by a Data owner."
			/>

			<InfiniteScroll
				className="flex-1 px-6 py-6"
				onLoadMore={loadMore}
				isLoading={isLoadingMore}
				hasMore={hasMore}
				error={items.length > 0 ? error : null}
			>
				{hasLoaded && (
					<SearchInput
						value={searchQuery}
						onChange={setSearchQuery}
						placeholder="Search Custom Analyses…"
						aria-label="Search custom analyses"
						className="mb-6 w-full"
					/>
				)}

				{loading && (
					<div
						className="flex min-h-[calc(100dvh-7rem)] flex-col gap-4"
						role="status"
						aria-label="Loading custom analyses"
					>
						{Array.from({ length: loadingSkeletonCount }).map((_, index) => (
							<SkeletonCard key={index} rows={4} />
						))}
					</div>
				)}

				{!loading && error != null && items.length === 0 && (
					<div className="mx-auto max-w-lg rounded-lg border border-destructive/30 bg-card px-8 py-10 text-center shadow-xl dark:shadow-none">
						<h2 className="text-lg font-semibold tracking-tight text-destructive-foreground">
							Couldn&apos;t load custom analyses
						</h2>
						<pre className="mt-4 max-w-full overflow-x-auto rounded-lg border border-destructive/20 bg-destructive/10 p-3 text-left text-xs text-destructive-foreground/80">
							{error}
						</pre>
						{/* `reload`, not `loadMore`: a failed first page leaves
						    nothing fetched, so `loadMore` sees the list as ended
						    and returns without asking for anything. */}
						<div className="mt-4 flex justify-center">
							<Button
								theme={ButtonTheme.Secondary}
								size={Size.SMALL}
								type="button"
								onClick={reload}
							>
								Retry
							</Button>
						</div>
					</div>
				)}

				{!loading && error == null && items.length === 0 && (
					<EmptyState
						variant={EmptyStateVariant.Borderless}
						title={
							debouncedSearchQuery
								? 'No Custom Analyses Match Your Search'
								: 'No Custom Analyses Suggested Yet'
						}
					/>
				)}

				{!loading && items.length > 0 && (
					<ul className="flex flex-col gap-4">
						{items.map((a) => (
							<li
								key={a.id}
								id={`analysis-${a.id}`}
								className={`rounded-lg border bg-card p-5 shadow-sm ${
									a.id === focusId
										? 'border-primary ring-2 ring-primary/30'
										: 'border-border'
								}`}
							>
								<div className="flex items-start justify-between gap-3">
									<div className="flex min-w-0 flex-1 items-center gap-2">
										<Icon
											name={IconName.ChartBar}
											className="h-4 w-4 shrink-0 text-foreground"
										/>
										<Text
											as="h2"
											text={a.name}
											variant={TextVariant.CardTitle}
											fill
										/>
										<SuggestionBadge state={a.state} />
									</div>
									{canManage && (
										<PopoverMenu
											className="shrink-0"
											items={menuItems(a)}
											trigger={({ toggle }) => (
												<Button
													theme={ButtonTheme.IconNeutral}
													size={Size.SMALL}
													iconOnly
													type="button"
													onClick={toggle}
													aria-label={`Actions for ${a.name}`}
												>
													<Icon
														name={IconName.DotsVertical}
														className="h-4 w-4"
													/>
												</Button>
											)}
										/>
									)}
								</div>
								{a.description != null && a.description.trim() !== '' && (
									<div className="mt-2">
										<Text
											as="p"
											text={a.description}
											lines={3}
											variant={TextVariant.Body}
										/>
									</div>
								)}
								{a.structured_query != null && (
									<SuggestionQuery query={a.structured_query} className="mt-4" />
								)}
							</li>
						))}
					</ul>
				)}
			</InfiniteScroll>

			<Toast
				open={notice != null}
				message={notice?.message ?? ''}
				variant={notice?.variant}
				onClose={() => setNotice(null)}
			/>
		</div>
	);
};
