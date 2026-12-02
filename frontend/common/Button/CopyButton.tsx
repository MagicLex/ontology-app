// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useRef, useState, type ButtonHTMLAttributes } from 'react';

import { Icon, IconName } from '@/common/icons';

const COPIED_RESET_MS = 2000;

/**
 * The async Clipboard API is only available in secure contexts and rejects when
 * the document is not focused, so fall back to a throwaway textarea selection.
 */
const copyToClipboard = async (text: string): Promise<boolean> => {
	try {
		await navigator.clipboard.writeText(text);
		return true;
	} catch {
		const textArea = document.createElement('textarea');
		textArea.value = text;
		textArea.style.position = 'fixed'; // prevent scrolling to the bottom
		textArea.style.opacity = '0';
		document.body.appendChild(textArea);
		textArea.select();

		try {
			return document.execCommand('copy');
		} catch {
			return false;
		} finally {
			textArea.remove();
		}
	}
};

export type CopyButtonProps = Omit<
	ButtonHTMLAttributes<HTMLButtonElement>,
	'children' | 'onClick'
> & {
	text: string;
};

export const CopyButton = ({ text, className = '', ...props }: CopyButtonProps) => {
	const [copied, setCopied] = useState(false);
	const resetTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

	useEffect(
		() => () => {
			if (resetTimer.current) clearTimeout(resetTimer.current);
		},
		[],
	);

	const handleCopy = useCallback(() => {
		void copyToClipboard(text).then((succeeded) => {
			if (!succeeded) return;
			setCopied(true);
			if (resetTimer.current) clearTimeout(resetTimer.current);
			resetTimer.current = setTimeout(() => setCopied(false), COPIED_RESET_MS);
		});
	}, [text]);

	// Words as well as the icon, at rest, as the Hopsworks code block has it;
	// "Copied" stays where the click was for two seconds.
	return (
		<button
			{...props}
			type="button"
			onClick={handleCopy}
			aria-label={copied ? 'Copied to clipboard' : 'Copy to clipboard'}
			className={`inline-flex shrink-0 items-center gap-1 rounded-sm text-xs text-muted-foreground transition-colors outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed ${className}`}
		>
			<Icon
				name={copied ? IconName.Check : IconName.Copy}
				className={`size-3.5 ${copied ? 'text-primary' : ''}`}
			/>
			{copied ? 'Copied' : 'Copy'}
		</button>
	);
};
