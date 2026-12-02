// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

/**
 * Which conversation the Chat page opens when no link names one: the one the
 * member was last in, remembered per member in this browser.
 */

import type { ConversationSummary } from '@/api/conversations';

const KEY_PREFIX = 'ontology.chat.last.';

/** Remembered after **New chat**: the page opens on an empty conversation. */
export const NEW_CHAT = 'new';

/** How recent a conversation must be to reopen one nothing was remembered for. */
export const REOPEN_WITHIN_MS = 12 * 60 * 60 * 1000;

const keyOf = (member: string) => `${KEY_PREFIX}${member}`;

/** ``id`` as the conversation ``member`` is in, or {@link NEW_CHAT}. */
export const rememberConversation = (member: string, id: string): void => {
	try {
		window.localStorage.setItem(keyOf(member), id);
	} catch {
		// Storage can be blocked; the page then opens as without a memory.
	}
};

export const rememberedConversation = (member: string): string | null => {
	try {
		return window.localStorage.getItem(keyOf(member));
	} catch {
		return null;
	}
};

/**
 * The conversation to open: the remembered one while it still exists, else
 * the newest one updated within {@link REOPEN_WITHIN_MS} of ``now``, else
 * ``null`` for a new one. {@link NEW_CHAT} remembered gives ``null``.
 */
export const chooseConversation = (
	remembered: string | null,
	conversations: readonly ConversationSummary[],
	now: number,
): string | null => {
	if (remembered === NEW_CHAT) return null;
	if (remembered != null && conversations.some((c) => c.id === remembered)) return remembered;
	let newest: { id: string; at: number } | null = null;
	for (const conversation of conversations) {
		const at = Date.parse(conversation.updated_at || conversation.created_at);
		if (Number.isNaN(at) || now - at > REOPEN_WITHIN_MS) continue;
		if (newest == null || at > newest.at) newest = { id: conversation.id, at };
	}
	return newest?.id ?? null;
};
