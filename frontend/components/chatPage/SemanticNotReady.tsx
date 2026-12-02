// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { EmptyState } from '@/common/EmptyState';
import { Icon, IconName } from '@/common/icons';
import { EmptyStateVariant } from '@/enums/emptyState';

// Blocks the chat conversation area when the semantic layer hasn't been
// calculated yet: the agent can't answer questions without it.
export const SemanticNotReady = () => (
	<EmptyState
		variant={EmptyStateVariant.Welcome}
		illustration={<Icon name={IconName.Logo} className="size-8 text-primary" aria-hidden />}
		title="The semantic layer is not ready"
		description="It has not been created yet, so the chat cannot answer questions. A Data owner compiles it under Settings, Semantic compilation."
	/>
);
