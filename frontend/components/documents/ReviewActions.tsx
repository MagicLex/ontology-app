// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { useState } from 'react';

import { documentsApi } from '@/api/documents';
import { Button } from '@/common/Button';
import { notify } from '@/common/notifier';
import { ButtonTheme, Size } from '@/enums/button';
import { ReviewState } from '@/enums/documents';
import { itemTitle } from '@/lib/documents';
import type { DocumentItem } from '@/types/documents';

type ReviewActionsProps = {
	item: DocumentItem;
	/** Called with the statement as the backend answered it. */
	onDecided: (item: DocumentItem) => void;
};

/** Certify and reject for a caller who may decide; the backend's refusal is shown as it comes. */
export const ReviewActions = ({ item, onDecided }: ReviewActionsProps) => {
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const title = itemTitle(item);

	const decide = async (call: typeof documentsApi.certify, done: string) => {
		setBusy(true);
		const res = await call(item);
		setBusy(false);
		if (res.error || res.data == null) {
			setError(res.message ?? 'The decision was not saved.');
			return;
		}
		setError(null);
		onDecided(res.data);
		notify.success(done, title);
	};

	return (
		<div className="space-y-1">
			<div className="flex gap-2">
				{item.state !== ReviewState.Certified && (
					<Button
						theme={ButtonTheme.Soft}
						size={Size.SMALL}
						type="button"
						disabled={busy}
						aria-label={`Certify ${title}`}
						onClick={() => decide(documentsApi.certify, 'Certified')}
					>
						Certify
					</Button>
				)}
				{item.state !== ReviewState.Rejected && (
					<Button
						theme={ButtonTheme.DangerSubtle}
						size={Size.SMALL}
						type="button"
						disabled={busy}
						aria-label={`Reject ${title}`}
						onClick={() => decide(documentsApi.reject, 'Rejected')}
					>
						Reject
					</Button>
				)}
			</div>
			{error && (
				<p role="alert" className="text-xs text-destructive-foreground">
					{error}
				</p>
			)}
		</div>
	);
};
