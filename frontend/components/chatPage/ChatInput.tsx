// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import {
	useCallback,
	useRef,
	useState,
	type KeyboardEvent,
	type FormEvent,
	type MouseEvent,
} from 'react';
import { Button } from '@/common/Button';
import { Size, ButtonTheme } from '@/enums/button';
import { Icon, IconName } from '@/common/icons';

type ChatInputProps = {
	/** Resolves false when the question was refused, so the text can be restored. */
	onSend: (text: string) => Promise<boolean>;
	onStop: () => void;
	isLoading: boolean;
};

export const ChatInput = ({ onSend, onStop, isLoading }: ChatInputProps) => {
	const textareaRef = useRef<HTMLTextAreaElement>(null);
	// Track whether the textarea currently has any non-whitespace text so the
	// Send button can be disabled/greyed-out when there's nothing to send.
	// We intentionally keep the textarea uncontrolled (perf + caret behaviour)
	// and only mirror the empty/non-empty flag into React state.
	const [hasText, setHasText] = useState(false);

	const resetHeight = () => {
		const el = textareaRef.current;
		if (!el) return;
		el.style.height = 'auto';
		el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
	};

	const handleInput = useCallback((e: FormEvent<HTMLTextAreaElement>) => {
		resetHeight();
		setHasText(e.currentTarget.value.trim().length > 0);
	}, []);

	const handleSubmit = useCallback(
		async (e?: FormEvent) => {
			e?.preventDefault();
			const el = textareaRef.current;
			if (!el) return;
			const text = el.value.trim();
			if (!text || isLoading) return;

			// Clear straight away so sending feels immediate, then put the text
			// back if the backend refused it — a rejected question is never added
			// to the transcript, so discarding it would lose it entirely.
			el.value = '';
			el.style.height = 'auto';
			setHasText(false);

			const accepted = await onSend(text);
			if (accepted) return;

			const target = textareaRef.current;
			if (!target || target.value.trim()) return;
			target.value = text;
			resetHeight();
			setHasText(true);
		},
		[onSend, isLoading],
	);

	const handleKeyDown = useCallback(
		(e: KeyboardEvent<HTMLTextAreaElement>) => {
			if (e.key === 'Enter' && !e.shiftKey) {
				e.preventDefault();
				handleSubmit();
			}
		},
		[handleSubmit],
	);

	const handleStop = useCallback(
		(e: MouseEvent<HTMLButtonElement>) => {
			e.preventDefault();
			onStop();
		},
		[onStop],
	);

	// The factory chat's composer: one rounded box, the text above, the
	// controls below it, Send turning into Stop while the agent answers.
	return (
		<div className="shrink-0 px-4 pb-4">
			<form
				onSubmit={handleSubmit}
				className="mx-auto flex w-full max-w-3xl flex-col rounded-2xl border border-border bg-card p-2 transition-colors focus-within:border-primary"
			>
				<textarea
					ref={textareaRef}
					rows={2}
					aria-label="Question"
					placeholder={
						isLoading
							? 'The agent is answering. Stop it, or wait to ask the next question.'
							: 'Ask about your data or your documents'
					}
					onInput={handleInput}
					onKeyDown={handleKeyDown}
					className="min-h-12 w-full resize-none bg-transparent px-2 py-1.5 text-sm text-foreground outline-none placeholder:text-muted-foreground"
				/>
				<div className="flex items-center justify-between gap-2 pt-1">
					<span className="hidden pl-2 text-xs text-muted-foreground sm:inline">
						{isLoading ? 'Answering' : 'Enter to send, Shift+Enter for a new line'}
					</span>
					<span className="ml-auto flex items-center gap-1">
						{isLoading ? (
							<Button
								key="stop"
								theme={ButtonTheme.Secondary}
								size={Size.SMALL}
								iconOnly
								rounded
								type="button"
								onClick={handleStop}
								aria-label="Stop generation"
							>
								<Icon name={IconName.Stop} className="size-3.5 fill-current" />
							</Button>
						) : (
							<Button
								key="send"
								theme={ButtonTheme.Primary}
								size={Size.SMALL}
								iconOnly
								rounded
								type="submit"
								disabled={!hasText}
								aria-label="Send message"
							>
								<Icon name={IconName.Send} className="size-4" />
							</Button>
						)}
					</span>
				</div>
			</form>
		</div>
	);
};
