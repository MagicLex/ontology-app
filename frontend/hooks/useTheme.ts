// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { useSyncExternalStore } from 'react';

import { ThemeChoice } from '@/enums/theme';
import { setThemeChoice, subscribeTheme, themeSnapshot } from '@/lib/theme';

/** The theme the member chose, whether the page is dark now, and a setter. */
export const useTheme = () => {
	const snapshot = useSyncExternalStore(subscribeTheme, themeSnapshot);
	const [choice, shown] = snapshot.split(':');
	return {
		choice: choice as ThemeChoice,
		dark: shown === 'dark',
		setChoice: setThemeChoice,
	};
};
