// SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { OwnerKind } from '@/types/owners';
import { SELECT_CLASS } from '@/common/fieldClasses';

export type OwnerOption = {
	id: string;
	name: string;
	kind: OwnerKind;
	color: string | null;
};

/**
 * One owner, or nobody. Users and groups are separate groups in the list,
 * which is how an id that could be either stays obvious.
 */
export const OwnersSelect = ({
	owners,
	value,
	onChange,
	disabled = false,
}: {
	owners: OwnerOption[];
	/** Empty when the object is unassigned. */
	value: string;
	onChange: (ownerId: string) => void;
	disabled?: boolean;
}) => {
	const users = owners.filter((owner) => owner.kind === 'user');
	const groups = owners.filter((owner) => owner.kind === 'group');
	return (
		<select
			className={`w-full ${SELECT_CLASS}`}
			value={value}
			disabled={disabled}
			onChange={(event) => onChange(event.target.value)}
			aria-label="Owner"
		>
			<option value="">Unassigned</option>
			{users.length > 0 && (
				<optgroup label="Users">
					{users.map((owner) => (
						<option key={owner.id} value={owner.id}>
							{owner.name}
						</option>
					))}
				</optgroup>
			)}
			{groups.length > 0 && (
				<optgroup label="Groups">
					{groups.map((owner) => (
						<option key={owner.id} value={owner.id}>
							{owner.name}
						</option>
					))}
				</optgroup>
			)}
		</select>
	);
};
