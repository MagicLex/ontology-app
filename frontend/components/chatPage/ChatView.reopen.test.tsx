// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { analyses } from '@/api/analyses';
import { conversationsApi, type ConversationDetail } from '@/api/conversations';
import { dashboardApi } from '@/api/dashboard';
import { semanticCompilationApi } from '@/api/settings';
import { NEW_CHAT, rememberConversation, rememberedConversation } from '@/lib/lastConversation';
import { EDITOR, renderWithMe } from '@/test/renderWithMe';
import { ChatView } from './ChatView';

const sendMessage = vi.fn(async () => true);

// Stable across renders, as the hook's own callbacks are.
const chat = {
	messages: [],
	setMessages: () => {},
	steps: [],
	liveSql: null,
	isLoading: false,
	sendMessage,
	resumeIfRunning: () => {},
	stopGeneration: () => {},
	clearConversation: () => {},
};

vi.mock('@/lib/useChat', () => ({ useChat: () => chat }));

const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();

const summary = (id: string, hours: number) => ({
	id,
	title: id,
	created_at: hoursAgo(hours),
	updated_at: hoursAgo(hours),
});

const Where = () => {
	const { pathname, search } = useLocation();
	return <output data-testid="where">{`${pathname}${search}`}</output>;
};

const page = () => (
	<Routes>
		<Route
			path="*"
			element={
				<>
					<ChatView />
					<Where />
				</>
			}
		/>
	</Routes>
);

const where = () => screen.getByTestId('where').textContent ?? '';

beforeEach(() => {
	sendMessage.mockClear();
	vi.spyOn(conversationsApi, 'list').mockResolvedValue([
		summary('march', 30),
		summary('april', 1),
	]);
	vi.spyOn(conversationsApi, 'get').mockImplementation(
		async (id: string) => ({ ...summary(id, 1), messages: [] }) as ConversationDetail,
	);
	vi.spyOn(conversationsApi, 'create').mockResolvedValue(summary('fresh', 0));
	vi.spyOn(semanticCompilationApi, 'getStatus').mockResolvedValue({ calculated: true } as never);
	vi.spyOn(dashboardApi, 'get').mockResolvedValue({ error: true } as never);
	vi.spyOn(analyses, 'suggestions').mockResolvedValue({ error: true } as never);
});

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
	localStorage.clear();
});

describe('the Chat page opened from the navigation', () => {
	it('reopens the conversation the member was last in', async () => {
		rememberConversation(EDITOR.username, 'march');
		renderWithMe(page(), EDITOR, '/chat');

		await waitFor(() => expect(where()).toBe('/chat?focus=march'));
		await waitFor(() => expect(conversationsApi.get).toHaveBeenCalledWith('march'));
	});

	it('reopens the newest recent conversation when none is remembered', async () => {
		renderWithMe(page(), EDITOR, '/chat');

		await waitFor(() => expect(where()).toBe('/chat?focus=april'));
	});

	it('opens on a new chat after New chat was pressed', async () => {
		rememberConversation(EDITOR.username, NEW_CHAT);
		renderWithMe(page(), EDITOR, '/chat');

		await waitFor(() => expect(conversationsApi.list).toHaveBeenCalled());
		expect(where()).toBe('/chat');
	});

	it('remembers New chat', async () => {
		rememberConversation(EDITOR.username, 'march');
		renderWithMe(page(), EDITOR, '/chat');
		await waitFor(() => expect(where()).toBe('/chat?focus=march'));

		fireEvent.click(screen.getAllByRole('button', { name: /New chat/ })[0]);

		await waitFor(() => expect(where()).toBe('/chat'));
		expect(rememberedConversation(EDITOR.username)).toBe(NEW_CHAT);
	});
});

describe('a question handed over from the search panel', () => {
	it('is sent once, in the reopened conversation, and leaves the link', async () => {
		rememberConversation(EDITOR.username, 'march');
		renderWithMe(page(), EDITOR, '/chat?ask=graph%20this&n=1');

		await waitFor(() => expect(sendMessage).toHaveBeenCalledWith('graph this', 'march'));
		expect(sendMessage).toHaveBeenCalledTimes(1);
		await waitFor(() => expect(where()).toBe('/chat?focus=march'));
	});

	it('starts a conversation when there is none to reopen', async () => {
		vi.spyOn(conversationsApi, 'list').mockResolvedValue([]);
		renderWithMe(page(), EDITOR, '/chat?ask=How%20many%20orders%3F&n=2');

		await waitFor(() => expect(sendMessage).toHaveBeenCalledWith('How many orders?', 'fresh'));
		expect(conversationsApi.create).toHaveBeenCalledTimes(1);
	});
});
