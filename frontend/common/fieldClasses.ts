// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

// The Hopsworks input, textarea and checkbox, for the app's native fields.

const FIELD_STATES =
	'transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20';

export const INPUT_CLASS = `h-8 w-full min-w-0 rounded-lg border border-input bg-muted px-2.5 py-1 text-sm text-foreground ${FIELD_STATES} dark:bg-input/30`;

export const TEXTAREA_CLASS = `min-h-16 w-full rounded-lg border border-input bg-background px-2.5 py-2 text-sm text-foreground ${FIELD_STATES} dark:bg-input/30`;

export const SELECT_CLASS = `h-8 min-w-0 cursor-pointer rounded-lg border border-input bg-muted px-2 text-sm text-foreground ${FIELD_STATES} dark:bg-input/30`;

export const CHECKBOX_CLASS =
	'size-4 shrink-0 cursor-pointer rounded-[4px] border-input accent-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50';
