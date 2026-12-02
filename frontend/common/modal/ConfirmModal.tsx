// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, type ReactNode } from 'react';
import { Button } from '@/common/Button';
import { Size, ButtonTheme } from '@/enums/button';
import { Modal, ModalBody, ModalFooter, ModalTitle } from './Modal';

type Tone = 'danger' | 'default';

export type ConfirmModalProps = {
	open: boolean;
	title: string;
	message: ReactNode;
	confirmLabel?: string;
	cancelLabel?: string;
	onConfirm: () => void | Promise<void>;
	onCancel: () => void;
	confirming?: boolean;
	error?: string | null;
	tone?: Tone;
	className?: string;
};

export const ConfirmModal = ({
	open,
	title,
	message,
	confirmLabel = 'Delete',
	cancelLabel = 'Cancel',
	onConfirm,
	onCancel,
	confirming = false,
	error = null,
	tone = 'danger',
	className = 'w-full max-w-sm',
}: ConfirmModalProps) => {
	const cancelRef = useRef<HTMLButtonElement>(null);

	useEffect(() => {
		if (open) cancelRef.current?.focus();
	}, [open]);

	const destructive = tone === 'danger';
	return (
		<Modal open={open} onClose={onCancel} className={className}>
			<ModalTitle destructive={destructive}>{title}</ModalTitle>
			<ModalBody>
				<div className="wrap-anywhere text-muted-foreground">{message}</div>
				{error != null && (
					<p
						role="alert"
						className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-destructive-foreground"
					>
						{error}
					</p>
				)}
			</ModalBody>
			<ModalFooter destructive={destructive}>
				<Button
					ref={cancelRef}
					onClick={onCancel}
					disabled={confirming}
					theme={ButtonTheme.Secondary}
					size={Size.REGULAR}
				>
					{cancelLabel}
				</Button>
				<Button
					onClick={() => {
						void onConfirm();
					}}
					loading={confirming}
					theme={destructive ? ButtonTheme.Danger : ButtonTheme.Primary}
					size={Size.REGULAR}
				>
					{confirmLabel}
				</Button>
			</ModalFooter>
		</Modal>
	);
};
