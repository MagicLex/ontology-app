// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ButtonTheme, Size } from '@/enums/button';
import { Button } from './Button';
import { CopyButton } from './CopyButton';

afterEach(() => {
	cleanup();
	vi.useRealTimers();
});

describe('Button', () => {
	it('looks like a button at rest in every theme but the icon ones', () => {
		render(
			<>
				<Button theme={ButtonTheme.Primary}>Save</Button>
				<Button theme={ButtonTheme.Secondary}>Cancel</Button>
				<Button theme={ButtonTheme.Minimal}>Clear</Button>
				<Button theme={ButtonTheme.DangerSubtle}>Reject</Button>
			</>,
		);
		expect(screen.getByRole('button', { name: 'Save' }).className).toContain('bg-primary');
		expect(screen.getByRole('button', { name: 'Cancel' }).className).toContain('border-border');
		expect(screen.getByRole('button', { name: 'Clear' }).className).toContain('border-border');
		expect(screen.getByRole('button', { name: 'Reject' }).className).toContain(
			'bg-destructive/10',
		);
	});

	it('shows a spinner and takes no click while loading', () => {
		const onClick = vi.fn();
		render(
			<Button loading onClick={onClick} size={Size.SMALL}>
				Confirm
			</Button>,
		);
		const button = screen.getByRole('button', { name: /Confirm/ });
		expect((button as HTMLButtonElement).disabled).toBe(true);
		expect(button.getAttribute('aria-busy')).toBe('true');
		expect(button.querySelector('svg')).not.toBeNull();
		fireEvent.click(button);
		expect(onClick).not.toHaveBeenCalled();
	});
});

describe('CopyButton', () => {
	it('says Copy at rest and Copied, where it was clicked, once the text is copied', async () => {
		vi.useFakeTimers();
		const writeText = vi.fn().mockResolvedValue(undefined);
		Object.assign(navigator, { clipboard: { writeText } });
		render(<CopyButton text="SELECT 1" />);
		const button = screen.getByRole('button', { name: 'Copy to clipboard' });
		expect(button.textContent).toBe('Copy');

		await act(async () => {
			fireEvent.click(button);
		});
		expect(writeText).toHaveBeenCalledWith('SELECT 1');
		expect(screen.getByRole('button', { name: 'Copied to clipboard' }).textContent).toBe(
			'Copied',
		);

		act(() => {
			vi.advanceTimersByTime(2000);
		});
		expect(screen.getByRole('button', { name: 'Copy to clipboard' })).toBeTruthy();
	});
});
