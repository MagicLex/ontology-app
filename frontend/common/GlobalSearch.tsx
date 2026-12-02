// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import {
	globalSearchCountsFromResponse,
	globalSearchItemsFromResponse,
	searchApi,
} from '@/api/search';
import { Placeholders } from '@/assets/images/placeholders';
import { EmptyState } from '@/common/EmptyState';
import { searchObjectTypeFromHit } from '@/common/globalSearchMeta';
import { Icon, IconName } from '@/common/icons';
import { GlobalSearchResults, GlobalSearchResultsSkeleton } from '@/common/GlobalSearchResults';
import {
	GlobalSearchTabs,
	GlobalSearchTabsSkeleton,
	isSearchObjectType,
	totalGlobalSearchCount,
} from '@/common/GlobalSearchTabs';
import { Modal } from '@/common/modal';
import { SearchInput } from '@/common/SearchInput';
import {
	GLOBAL_SEARCH_ALL_TAB,
	GLOBAL_SEARCH_LIST_LIMIT,
	GLOBAL_SEARCH_MIN_QUERY_LENGTH,
} from '@/constants/search';
import { Permission } from '@/enums/auth';
import { EmptyStateVariant } from '@/enums/emptyState';
import { TextMatchOption } from '@/enums/search';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useMe } from '@/hooks/useMe';
import type { GlobalSearchItem, GlobalSearchRequest } from '@/types/search';

// Widened past names on both counts, and not yet a choice on screen: the panel
// offers no toggles, so these are what every search here runs with — and what
// every rule saved from one records.
const DEFAULT_SEARCH_FILTERS = { description: true, synonyms: true } as const;

/**
 * The search behind one tab of results.
 *
 * A tab other than All narrows to its own kind; All narrows to none, which is
 * `undefined` rather than every kind listed out.
 */
const globalSearchRequest = (searchTerm: string, tabId: string): GlobalSearchRequest => ({
	search_term: searchTerm,
	text_match_option: TextMatchOption.Contains,
	filters: {
		...DEFAULT_SEARCH_FILTERS,
		objects: tabId !== GLOBAL_SEARCH_ALL_TAB && isSearchObjectType(tabId) ? [tabId] : undefined,
	},
});

type GlobalSearchTabsBarProps = {
	showTabs: boolean;
	showSkeleton: boolean;
	counts: Record<string, number>;
	selected: string;
	onSelect: (tabId: string) => void;
};

const GlobalSearchTabsBar = ({
	showTabs,
	showSkeleton,
	counts,
	selected,
	onSelect,
}: GlobalSearchTabsBarProps) => {
	if (!showTabs && !showSkeleton) return null;

	return (
		<div className="shrink-0 border-b border-border">
			{showTabs ? (
				<GlobalSearchTabs counts={counts} selected={selected} onSelect={onSelect} />
			) : (
				<GlobalSearchTabsSkeleton />
			)}
		</div>
	);
};

const GlobalSearchLimitBanner = () => (
	<p className="shrink-0 px-3 py-2 text-sm text-muted-foreground">
		Viewing top {GLOBAL_SEARCH_LIST_LIMIT} results - Try filtering to get a more accurate search
		results
	</p>
);

type GlobalSearchBodyProps = {
	showSkeleton: boolean;
	items: GlobalSearchItem[];
	query: string;
	showEmpty: boolean;
	error: string | null;
	onRetry: () => void;
	onNavigate: () => void;
};

const GlobalSearchBody = ({
	showSkeleton,
	items,
	query,
	showEmpty,
	error,
	onRetry,
	onNavigate,
}: GlobalSearchBodyProps) => (
	<div className="min-h-0 flex-1 overflow-y-auto" aria-busy={showSkeleton}>
		{showSkeleton ? <GlobalSearchResultsSkeleton /> : null}
		{items.length > 0 ? (
			<GlobalSearchResults
				items={items}
				query={query}
				// Constant, because this dialog offers no filters: it always
				// searches descriptions, so a match in one is always a reason
				// the row is here.
				descriptionSearched={DEFAULT_SEARCH_FILTERS.description}
				onNavigate={onNavigate}
			/>
		) : null}
		{error !== null ? (
			<EmptyState
				variant={EmptyStateVariant.Borderless}
				title="Search Is Unavailable"
				description={error}
				action={{ label: 'Try Again', onClick: onRetry }}
			/>
		) : null}
		{showEmpty ? (
			<EmptyState
				variant={EmptyStateVariant.Borderless}
				illustration={<Placeholders.NoResults />}
				title="No Results Match Your Search"
			/>
		) : null}
	</div>
);

export type GlobalSearchModalProps = {
	open: boolean;
	/** Called after the modal has cleared its query and results. */
	onClose: () => void;
};

/**
 * The search dialog on its own, opened by whoever owns `open`.
 *
 * Split from the top bar's trigger so a page can offer its own entry point
 * without a second search state or a second copy of the trigger.
 *
 * It searches and navigates, and does nothing else with what it finds: rules
 * are built on the Discovery page, over a search whose filters are on screen
 * and part of what gets stored. For a member who may chat it also hands what
 * was typed to the chat, as a question.
 */
export const GlobalSearchModal = ({ open, onClose }: GlobalSearchModalProps) => {
	const navigate = useNavigate();
	const location = useLocation();
	const mayChat = useMe().can(Permission.ChatUse);
	const [query, setQuery] = useState('');
	const [selectedTab, setSelectedTab] = useState(GLOBAL_SEARCH_ALL_TAB);
	const [items, setItems] = useState<GlobalSearchItem[]>([]);
	const [counts, setCounts] = useState<Record<string, number>>({});
	const [resultKey, setResultKey] = useState('');
	const [countsKey, setCountsKey] = useState('');
	const [listError, setListError] = useState<string | null>(null);
	const [attempt, setAttempt] = useState(0);
	const debouncedQuery = useDebouncedValue(query, 1000);
	const trimmedQuery = debouncedQuery.trim();
	const liveQuery = query.trim();
	const searching = open && trimmedQuery.length >= GLOBAL_SEARCH_MIN_QUERY_LENGTH;
	const listKey = `${trimmedQuery}::${selectedTab}`;
	const loading = searching && resultKey !== listKey;
	const queryChanging =
		open && liveQuery.length >= GLOBAL_SEARCH_MIN_QUERY_LENGTH && liveQuery !== trimmedQuery;
	const awaitingSearch = queryChanging || loading;
	const countsReady = searching && countsKey === trimmedQuery;

	useEffect(() => {
		if (!open || trimmedQuery.length < GLOBAL_SEARCH_MIN_QUERY_LENGTH) return;

		const abort = new AbortController();
		void searchApi
			.globalSearch(globalSearchRequest(trimmedQuery, selectedTab), abort)
			.then((response) => {
				if (abort.signal.aborted) return;
				setListError(response.error ? (response.message ?? 'Request failed') : null);
				setItems(globalSearchItemsFromResponse(response));
				setResultKey(`${trimmedQuery}::${selectedTab}`);
			});

		return () => abort.abort();
	}, [open, trimmedQuery, selectedTab, attempt]);

	useEffect(() => {
		if (!open || trimmedQuery.length < GLOBAL_SEARCH_MIN_QUERY_LENGTH) return;

		const abort = new AbortController();
		void searchApi
			.globalSearchCount(
				{
					search_term: trimmedQuery,
					text_match_option: TextMatchOption.Contains,
					filters: DEFAULT_SEARCH_FILTERS,
				},
				abort,
			)
			.then((response) => {
				if (abort.signal.aborted || response.error) return;
				setCounts(globalSearchCountsFromResponse(response));
				setCountsKey(trimmedQuery);
			});

		return () => abort.abort();
	}, [open, trimmedQuery, attempt]);

	const resetResults = () => {
		setItems([]);
		setCounts({});
		setResultKey('');
		setCountsKey('');
		setListError(null);
	};

	// Clearing the keys puts the skeleton back while the refetch is in flight.
	const handleRetry = () => {
		resetResults();
		setAttempt((value) => value + 1);
	};

	// Results are not cleared when the field drops below the minimum length.
	// Nothing needs hiding: `queryActive` already keeps them off screen. And
	// clearing them is what stranded the dialog on its skeleton — deleting the
	// term and typing it again inside the debounce leaves the debounced value
	// unchanged, so no request is sent, while the cleared key still reads as
	// "not answered" for ever.
	const handleQueryChange = (value: string) => {
		setQuery(value);
		setSelectedTab(GLOBAL_SEARCH_ALL_TAB);
	};

	const handleClose = () => {
		setQuery('');
		setSelectedTab(GLOBAL_SEARCH_ALL_TAB);
		resetResults();
		onClose();
	};

	/**
	 * Leave for Discovery, carrying the term across.
	 *
	 * The term as typed rather than the debounced one: the dialog is being left,
	 * so there is nothing left to wait for — a person who presses this mid-word
	 * means the word they typed, not the one the debounce still holds.
	 *
	 * Discovery re-runs it rather than only prefilling the field, and lands on
	 * the same results: its default filters search descriptions and synonyms,
	 * which is what this dialog searches. So the page opens where the dialog
	 * left off and the filters are there to narrow from, which is the whole
	 * reason to walk through this door.
	 *
	 * A term too short to search is dropped instead of sent, since Discovery
	 * would refuse to run it and the field would then hold something the
	 * results do not answer.
	 *
	 * Every press carries a fresh `n`. Without it, pressing this for the term
	 * Discovery is already showing yields the very same URL, so the page sees
	 * no navigation at all and keeps the filters and results of whatever
	 * search was narrowed in the meantime. `n` is never read as a search — it
	 * only makes each hand-over a different URL.
	 */
	const handleAdvancedSearch = () => {
		const term = query.trim();
		handleClose();
		navigate(
			term.length >= GLOBAL_SEARCH_MIN_QUERY_LENGTH
				? `/discovery?q=${encodeURIComponent(term)}&n=${Date.now()}`
				: '/discovery',
		);
	};

	/**
	 * Ask the chat what was typed, in the conversation the Chat page has open
	 * or would reopen. From the Chat page itself the open conversation is kept
	 * in the link, since the page is not left.
	 */
	const handleAsk = () => {
		const text = query.trim();
		if (text === '') return;
		handleClose();
		const params = new URLSearchParams();
		const focus =
			location.pathname === '/chat'
				? new URLSearchParams(location.search).get('focus')
				: null;
		if (focus) params.set('focus', focus);
		params.set('ask', text);
		params.set('n', String(Date.now()));
		navigate(`/chat?${params.toString()}`);
	};

	const queryActive = liveQuery.length >= GLOBAL_SEARCH_MIN_QUERY_LENGTH;
	const searchSettled = searching && !awaitingSearch && queryActive;
	const visibleItems = searchSettled ? items : [];
	const visibleError = searchSettled ? listError : null;
	const showEmpty = searchSettled && visibleError === null && visibleItems.length === 0;
	const showPlaceholder = !queryActive;
	const itemCounts = visibleItems.reduce<Record<string, number>>((acc, item) => {
		const kind = searchObjectTypeFromHit(item);
		acc[kind] = (acc[kind] ?? 0) + 1;
		return acc;
	}, {});
	const tabCounts = countsReady && totalGlobalSearchCount(counts) > 0 ? counts : itemCounts;
	const tabTotal =
		selectedTab === GLOBAL_SEARCH_ALL_TAB
			? totalGlobalSearchCount(tabCounts)
			: (tabCounts[selectedTab] ?? 0);
	const showTabs =
		queryActive && searching && !queryChanging && totalGlobalSearchCount(tabCounts) > 0;
	const showTabSkeleton = queryActive && awaitingSearch && !showTabs;
	const showResultSkeleton = queryActive && awaitingSearch;
	const showLimitBanner =
		visibleItems.length > 0 &&
		(visibleItems.length >= GLOBAL_SEARCH_LIST_LIMIT ||
			(countsReady && tabTotal > GLOBAL_SEARCH_LIST_LIMIT));

	return (
		<Modal
			open={open}
			onClose={handleClose}
			align="top"
			overlayClassName="px-4 pb-4 pt-16"
			className="h-[min(40rem,80vh)] w-full max-w-2xl overflow-hidden"
		>
			<div className="flex shrink-0 items-center gap-2 border-b border-border p-2">
				<div className="min-w-0 flex-1">
					<SearchInput
						value={query}
						onChange={handleQueryChange}
						placeholder="Search terms, analyses, tables and columns"
						aria-label="Search Ontology"
						autoFocus
						className="h-9 w-full"
					/>
				</div>
			</div>
			{mayChat && liveQuery !== '' ? (
				<button
					type="button"
					onClick={handleAsk}
					className="flex shrink-0 cursor-pointer items-center gap-2 border-b border-border px-4 py-2.5 text-left text-sm text-foreground transition-colors outline-none hover:bg-accent focus-visible:bg-accent"
				>
					<Icon
						name={IconName.ChatBubble}
						className="size-4 shrink-0 text-primary-strong"
					/>
					<span className="min-w-0 truncate">
						Ask the chat: <span className="font-medium">{liveQuery}</span>
					</span>
				</button>
			) : null}
			<div className="flex min-h-0 flex-1 flex-col">
				<GlobalSearchTabsBar
					showTabs={showTabs}
					showSkeleton={showTabSkeleton}
					counts={tabCounts}
					selected={selectedTab}
					onSelect={setSelectedTab}
				/>
				{showLimitBanner ? <GlobalSearchLimitBanner /> : null}
				<GlobalSearchBody
					showSkeleton={showResultSkeleton}
					items={visibleItems}
					query={trimmedQuery}
					showEmpty={showEmpty || showPlaceholder}
					error={visibleError}
					onRetry={handleRetry}
					onNavigate={handleClose}
				/>
			</div>
			{/* Outside the scrolling list rather than the last row of it: this is
			    the way on from a search the dialog cannot narrow, and a way on
			    that scrolls off the end of two hundred results is one nobody
			    finds. Shown whether or not anything was typed — Discovery is
			    also where a search starts from its filters rather than from a
			    term. */}
			<button
				type="button"
				onClick={handleAdvancedSearch}
				className="flex shrink-0 cursor-pointer items-center gap-2 border-t border-border px-4 py-2.5 text-sm text-foreground transition-colors outline-none hover:bg-accent focus-visible:bg-accent"
			>
				<Icon name={IconName.Filter} className="size-4 shrink-0 text-muted-foreground" />
				Advanced search on the Discovery page
			</button>
		</Modal>
	);
};

/**
 * The top bar's search, drawn as the Hopsworks header's search field, and
 * the dialog it opens; an icon button where the bar is narrow.
 */
export const GlobalSearch = () => {
	const [open, setOpen] = useState(false);

	return (
		<>
			<button
				type="button"
				onClick={() => setOpen(true)}
				aria-label="Search Ontology"
				className="flex size-8 shrink-0 items-center justify-center gap-2 rounded-md border border-input bg-muted text-sm text-muted-foreground transition-colors outline-none hover:bg-accent focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 md:h-9 md:w-56 md:justify-start md:px-2.5 lg:w-72 dark:bg-input/30 dark:hover:bg-input/50"
			>
				<Icon name={IconName.Search} className="size-4 shrink-0" />
				<span className="hidden truncate md:inline">Search the ontology</span>
			</button>
			<GlobalSearchModal open={open} onClose={() => setOpen(false)} />
		</>
	);
};
