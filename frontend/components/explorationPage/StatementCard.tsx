// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from 'react';

import { Button } from '@/common/Button';
import { Icon, IconName } from '@/common/icons';
import { Text } from '@/common/Text';
import { DocumentItemView } from '@/components/documents/DocumentItemView';
import { ReviewStateChip } from '@/components/documents/ReviewStateChip';
import { ButtonTheme, Size } from '@/enums/button';
import type { ReviewState } from '@/enums/documents';
import { TextVariant } from '@/enums/text';
import type { DocumentItem } from '@/types/documents';

/** The card's place: over the canvas, or beside a view's own content. */
export const CANVAS_CARD_CLASS = 'absolute right-4 top-20 bottom-28 z-20 w-[380px]';
export const PANEL_CARD_CLASS = 'h-full w-[380px] shrink-0';

type StatementCardProps = {
	kindLabel: string;
	icon: IconName;
	title: string;
	/** The node's own state, when a document made it. */
	state?: ReviewState | null;
	/** A definition, a statement, or a document's path. */
	text?: string | null;
	/** What documents state of it, each with its citation. */
	items: DocumentItem[];
	/** The id of the node's own statement, shown without repeating its title. */
	ownId?: string;
	canDecide: boolean;
	onDecided: (item: DocumentItem) => void;
	onClose: () => void;
	className?: string;
	children?: ReactNode;
};

type StatementListProps = {
	items: DocumentItem[];
	ownId?: string;
	canDecide: boolean;
	onDecided: (item: DocumentItem) => void;
};

/** Statements of documents, each with its quote, file, state and an owner's decision. */
export const StatementList = ({ items, ownId, canDecide, onDecided }: StatementListProps) =>
	items.length === 0 ? null : (
		<ul aria-label="Statements" className="space-y-3">
			{items.map((item) => (
				<li key={`${item.kind}-${item.id}`} className="rounded-lg border border-border p-3">
					<DocumentItemView
						item={item}
						canDecide={canDecide}
						onDecided={onDecided}
						untitled={item.id === ownId}
					/>
				</li>
			))}
		</ul>
	);

/**
 * What a node or a stated relationship of the documents is: its definition
 * or statement, the quote and document of each statement with the link that
 * opens the file, its state, and certify or reject for an owner.
 */
export const StatementCard = ({
	kindLabel,
	icon,
	title,
	state,
	text,
	items,
	ownId,
	canDecide,
	onDecided,
	onClose,
	className = CANVAS_CARD_CLASS,
	children,
}: StatementCardProps) => (
	<section
		aria-label={`${kindLabel} ${title}`}
		className={`flex flex-col overflow-hidden rounded-lg border border-border bg-card shadow-xl ${className}`}
	>
		<header className="flex shrink-0 items-center justify-between border-b border-border px-4 py-2.5">
			<p className="text-xs font-semibold text-foreground">
				Showing info on this {kindLabel}
			</p>
			<Button
				theme={ButtonTheme.IconNeutral}
				size={Size.SMALL}
				iconOnly
				type="button"
				onClick={onClose}
				aria-label={`Close ${kindLabel.toLowerCase()} details`}
			>
				<Icon name={IconName.Close} className="h-4 w-4" />
			</Button>
		</header>
		<div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
			<div className="flex items-start gap-2">
				<Icon name={icon} className="mt-0.5 h-5 w-5 shrink-0 text-foreground" />
				<div className="min-w-0 flex-1 space-y-1">
					<Text as="h2" text={title} variant={TextVariant.Heading} />
					<div className="flex flex-wrap items-center gap-2">
						<span className="text-xs text-muted-foreground">{kindLabel}</span>
						{state && <ReviewStateChip state={state} />}
					</div>
				</div>
			</div>
			{text && !items.some((item) => item.text === text) && (
				<p className="text-sm text-foreground wrap-anywhere">{text}</p>
			)}
			{children}
			<StatementList
				items={items}
				ownId={ownId}
				canDecide={canDecide}
				onDecided={onDecided}
			/>
		</div>
	</section>
);
