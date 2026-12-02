// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { requests } from './requests';
import type { ResponseWithError } from './types';
import type { Dashboard, DashboardTile } from '@/types/dashboard';

type TileResponse = ResponseWithError<{ data: DashboardTile }>;

const tilePath = (id: string) => `dashboard/tiles/${encodeURIComponent(id)}`;

/** The system's dashboard, shared by the members who may chat. */
export const dashboardApi = {
	/** Without `results`, the tiles' definitions only: what the chat needs to say which answers are tiles. */
	get: (results = true): Promise<ResponseWithError<{ data: Dashboard }>> =>
		requests.get<{ data: Dashboard }>('dashboard', results ? {} : { results: false }),
	/** Save the answer `messageId` of the caller's conversation as a tile; its query runs once. */
	addTile: (conversationId: string, messageId: string): Promise<TileResponse> =>
		requests.post<{ data: DashboardTile }>('dashboard/tiles', {
			conversation_id: conversationId,
			message_id: messageId,
		}),
	renameTile: (id: string, title: string): Promise<TileResponse> =>
		requests.patch<{ data: DashboardTile }>(tilePath(id), { title }),
	removeTile: (id: string): Promise<ResponseWithError<unknown>> =>
		requests.delete<unknown>(tilePath(id)),
	/** Run the tile's query again; a refusal comes back in the tile's `refresh_error`. */
	refreshTile: (id: string): Promise<TileResponse> =>
		requests.post<{ data: DashboardTile }>(`${tilePath(id)}/refresh`),
};
