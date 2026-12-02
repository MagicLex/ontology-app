// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { createPortal } from 'react-dom';
import { Button } from '@/common/Button';
import { Spinner } from '@/common/Spinner';
import { Size, ButtonTheme } from '@/enums/button';
import { ToastVariant } from '@/enums/toast';

type ToastProps = {
	open: boolean;
	message: string;
	title?: string;
	variant?: ToastVariant;
	onClose: () => void;
};

// The Hopsworks toast: top right, tinted by its kind, a close button of its own.
const iconColorClass: Record<ToastVariant, string> = {
	[ToastVariant.Error]: 'text-quartz-label-red',
	[ToastVariant.Success]: 'text-quartz-label-green',
	[ToastVariant.Info]: 'text-quartz-label-blue',
	[ToastVariant.Loading]: 'text-primary',
};

const surfaceClass: Record<ToastVariant, string> = {
	[ToastVariant.Error]: 'border-quartz-label-red bg-quartz-label-red-shade2',
	[ToastVariant.Success]: 'border-quartz-label-green bg-quartz-label-green-shade2',
	[ToastVariant.Info]: 'border-quartz-label-blue bg-quartz-label-blue-shade2',
	[ToastVariant.Loading]: 'border-border bg-popover',
};

const VariantIcon = ({ variant }: { variant: ToastVariant }) => {
	const className = `size-4 shrink-0 ${iconColorClass[variant]}`;
	const stroke = {
		viewBox: '0 0 24 24',
		fill: 'none',
		stroke: 'currentColor',
		strokeWidth: 2,
		strokeLinecap: 'round' as const,
		strokeLinejoin: 'round' as const,
		'aria-hidden': true,
		className,
	};

	if (variant === ToastVariant.Success) {
		return (
			<svg {...stroke}>
				<circle cx="12" cy="12" r="10" />
				<path d="M8 12l2.5 2.5L16 9" />
			</svg>
		);
	}
	if (variant === ToastVariant.Info) {
		return (
			<svg {...stroke}>
				<circle cx="12" cy="12" r="10" />
				<line x1="12" y1="16" x2="12" y2="12" />
				<line x1="12" y1="8" x2="12.01" y2="8" />
			</svg>
		);
	}
	if (variant === ToastVariant.Loading) {
		return <Spinner className={className} />;
	}
	return (
		<svg {...stroke}>
			<circle cx="12" cy="12" r="10" />
			<line x1="12" y1="8" x2="12" y2="12" />
			<line x1="12" y1="16" x2="12.01" y2="16" />
		</svg>
	);
};

const defaultTitle: Record<ToastVariant, string | undefined> = {
	[ToastVariant.Error]: 'Error',
	[ToastVariant.Success]: undefined,
	[ToastVariant.Info]: undefined,
	[ToastVariant.Loading]: undefined,
};

const capitalizeFirst = (value: string): string =>
	value.length === 0 ? value : value.charAt(0).toUpperCase() + value.slice(1);

export const Toast = ({
	open,
	message,
	title,
	variant = ToastVariant.Error,
	onClose,
}: ToastProps) => {
	if (!open) return null;

	const resolvedTitle = title ?? defaultTitle[variant];

	return createPortal(
		<div
			role="status"
			aria-live="polite"
			className="pointer-events-none fixed top-4 right-4 left-4 z-[100] flex justify-end"
		>
			<div
				className={`pointer-events-auto flex w-full max-w-sm items-start gap-2.5 rounded-lg border px-4 py-3 ${surfaceClass[variant]}`}
			>
				<span className="mt-0.5">
					<VariantIcon variant={variant} />
				</span>
				<span className="flex min-w-0 flex-1 flex-col gap-0.5 text-sm text-foreground">
					{resolvedTitle ? <span className="font-medium">{resolvedTitle}</span> : null}
					{message !== '' && (
						<span className="wrap-anywhere">{capitalizeFirst(message)}</span>
					)}
				</span>
				<span className="-my-1 -mr-2">
					<Button
						theme={ButtonTheme.IconNeutral}
						size={Size.SMALL}
						iconOnly
						type="button"
						onClick={onClose}
						aria-label="Dismiss notification"
					>
						<svg
							viewBox="0 0 24 24"
							fill="none"
							stroke="currentColor"
							strokeWidth={2}
							strokeLinecap="round"
							strokeLinejoin="round"
							className="h-4 w-4"
						>
							<line x1="18" y1="6" x2="6" y2="18" />
							<line x1="6" y1="6" x2="18" y2="18" />
						</svg>
					</Button>
				</span>
			</div>
		</div>,
		document.body,
	);
};
