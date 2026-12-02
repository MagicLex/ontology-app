// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { CopyButton } from '@/common/Button';

export type PropertyRowProps = {
	label: string;
	value: string;
	monospace?: boolean;
	className?: string;
};

/** A labelled value with a Copy button, as a Hopsworks metadata field. */
export const PropertyRow = ({ label, value, monospace = false, className }: PropertyRowProps) => (
	<div className={`flex min-w-0 flex-col gap-1 ${className ?? ''}`}>
		<div className="flex items-center justify-between gap-2">
			<span className="text-xs text-muted-foreground">{label}</span>
			{value !== '' && <CopyButton text={value} />}
		</div>
		<p
			className={`wrap-anywhere text-foreground ${monospace ? 'font-mono text-xs' : 'text-sm'}`}
		>
			{value || '—'}
		</p>
	</div>
);
