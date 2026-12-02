// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { ReviewState } from '@/enums/documents';
import { fileName, itemKindLabel, itemTitle, synonymsText } from '@/lib/documents';
import type { DocumentItem } from '@/types/documents';
import { PassageCitation } from './PassageCitation';
import { ReviewActions } from './ReviewActions';
import { ReviewStateChip } from './ReviewStateChip';

type DocumentItemViewProps = {
	item: DocumentItem;
	/** May certify and reject. */
	canDecide: boolean;
	onDecided: (item: DocumentItem) => void;
	/** Leave out the kind and title line, when the surrounding card already names the item. */
	untitled?: boolean;
};

/** One statement of a document: what it says, its quote and file, its state, and the owner's decision. */
export const DocumentItemView = ({
	item,
	canDecide,
	onDecided,
	untitled = false,
}: DocumentItemViewProps) => {
	const relation = item.source != null && item.target != null;
	const text = item.kind === 'RELATED_TO' ? null : item.text;
	return (
		<div className="space-y-2">
			<div className="flex flex-wrap items-center gap-2">
				{!untitled && (
					<>
						<span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
							{itemKindLabel(item.kind)}
						</span>
						<span className="text-sm font-medium text-foreground">
							{itemTitle(item)}
						</span>
					</>
				)}
				<ReviewStateChip state={item.state} />
				{item.source_lost && (
					<span className="text-[11px] text-muted-foreground">its document is gone</span>
				)}
			</div>
			{text && !relation && <p className="text-sm text-foreground">{text}</p>}
			{item.kind === 'RELATED_TO' && item.text && (
				<p className="text-xs text-muted-foreground">Cardinality: {item.text}</p>
			)}
			{item.synonyms.length > 0 && (
				<p className="text-xs text-muted-foreground">Synonyms: {synonymsText(item)}</p>
			)}
			{item.codes != null && item.codes.length > 0 && (
				<p className="text-xs text-muted-foreground">Codes: {item.codes.join(', ')}</p>
			)}
			{item.citations.map((citation) => (
				<PassageCitation
					key={`${citation.document_id}-${citation.passage_id}`}
					name={fileName(citation.path) || citation.document_id}
					page={citation.page}
					heading={citation.heading}
					sheet={citation.sheet}
					cell_range={citation.cell_range}
					origin={citation.origin}
					quote={citation.quote}
					link={citation.link}
				/>
			))}
			{item.decided_by && (
				<p className="text-[11px] text-muted-foreground">
					{item.state === ReviewState.Certified ? 'Certified' : 'Rejected'} by{' '}
					{item.decided_by}
				</p>
			)}
			{canDecide && <ReviewActions item={item} onDecided={onDecided} />}
		</div>
	);
};
