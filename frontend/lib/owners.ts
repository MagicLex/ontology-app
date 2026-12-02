// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { ComposerSectionKind } from '@/enums/datasources';
import type { ComposerOwnerSection } from '@/types/composer-section';
import type { Owner } from '@/types/owners';

/** Section id a save reads the chosen owner from. It is the column name. */
export const OWNER_SECTION_ID = 'owner_id';

// Keyed by the colours a group can be stored with; each is shown as the
// nearest Hopsworks label colour.
const GROUP_COLOR_CLASS: Record<string, string> = {
	'#0ea5e9': 'bg-quartz-label-blue-shade1',
	'#8b5cf6': 'bg-quartz-label-purple',
	'#ec4899': 'bg-quartz-label-red',
	'#f97316': 'bg-quartz-label-orange',
	'#14b8a6': 'bg-quartz-primary',
	'#eab308': 'bg-quartz-label-yellow',
};

/** Tailwind background for a group's stored colour, or a neutral swatch. */
export const groupColorClass = (color: string | null | undefined): string =>
	(color != null && GROUP_COLOR_CLASS[color]) || 'bg-input';

export const filterOwnersByPermission = (owners: Owner[], permission: string): Owner[] =>
	owners.filter((owner) => owner.permissions.includes(permission));

export const findOwner = (
	owners: Owner[],
	ownerId: string | null | undefined,
): Owner | undefined => (ownerId ? owners.find((owner) => owner.id === ownerId) : undefined);

/** Eligible owners, with the current one kept even when they no longer qualify. */
export const ownerChoices = (
	owners: Owner[],
	permission: string,
	currentId?: string | null,
): Owner[] => {
	const eligible = filterOwnersByPermission(owners, permission);
	const current = findOwner(owners, currentId);
	if (current != null && !eligible.some((owner) => owner.id === current.id)) {
		return [current, ...eligible];
	}
	return eligible;
};

/**
 * The owner a save should write.
 *
 * Undefined when the field was not edited. Null clears the owner. A string
 * assigns that user or group.
 */
export const changedOwnerId = (
	edit: unknown,
	current: string | null | undefined,
): string | null | undefined => {
	if (typeof edit !== 'string') return undefined;
	const next = edit.trim();
	if (next === (current ?? '')) return undefined;
	return next === '' ? null : next;
};

/** The owner card a detail page puts next to the object's other fields. */
export const entityOwnerSection = (
	ownerId: string | null | undefined,
	owners: Owner[],
	permission: string,
	editable = true,
	title = 'Owner',
): ComposerOwnerSection => ({
	type: ComposerSectionKind.OWNER,
	id: OWNER_SECTION_ID,
	title,
	ownerId: ownerId ?? null,
	permission,
	options: (editable ? ownerChoices(owners, permission, ownerId) : owners).map((owner) => ({
		id: owner.id,
		name: owner.name,
		kind: owner.kind,
		color: owner.color,
	})),
	editable,
});
