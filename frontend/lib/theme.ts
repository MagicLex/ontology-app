// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

/**
 * Light or dark, by the rule Hopsworks uses: its user menu stores the choice
 * in localStorage under these keys, light unless set, and "Match browser"
 * follows the system. The app is served from the Hopsworks origin and shown
 * in its page, so it reads the same keys and shows the theme around it.
 */

import { ThemeChoice } from '@/enums/theme';

/** JSON `"light"` or `"dark"`; Chakra, which Hopsworks used before, wrote it bare. */
export const MODE_KEY = 'chakra-ui-color-mode';
/** JSON `true` while the theme follows the browser. */
export const SYSTEM_KEY = 'chakra-ui-color-mode-system';

const DARK_QUERY = '(prefers-color-scheme: dark)';

const read = (key: string): unknown => {
	let raw: string | null;
	try {
		raw = window.localStorage.getItem(key);
	} catch {
		return null;
	}
	if (raw == null) return null;
	try {
		return JSON.parse(raw);
	} catch {
		return raw;
	}
};

const write = (key: string, value: unknown) => {
	try {
		window.localStorage.setItem(key, JSON.stringify(value));
	} catch {
		// Without storage the choice lasts until the page is reloaded.
	}
};

const systemIsDark = (): boolean =>
	typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches;

export const readThemeChoice = (): ThemeChoice => {
	if (read(SYSTEM_KEY) === true) return ThemeChoice.System;
	return read(MODE_KEY) === 'dark' ? ThemeChoice.Dark : ThemeChoice.Light;
};

export const isDarkChoice = (choice: ThemeChoice): boolean =>
	choice === ThemeChoice.Dark || (choice === ThemeChoice.System && systemIsDark());

let override: ThemeChoice | null = null;
const listeners = new Set<() => void>();

const current = (): ThemeChoice => override ?? readThemeChoice();

const apply = () => {
	document.documentElement.classList.toggle('dark', isDarkChoice(current()));
	listeners.forEach((listener) => listener());
};

/** Stores the choice where Hopsworks keeps it, so both show the same theme. */
export const setThemeChoice = (choice: ThemeChoice) => {
	if (choice === ThemeChoice.System) {
		write(MODE_KEY, systemIsDark() ? ThemeChoice.Dark : ThemeChoice.Light);
		write(SYSTEM_KEY, true);
	} else {
		write(MODE_KEY, choice);
		write(SYSTEM_KEY, false);
	}
	override = choice;
	apply();
};

/**
 * Applies the theme now and follows it: a change Hopsworks stores (a storage
 * event in this document) and, while it follows the browser, the system's.
 * Returns the function that stops following.
 */
export const startTheme = (): (() => void) => {
	apply();
	const onStorage = (event: StorageEvent) => {
		if (event.key !== MODE_KEY && event.key !== SYSTEM_KEY && event.key !== null) return;
		override = null;
		apply();
	};
	const media = typeof window.matchMedia === 'function' ? window.matchMedia(DARK_QUERY) : null;
	window.addEventListener('storage', onStorage);
	media?.addEventListener('change', apply);
	return () => {
		window.removeEventListener('storage', onStorage);
		media?.removeEventListener('change', apply);
	};
};

export const subscribeTheme = (listener: () => void): (() => void) => {
	listeners.add(listener);
	return () => {
		listeners.delete(listener);
	};
};

export const themeSnapshot = (): string =>
	`${current()}:${isDarkChoice(current()) ? 'dark' : 'light'}`;
