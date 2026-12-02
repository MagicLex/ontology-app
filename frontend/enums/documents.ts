// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

/** The review state of a statement a document made (HWORKS-3942 plan D6). */
export enum ReviewState {
	Extracted = 'extracted',
	Certified = 'certified',
	Rejected = 'rejected',
}

/** What a document is read as (plan D11). */
export enum DocumentKind {
	Glossary = 'glossary',
	Guide = 'guide',
}

/** Where a passage's text came from: its text layer, or a vision model's reading of a page without one. */
export enum PassageOrigin {
	Text = 'text',
	Scan = 'scan',
}
