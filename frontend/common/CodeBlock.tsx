// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { CopyButton } from '@/common/Button';

type CodeBlockProps = {
	code: string;
	/** Shown in the bar above the code, such as "SQL" or a file name. */
	title: string;
	className?: string;
};

/** Code as the Hopsworks code block shows it: a titled, bordered block with a Copy button. */
export const CodeBlock = ({ code, title, className = '' }: CodeBlockProps) => (
	<div className={`min-w-0 rounded-md border border-border bg-muted text-sm ${className}`}>
		<div className="flex items-center justify-between gap-2 border-b border-border px-3 py-1.5">
			<span className="truncate text-xs font-medium text-muted-foreground">{title}</span>
			<CopyButton text={code} />
		</div>
		<pre className="max-h-96 overflow-auto p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap wrap-anywhere text-foreground">
			<code>{code}</code>
		</pre>
	</div>
);
