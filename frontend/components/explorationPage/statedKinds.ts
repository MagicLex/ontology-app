// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { IconName } from '@/common/icons';
import type { ExplorationStatedNode } from '@/types/exploration';

/** The icon and name of each kind of node documents add to the Semantic layer. */
export const STATED_KIND_INFO: Record<
	ExplorationStatedNode['nodeType'],
	{ icon: IconName; title: string }
> = {
	role: { icon: IconName.User, title: 'Role' },
	system: { icon: IconName.Connection, title: 'System' },
	businessRule: { icon: IconName.Lightning, title: 'Business rule' },
	document: { icon: IconName.Copy, title: 'Document' },
	table: { icon: IconName.Table, title: 'Table' },
	column: { icon: IconName.Column, title: 'Column' },
	schema: { icon: IconName.Schema, title: 'Schema' },
};

/** A document graph node's label as the Semantic layer's node type. */
export const STATED_NODE_TYPE: Record<string, ExplorationStatedNode['nodeType'] | 'term'> = {
	Term: 'term',
	Role: 'role',
	System: 'system',
	BusinessRule: 'businessRule',
	Document: 'document',
	Table: 'table',
	Column: 'column',
	Schema: 'schema',
};
