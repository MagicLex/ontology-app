// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/common/Button';
import { Icon, IconName } from '@/common/icons';
import { notify } from '@/common/notifier';
import { Spinner } from '@/common/Spinner';
import { ButtonTheme, Size } from '@/enums/button';
import { useLocation, useNavigate, useSearchParams } from 'react-router';
import { useChat } from '@/lib/useChat';
import { analyses } from '@/api/analyses';
import { dashboardApi } from '@/api/dashboard';
import type { CustomAnalysis } from '@/types/analysis';
import type { ChatMessage, Conversation } from '@/types/chat';
import type { DashboardTile } from '@/types/dashboard';
import {
	conversationsApi,
	toConversation,
	type ConversationSummary,
	type ConversationDetail,
} from '@/api/conversations';
import { semanticCompilationApi } from '@/api/settings';
import { useMe } from '@/hooks/useMe';
import {
	chooseConversation,
	NEW_CHAT,
	rememberConversation,
	rememberedConversation,
} from '@/lib/lastConversation';
import { ChatSidebar } from './ChatSidebar';
import { MessageList } from './MessageList';
import { ChatInput } from './ChatInput';
import { SemanticNotReady } from './SemanticNotReady';
import { StartingQuestions } from './StartingQuestions';

/** The answer to a starting question, from its saved query's rows. */
const savedQueryAnswer = async (question: CustomAnalysis): Promise<ChatMessage> => {
	const res = await analyses.run(question.id);
	const base = { id: `saved-${question.id}-${Date.now()}`, role: 'assistant' as const };
	if (res.error) {
		return {
			...base,
			content: `The semantic layer did not answer: ${res.message ?? 'unknown error'}`,
			timestamp: Date.now(),
		};
	}
	const { saved_query, semantic_project, rows, truncated, sources } = res.data;
	return {
		...base,
		content:
			`Answered by the saved query \`${saved_query}\` of the semantic project ` +
			`\`${semantic_project}\`` +
			(rows.length === 0 ? ', which returned no rows.' : '.') +
			(truncated ? ` Only the first ${rows.length} rows are shown.` : ''),
		sqlResponse: rows.length > 0 ? JSON.stringify(rows) : undefined,
		sources,
		timestamp: Date.now(),
	};
};

export const ChatView = () => {
	const navigate = useNavigate();
	const { pathname } = useLocation();
	const [searchParams] = useSearchParams();
	const rawFocus = searchParams.get('focus');
	const focusId = rawFocus != null && rawFocus.trim() !== '' ? rawFocus.trim() : null;
	// A message of the focused conversation that a dashboard tile links to.
	const focusMessageId = searchParams.get('message');
	// A question the search panel hands over, sent once in the conversation
	// the page opens; `n` makes each hand-over a different URL.
	const askText = searchParams.get('ask')?.trim() || null;
	const askNonce = searchParams.get('n');
	const member = useMe().me?.username ?? null;
	const memberRef = useRef(member);
	memberRef.current = member;

	const [activeConvId, setActiveConvId] = useState<string | null>(focusId);
	const [sidebarOpen, setSidebarOpen] = useState(false);
	const [conversations, setConversations] = useState<Conversation[]>([]);
	const [sidebarLoading, setSidebarLoading] = useState(true);
	const [messageListLoading, setMessageListLoading] = useState<boolean>(focusId != null);
	// null = still checking; false = semantic layer missing (block the chat area).
	const [semanticReady, setSemanticReady] = useState<boolean | null>(null);
	const [runningSavedQuery, setRunningSavedQuery] = useState(false);
	// The answers that are tiles of the dashboard, by their message's id.
	const [tiles, setTiles] = useState<ReadonlySet<string>>(new Set());
	const loadedFocusRef = useRef<string | null>(null);
	// The focused conversation whose messages are on screen.
	const [loadedFocus, setLoadedFocus] = useState<string | null>(null);
	// What the page opened when no link named a conversation: undefined until
	// chosen, null for a new chat.
	const [opened, setOpened] = useState<string | null | undefined>(focusId ?? undefined);
	const askedRef = useRef<string | null>(null);

	const {
		messages,
		setMessages,
		steps,
		liveSql,
		isLoading,
		sendMessage,
		resumeIfRunning,
		stopGeneration,
		clearConversation,
	} = useChat();

	const updateFocusInUrl = useCallback(
		// `keepAsk` keeps a handed-over question in the link until it is sent.
		(id: string | null, keepAsk = false) => {
			const params = new URLSearchParams(searchParams.toString());
			if (id) {
				params.set('focus', id);
			} else {
				params.delete('focus');
			}
			// The message belongs to the conversation the link named.
			if (id !== focusId) params.delete('message');
			if (!keepAsk) {
				params.delete('ask');
				params.delete('n');
			}
			const query = params.toString();
			navigate(query ? `${pathname}?${query}` : pathname, { replace: true });
		},
		[navigate, pathname, searchParams, focusId],
	);

	const refreshConversations = useCallback(async () => {
		try {
			const summaries = await conversationsApi.list();
			setConversations(
				summaries.map((s: ConversationSummary) => ({
					id: s.id,
					title: s.title || 'New conversation',
					messages: [],
					createdAt: new Date(s.created_at).getTime(),
				})),
			);
		} catch {
			// ignore fetch errors
		}
	}, []);

	useEffect(() => {
		setSidebarLoading(true);
		refreshConversations().finally(() => setSidebarLoading(false));

		semanticCompilationApi
			.getStatus()
			.then((res) => setSemanticReady(res.calculated))
			.catch(() => setSemanticReady(false));
	}, [refreshConversations]);

	useEffect(() => {
		let active = true;
		// Without the list an answer only offers to be added; the dashboard
		// refuses one that is a tile already.
		void dashboardApi.get(false).then((res) => {
			if (!active || res.error) return;
			setTiles(
				new Set(
					res.data.tiles.flatMap((tile) =>
						tile.source?.message_id ? [tile.source.message_id] : [],
					),
				),
			);
		});
		return () => {
			active = false;
		};
	}, []);

	const handleTileAdded = useCallback((tile: DashboardTile) => {
		const messageId = tile.source?.message_id;
		if (messageId) setTiles((prev) => new Set(prev).add(messageId));
	}, []);

	useEffect(() => {
		if (!focusId) {
			loadedFocusRef.current = null;
			setMessageListLoading(false);
			return;
		}
		if (loadedFocusRef.current === focusId) return;
		loadedFocusRef.current = focusId;
		clearConversation();

		let active = true;
		setMessageListLoading(true);
		conversationsApi
			.get(focusId)
			.then((detail: ConversationDetail) => {
				// New chat may have replaced the conversation while it loaded.
				if (!active || loadedFocusRef.current !== focusId) return;
				const conv = toConversation(detail);
				setActiveConvId(detail.id);
				setMessages(conv.messages);
				setLoadedFocus(detail.id);
				if (memberRef.current != null) rememberConversation(memberRef.current, detail.id);
				resumeIfRunning(detail.id);
			})
			.catch(() => {
				if (!active) return;
				loadedFocusRef.current = null;
				updateFocusInUrl(null);
			})
			.finally(() => {
				if (active) setMessageListLoading(false);
			});
		return () => {
			active = false;
		};
	}, [focusId, setMessages, resumeIfRunning, clearConversation, updateFocusInUrl]);

	const updateFocusRef = useRef(updateFocusInUrl);
	updateFocusRef.current = updateFocusInUrl;

	// Entered with no conversation named, the page reopens the one the member
	// was last in, as a chat does when its page is left and opened again.
	useEffect(() => {
		if (opened !== undefined || member == null) return;
		if (focusId != null) {
			setOpened(focusId);
			return;
		}
		let active = true;
		const remembered = rememberedConversation(member);
		conversationsApi
			.list()
			.then((summaries) => {
				if (!active) return;
				const id = chooseConversation(remembered, summaries, Date.now());
				setOpened(id);
				if (id != null) updateFocusRef.current(id, true);
			})
			.catch(() => {
				if (active) setOpened(null);
			});
		return () => {
			active = false;
		};
	}, [opened, member, focusId]);

	const handleNewChat = useCallback(async () => {
		if (member != null) rememberConversation(member, NEW_CHAT);
		setOpened(null);
		clearConversation();
		setActiveConvId(null);
		setSidebarOpen(false);
		loadedFocusRef.current = null;
		updateFocusInUrl(null);
		await refreshConversations();
	}, [member, clearConversation, refreshConversations, updateFocusInUrl]);

	const handleSelectConversation = useCallback(
		async (id: string) => {
			if (id === activeConvId) {
				setSidebarOpen(false);
				updateFocusInUrl(id);
				return;
			}

			clearConversation();
			setMessageListLoading(true);
			try {
				const detail: ConversationDetail = await conversationsApi.get(id);
				const conv = toConversation(detail);
				loadedFocusRef.current = id;
				setActiveConvId(id);
				setMessages(conv.messages);
				resumeIfRunning(id);
				setSidebarOpen(false);
				updateFocusInUrl(id);
			} catch {
				// ignore fetch errors
			} finally {
				setMessageListLoading(false);
			}
		},
		[activeConvId, setMessages, resumeIfRunning, clearConversation, updateFocusInUrl],
	);

	const handleRename = useCallback(
		async (id: string, title: string) => {
			try {
				await conversationsApi.rename(id, title);
				notify.success('Conversation renamed', title);
				await refreshConversations();
			} catch {
				notify.error('Could not rename the conversation');
			}
		},
		[refreshConversations],
	);

	const handleDelete = useCallback(
		async (id: string) => {
			try {
				await conversationsApi.delete(id);
				notify.success('Conversation deleted');
				if (activeConvId === id) {
					clearConversation();
					setActiveConvId(null);
					loadedFocusRef.current = null;
					updateFocusInUrl(null);
				}
				await refreshConversations();
			} catch {
				notify.error('Could not delete the conversation');
			}
		},
		[activeConvId, clearConversation, refreshConversations, updateFocusInUrl],
	);

	const handleSend = useCallback(
		async (text: string): Promise<boolean> => {
			let convId = activeConvId;
			if (!convId) {
				try {
					const title = text.slice(0, 50) || 'New conversation';
					const created = await conversationsApi.create(title);
					convId = created.id;
					if (member != null) rememberConversation(member, convId);
					loadedFocusRef.current = convId;
					setActiveConvId(convId);
					updateFocusInUrl(convId);
					refreshConversations();
				} catch {
					return false;
				}
			}
			return sendMessage(text, convId);
		},
		[member, activeConvId, sendMessage, refreshConversations, updateFocusInUrl],
	);

	// After the conversation to open is on screen, so the question joins it.
	useEffect(() => {
		if (askText == null || opened === undefined || semanticReady !== true || isLoading) return;
		// The link names the reopened conversation a render after it is chosen.
		if (opened != null && focusId == null) return;
		if (focusId != null && loadedFocus !== focusId) return;
		const key = `${askText}::${askNonce ?? ''}`;
		if (askedRef.current === key) return;
		askedRef.current = key;
		updateFocusInUrl(focusId);
		void handleSend(askText);
	}, [
		askText,
		askNonce,
		opened,
		semanticReady,
		isLoading,
		focusId,
		loadedFocus,
		updateFocusInUrl,
		handleSend,
	]);

	// Not a chat turn: the transcript shows it, the conversation does not keep it.
	const handlePickQuestion = useCallback(
		async (question: CustomAnalysis) => {
			setMessages((prev) => [
				...prev,
				{
					id: `asked-${question.id}-${Date.now()}`,
					role: 'user',
					content: question.structured_query?.question ?? question.name,
					timestamp: Date.now(),
				},
			]);
			setRunningSavedQuery(true);
			const answer = await savedQueryAnswer(question);
			setRunningSavedQuery(false);
			setMessages((prev) => [...prev, answer]);
		},
		[setMessages],
	);

	return (
		<div className="flex h-full bg-background">
			<ChatSidebar
				conversations={conversations}
				activeId={activeConvId}
				onSelect={handleSelectConversation}
				onNewChat={handleNewChat}
				onRename={handleRename}
				onDelete={handleDelete}
				isOpen={sidebarOpen}
				onToggle={() => setSidebarOpen((o) => !o)}
				sidebarLoading={sidebarLoading}
			/>

			<main className="flex min-w-0 flex-1 flex-col">
				<div className="flex shrink-0 items-center gap-2 border-b border-border px-4 py-2 lg:hidden">
					<Button
						theme={ButtonTheme.Secondary}
						size={Size.SMALL}
						onClick={() => setSidebarOpen(true)}
						aria-expanded={sidebarOpen}
					>
						<Icon name={IconName.ChatBubble} />
						Conversations
					</Button>
					<Button theme={ButtonTheme.Secondary} size={Size.SMALL} onClick={handleNewChat}>
						<Icon name={IconName.Plus} />
						New chat
					</Button>
				</div>
				{semanticReady == null ? (
					<div className="flex flex-1 items-center justify-center">
						<Spinner
							aria-label="Checking semantic layer"
							className="size-6 text-primary"
						/>
					</div>
				) : !semanticReady ? (
					<SemanticNotReady />
				) : (
					<>
						<MessageList
							messages={messages}
							isLoading={isLoading || runningSavedQuery}
							steps={steps}
							liveSql={liveSql}
							messageListLoading={messageListLoading}
							focusMessageId={focusMessageId}
							dashboard={
								activeConvId != null
									? {
											conversationId: activeConvId,
											tiles,
											onAdded: handleTileAdded,
										}
									: undefined
							}
							starter={
								<StartingQuestions
									disabled={isLoading || runningSavedQuery}
									onPick={(question) => void handlePickQuestion(question)}
								/>
							}
						/>

						<ChatInput
							onSend={handleSend}
							onStop={stopGeneration}
							isLoading={isLoading}
						/>
					</>
				)}
			</main>
		</div>
	);
};
