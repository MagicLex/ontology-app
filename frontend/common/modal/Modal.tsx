// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

import { Button } from '@/common/Button';
import { Icon, IconName } from '@/common/icons';
import { ButtonTheme, Size } from '@/enums/button';

type ModalProps = {
	open: boolean;
	onClose: () => void;
	children: ReactNode;
	className?: string;
	overlayClassName?: string;
	align?: 'center' | 'top';
};

export const Modal = ({
	open,
	onClose,
	children,
	className = '',
	overlayClassName,
	align = 'center',
}: ModalProps) => {
	useEffect(() => {
		if (!open) return;
		const prev = document.body.style.overflow;
		document.body.style.overflow = 'hidden';
		return () => {
			document.body.style.overflow = prev;
		};
	}, [open]);

	useEffect(() => {
		if (!open) return;
		const handleKey = (e: KeyboardEvent) => {
			if (e.key === 'Escape') onClose();
		};
		document.addEventListener('keydown', handleKey);
		return () => document.removeEventListener('keydown', handleKey);
	}, [open, onClose]);

	if (!open) return null;

	return createPortal(
		<div
			className={`fixed inset-0 z-50 flex justify-center ${
				align === 'top' ? 'items-start' : 'items-center'
			} ${overlayClassName ?? (align === 'top' ? 'p-4 pt-16' : 'p-4')}`}
		>
			<div
				className="absolute inset-0 bg-black/10 transition-opacity supports-backdrop-filter:backdrop-blur-xs"
				onClick={onClose}
				aria-hidden
			/>
			<div
				className={`relative flex max-h-[calc(100dvh-4rem)] flex-col overflow-y-auto rounded-xl border border-border bg-background text-sm text-foreground ${className}`}
				role="dialog"
				aria-modal="true"
			>
				{children}
			</div>
		</div>,
		document.body,
	);
};

/**
 * The dialog's title row, edge to edge with its line below, as Hopsworks
 * dialogs have it. `onClose` adds the X, for a dialog without a Cancel.
 */
export const ModalTitle = ({
	children,
	description,
	onClose,
	destructive = false,
}: {
	children: ReactNode;
	description?: ReactNode;
	onClose?: () => void;
	destructive?: boolean;
}) => (
	<div
		className={`flex items-start gap-3 border-b px-4 pt-4 pb-3 ${
			destructive ? 'border-destructive' : 'border-border'
		}`}
	>
		<div className="flex min-w-0 flex-1 flex-col gap-1">
			<h2
				className={`text-base leading-snug font-medium wrap-anywhere ${
					destructive ? 'text-destructive-foreground' : 'text-foreground'
				}`}
			>
				{children}
			</h2>
			{description != null && (
				<div className="text-sm wrap-anywhere text-muted-foreground">{description}</div>
			)}
		</div>
		{onClose && (
			<Button
				theme={ButtonTheme.IconNeutral}
				size={Size.SMALL}
				iconOnly
				onClick={onClose}
				aria-label="Close"
			>
				<Icon name={IconName.Close} className="size-4" />
			</Button>
		)}
	</div>
);

export const ModalBody = ({
	children,
	className = '',
}: {
	children: ReactNode;
	className?: string;
}) => <div className={`flex min-h-0 flex-col gap-4 p-4 ${className}`}>{children}</div>;

/** Buttons right-aligned, stacked with the primary on top when narrow. */
export const ModalFooter = ({
	children,
	destructive = false,
}: {
	children: ReactNode;
	destructive?: boolean;
}) => (
	<div
		className={`mt-auto flex flex-col-reverse gap-2 border-t px-4 pt-3 pb-4 sm:flex-row sm:justify-end ${
			destructive ? 'border-destructive' : 'border-border'
		}`}
	>
		{children}
	</div>
);
