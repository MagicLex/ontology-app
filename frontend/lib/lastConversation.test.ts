// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, describe, expect, it } from 'vitest';

import type { ConversationSummary } from '@/api/conversations';
import {
	chooseConversation,
	NEW_CHAT,
	REOPEN_WITHIN_MS,
	rememberConversation,
	rememberedConversation,
} from './lastConversation';

const NOW = Date.parse('2026-12-02T20:00:00Z');

const at = (id: string, hoursAgo: number): ConversationSummary => {
	const when = new Date(NOW - hoursAgo * 3_600_000).toISOString();
	return { id, title: id, created_at: when, updated_at: when };
};

afterEach(() => localStorage.clear());

describe('chooseConversation', () => {
	it('reopens the remembered conversation, however old', () => {
		expect(chooseConversation('march', [at('march', 30), at('april', 1)], NOW)).toBe('march');
	});

	it('takes the newest recent one when the remembered one is gone or none is remembered', () => {
		const list = [at('older', 5), at('newest', 1), at('stale', 13)];
		expect(chooseConversation('deleted', list, NOW)).toBe('newest');
		expect(chooseConversation(null, list, NOW)).toBe('newest');
	});

	it('opens a new chat after New chat, or when nothing is recent', () => {
		expect(chooseConversation(NEW_CHAT, [at('newest', 1)], NOW)).toBeNull();
		expect(
			chooseConversation(null, [at('stale', REOPEN_WITHIN_MS / 3_600_000 + 1)], NOW),
		).toBeNull();
		expect(chooseConversation(null, [], NOW)).toBeNull();
	});
});

describe('rememberConversation', () => {
	it('keeps one conversation per member', () => {
		rememberConversation('owner', 'march');
		rememberConversation('scientist', 'april');
		expect(rememberedConversation('owner')).toBe('march');
		expect(rememberedConversation('scientist')).toBe('april');
		expect(rememberedConversation('observer')).toBeNull();
	});
});
