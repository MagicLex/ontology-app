// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { HTMLAttributes, KeyboardEvent, MouseEvent } from 'react';

export type ToggleProps = Omit<
	HTMLAttributes<HTMLDivElement>,
	'children' | 'className' | 'onChange' | 'onClick' | 'onKeyDown'
> & {
	checked: boolean;
	disabled?: boolean;
	onChange: (checked: boolean) => void;
};

export const Toggle = ({ checked, disabled = false, onChange, ...props }: ToggleProps) => {
	// The toggle is often rendered inside clickable rows and cards, so its own
	// events must never reach the surrounding element.
	const toggle = (event: MouseEvent<HTMLDivElement> | KeyboardEvent<HTMLDivElement>) => {
		event.stopPropagation();
		onChange(!checked);
	};

	const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
		if (event.key !== ' ' && event.key !== 'Enter') return;
		event.preventDefault();
		toggle(event);
	};

	return (
		<div
			{...props}
			role="switch"
			aria-checked={checked}
			aria-disabled={disabled || undefined}
			tabIndex={disabled ? -1 : 0}
			onClick={disabled ? undefined : toggle}
			onKeyDown={disabled ? undefined : handleKeyDown}
			className={`relative inline-flex h-[18.4px] w-8 shrink-0 items-center rounded-full border border-transparent transition-all outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 ${
				disabled ? 'pointer-events-none cursor-default opacity-50' : 'cursor-pointer'
			} ${checked ? 'bg-primary' : 'bg-input dark:bg-input/80'}`}
		>
			<span
				className={`pointer-events-none block size-4 rounded-full transition-transform ${
					checked
						? 'translate-x-[calc(100%-2px)] bg-background dark:bg-primary-foreground'
						: 'translate-x-0 bg-background dark:bg-foreground'
				}`}
			/>
		</div>
	);
};
