// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { Badge } from '@/common/Badge';
import { BadgeVariant } from '@/enums/badge';
import { ReviewState } from '@/enums/documents';

export const REVIEW_STATE_LABEL: Record<ReviewState, string> = {
	[ReviewState.Extracted]: 'Extracted',
	[ReviewState.Certified]: 'Certified',
	[ReviewState.Rejected]: 'Rejected',
};

const VARIANT: Record<ReviewState, BadgeVariant> = {
	[ReviewState.Certified]: BadgeVariant.Success,
	[ReviewState.Extracted]: BadgeVariant.Secondary,
	[ReviewState.Rejected]: BadgeVariant.Fail,
};

/** The review state of a statement a document made, for everyone to see. */
export const ReviewStateChip = ({ state }: { state: ReviewState }) => (
	<Badge variant={VARIANT[state] ?? BadgeVariant.Secondary}>
		{REVIEW_STATE_LABEL[state] ?? state}
	</Badge>
);
