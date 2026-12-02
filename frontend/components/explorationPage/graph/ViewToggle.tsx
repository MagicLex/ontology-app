// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { Button } from '@/common/Button';
import { Size, ButtonTheme } from '@/enums/button';
import { Icon, IconName } from '@/common/icons';
import { ExplorationLayer } from '@/enums/exploration';

type ViewToggleProps = {
	layer: ExplorationLayer;
	onToggle: () => void;
};

export const ViewToggle = ({ layer, onToggle }: ViewToggleProps) => {
	const isSemantic = layer === ExplorationLayer.Semantic;

	return (
		<Button theme={ButtonTheme.Secondary} size={Size.REGULAR} type="button" onClick={onToggle}>
			<Icon name={isSemantic ? IconName.Database : IconName.Terms} />
			Switch to {isSemantic ? 'data objects' : 'semantic objects'}
		</Button>
	);
};
