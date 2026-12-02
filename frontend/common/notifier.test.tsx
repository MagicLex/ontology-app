// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Notifier, notify } from './notifier';

afterEach(() => {
	cleanup();
	vi.useRealTimers();
});

describe('notify', () => {
	it('says that an action ran, until dismissed or for a few seconds', () => {
		vi.useFakeTimers();
		render(<Notifier />);
		expect(screen.queryByRole('status')).toBeNull();

		act(() => notify.success('Conversation deleted'));
		expect(screen.getByRole('status').textContent).toContain('Conversation deleted');

		act(() => {
			vi.advanceTimersByTime(4000);
		});
		expect(screen.queryByRole('status')).toBeNull();

		act(() => notify.error('Could not rename the conversation'));
		fireEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }));
		expect(screen.queryByRole('status')).toBeNull();
	});
});
