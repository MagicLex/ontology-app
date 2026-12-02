// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useSyncExternalStore } from 'react';

import { Toast } from '@/common/Toast';
import { ToastVariant } from '@/enums/toast';

type Notice = { id: number; variant: ToastVariant; title: string; message: string };

// Long enough to read a sentence, as Hopsworks' toasts stay.
const SHOW_MS = 4000;

let current: Notice | null = null;
let nextId = 1;
const listeners = new Set<() => void>();

const show = (variant: ToastVariant, title: string, message = '') => {
	current = { id: nextId++, variant, title, message };
	listeners.forEach((listener) => listener());
};

const dismiss = () => {
	current = null;
	listeners.forEach((listener) => listener());
};

/**
 * Says that an action ran, for an action whose control is gone once it is
 * done (a menu item, a dialog's confirm): the Hopsworks rule that no persisted
 * action succeeds silently. One notice at a time; a new one replaces it.
 */
export const notify = {
	success: (title: string, message?: string) => show(ToastVariant.Success, title, message),
	error: (title: string, message?: string) => show(ToastVariant.Error, title, message),
};

const subscribe = (listener: () => void) => {
	listeners.add(listener);
	return () => {
		listeners.delete(listener);
	};
};

/** Renders the notice `notify` raised, once for the whole app. */
export const Notifier = () => {
	const notice = useSyncExternalStore(subscribe, () => current);

	useEffect(() => {
		if (notice == null) return;
		const timer = window.setTimeout(dismiss, SHOW_MS);
		return () => window.clearTimeout(timer);
	}, [notice]);

	if (notice == null) return null;
	return (
		<Toast
			key={notice.id}
			open
			title={notice.title}
			message={notice.message}
			variant={notice.variant}
			onClose={dismiss}
		/>
	);
};
