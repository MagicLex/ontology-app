// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ThemeChoice } from '@/enums/theme';
import { MODE_KEY, SYSTEM_KEY, readThemeChoice, setThemeChoice, startTheme } from './theme';

const systemDark = (dark: boolean) => {
	const listeners = new Set<() => void>();
	window.matchMedia = vi.fn().mockImplementation(() => ({
		matches: dark,
		addEventListener: (_: string, listener: () => void) => listeners.add(listener),
		removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
	}));
};

const isDark = () => document.documentElement.classList.contains('dark');

describe('theme', () => {
	let stop: () => void = () => undefined;

	beforeEach(() => {
		localStorage.clear();
		systemDark(false);
	});

	afterEach(() => {
		stop();
		document.documentElement.classList.remove('dark');
	});

	it('is light when Hopsworks stored nothing, as Hopsworks is', () => {
		expect(readThemeChoice()).toBe(ThemeChoice.Light);
		stop = startTheme();
		expect(isDark()).toBe(false);
	});

	it('reads the dark choice Hopsworks stores, and the bare value Chakra stored', () => {
		localStorage.setItem(MODE_KEY, JSON.stringify('dark'));
		expect(readThemeChoice()).toBe(ThemeChoice.Dark);
		localStorage.setItem(MODE_KEY, 'dark');
		expect(readThemeChoice()).toBe(ThemeChoice.Dark);
		stop = startTheme();
		expect(isDark()).toBe(true);
	});

	it('follows the browser when Match browser is chosen', () => {
		systemDark(true);
		localStorage.setItem(MODE_KEY, JSON.stringify('light'));
		localStorage.setItem(SYSTEM_KEY, 'true');
		expect(readThemeChoice()).toBe(ThemeChoice.System);
		stop = startTheme();
		expect(isDark()).toBe(true);
	});

	it('stores a choice where Hopsworks reads it', () => {
		stop = startTheme();
		setThemeChoice(ThemeChoice.Dark);
		expect(localStorage.getItem(MODE_KEY)).toBe('"dark"');
		expect(localStorage.getItem(SYSTEM_KEY)).toBe('false');
		expect(isDark()).toBe(true);

		setThemeChoice(ThemeChoice.System);
		expect(localStorage.getItem(SYSTEM_KEY)).toBe('true');
		expect(isDark()).toBe(false);
	});

	it('follows a change Hopsworks makes in another page', () => {
		stop = startTheme();
		localStorage.setItem(MODE_KEY, JSON.stringify('dark'));
		window.dispatchEvent(new StorageEvent('storage', { key: MODE_KEY }));
		expect(isDark()).toBe(true);
	});
});
