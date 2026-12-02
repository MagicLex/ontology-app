// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { EDITOR, renderWithMe } from '@/test/renderWithMe';
import { ChatSidebar } from './ChatSidebar';

afterEach(cleanup);

describe('ChatSidebar', () => {
	it('lets a Data scientist delete their own conversation once confirmed', () => {
		const onDelete = vi.fn();
		renderWithMe(
			<ChatSidebar
				conversations={[{ id: 'c1', title: 'Revenue', messages: [], createdAt: 0 }]}
				activeId={null}
				onSelect={vi.fn()}
				onNewChat={vi.fn()}
				onRename={vi.fn()}
				onDelete={onDelete}
				isOpen
				onToggle={vi.fn()}
			/>,
			EDITOR,
		);

		fireEvent.click(screen.getByRole('button', { name: 'Conversation options' }));
		fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
		expect(onDelete).not.toHaveBeenCalled();
		fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));

		expect(onDelete).toHaveBeenCalledWith('c1');
	});
});
