// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from 'react';
import { Button } from '@/common/Button';
import { Size, ButtonTheme } from '@/enums/button';
import { Modal, ModalBody, ModalFooter, ModalTitle } from './Modal';

export type ModalCreateNewItemProps = {
	open: boolean;
	onClose: () => void;
	title: string;
	submitLabel: string;
	onSubmit: () => void | Promise<void>;
	canSubmit: boolean;
	children: ReactNode;
	className?: string;
};

export const ModalCreateNewItem = ({
	open,
	onClose,
	title,
	submitLabel,
	onSubmit,
	canSubmit,
	children,
	className = 'w-full max-w-2xl',
}: ModalCreateNewItemProps) => (
	<Modal open={open} onClose={onClose} className={className}>
		<ModalTitle>{title}</ModalTitle>
		<ModalBody>{children}</ModalBody>
		<ModalFooter>
			<Button onClick={onClose} theme={ButtonTheme.Secondary} size={Size.REGULAR}>
				Cancel
			</Button>
			<Button
				onClick={() => {
					void onSubmit();
				}}
				disabled={!canSubmit}
				theme={ButtonTheme.Primary}
				size={Size.REGULAR}
			>
				{submitLabel}
			</Button>
		</ModalFooter>
	</Modal>
);
