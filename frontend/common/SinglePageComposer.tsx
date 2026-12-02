// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { forwardRef, useEffect, useRef, useState, useCallback, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router';
import { Spinner } from '@/common/Spinner';
import { TEXTAREA_CLASS } from '@/common/fieldClasses';
import type { Breadcrumb } from '@/types/breadcrumbs';
import { ComposerColumnType, ComposerSectionKind } from '@/enums/datasources';
import {
	isComposerSection,
	type ComposerSection,
	type ComposerEntityTagsSection,
	type ComposerOwnerOption,
	type ComposerOwnerSection,
	type ComposerTagChip,
	type ComposerCertification,
} from '@/types/composer-section';
import { CertificationStatus } from '@/enums/certification';
import { fieldStatus } from '@/lib/certification';
import { CertificationBadge } from '@/common/CertificationBadge';
import { CertificationSelect } from '@/common/CertificationSelect';
import { EmptyState } from '@/common/EmptyState';
import { Icon, IconName } from '@/common/icons';
import { TagInput } from '@/common/TagInput';
import { Table } from '@/common/Table';
import { Text } from '@/common/Text';
import { catalogPathFromFocusId } from '@/lib/data/data-catalog-path';
import { datasources } from '@/api/datasources';
import type { NodePatch } from '@/api/types';
import { OwnerLabel } from '@/common/OwnerLabel';
import { OwnersSelect } from '@/common/OwnersSelect';
import { ownerChoices } from '@/lib/owners';
import { ownerQueries } from '@/lib/queries/owners';
import type { Owner } from '@/types/owners';
import { SidePanel, type SidePanelBulk } from '@/common/SidePanel';
import { Toast } from '@/common/Toast';
import { Label } from '@/common/Label';
import { PopoverMenu } from '@/common/PopoverMenu';
import { Button } from '@/common/Button';
import { notify } from '@/common/notifier';
import { Size, ButtonTheme } from '@/enums/button';
import { TextVariant } from '@/enums/text';
import { ToastVariant } from '@/enums/toast';

export type ComposerEditValue = string | string[];

export const LabelList = ({ values }: { values: string[] }) => {
	const nonEmptyValues = values.filter((v) => v.trim() !== '');
	if (nonEmptyValues.length === 0) return <span>—</span>;
	return (
		<ul className="flex flex-wrap gap-1">
			{nonEmptyValues.map((v, i) => (
				<li key={`${v}-${i}`}>
					<Label label={v} />
				</li>
			))}
		</ul>
	);
};

export type ComposerPageHeader = {
	/** Rendered as the page title. Every composed page names the entity it shows. */
	title: string;
	icon?: IconName;
	/** Catalog node the default save path patches. Without it the Edit button stays hidden. */
	entityId?: string;
	titleEditable?: boolean;
	certification?: ComposerCertification;
	/**
	 * Rolled-up status for the whole entity, shown as a read-only pill beside
	 * the title. Unlike `certification`, which edits one field's flag, this is
	 * the aggregate the server computes over the entity and its children.
	 */
	status?: CertificationStatus;
	pdfProps?: {
		pageName?: string;
		handleIsPDF?: (isPDF: boolean) => void;
	};
};

export type SinglePageComposerProps = {
	sections: unknown[];
	header: {
		header: ComposerPageHeader;
		errorBanner?: unknown;
	};
	leftPanel?: { bulks: SidePanelBulk[]; width: string; slot?: ReactNode };
	rightPanel?: { bulks: SidePanelBulk[]; width: string; slot?: ReactNode };
	pdfProps?: {
		isPDFView: boolean;
		headerProps: Record<string, unknown>;
	};
	entityUpdatingProperties?: Record<string, string | string[]>;
	isEditingMode?: boolean;
	/** Saves pending field edits. Overrides the default `datasources.updateNode` path used for catalog nodes. */
	onPatchEdits?: (
		edits: Record<string, ComposerEditValue>,
	) => Promise<{ error?: boolean; message?: string }>;
	/** Called after Save succeeds, or when Save has nothing to persist. */
	onSave?: (edits: Record<string, ComposerEditValue>) => void;
	onCancel?: () => void;
	onDataTableRowClick?: (sectionId: string, rowId: string) => void;
	/**
	 * Called when a certification dropdown changes. `id` is `'name'` for the
	 * title/header field or the section id (e.g. `'description'`) for a text card.
	 * When provided (and in edit mode), certification fields render an editable
	 * dropdown instead of a read-only badge. A returned promise drives the
	 * dropdown's saving spinner.
	 */
	onCertificationChange?: (id: string, certified: boolean) => void | Promise<void>;
	/**
	 * Called when a certification dropdown inside a DATA_TABLE row changes.
	 * `rowId` is the row's `rowIdKey` value. A returned promise drives the
	 * dropdown's saving spinner.
	 *
	 * Without `canCertifyDataTableRow`, the dropdown is shown in edit mode.
	 * With it, the row's own owner decides, including while the page is not
	 * being edited.
	 */
	onDataTableCertificationChange?: (
		sectionId: string,
		rowId: string,
		certified: boolean,
	) => void | Promise<void>;
	/**
	 * Whether this row's certification dropdown is offered. `ownerId` is the
	 * row's `owner_id`, or null when that cell is empty.
	 */
	canCertifyDataTableRow?: (sectionId: string, rowId: string, ownerId: string | null) => boolean;
	inlineSaveSectionId?: string;
	hideEditToolbar?: boolean;
	headerActions?: ReactNode;
};

function composerSectionHeading(section: ComposerSection): string {
	switch (section.type) {
		case ComposerSectionKind.LOADING_PANEL:
			return section.message;
		case ComposerSectionKind.RELATED_TERMS_CHIPS:
			return `${section.title} (${section.terms.length})`;
		case ComposerSectionKind.ENTITY_TAGS:
			return `${section.title} (${section.tags.length})`;
		case ComposerSectionKind.OWNER:
			return section.title;
		default:
			return section.title;
	}
}

const EditableTextCard = ({
	section,
	onChange,
	onSave,
	saving = false,
	autoFocus = false,
	certificationSlot,
}: {
	section: { id: string; title: string; body: string };
	onChange: (sectionId: string, value: string) => void;
	onSave?: () => void;
	saving?: boolean;
	autoFocus?: boolean;
	certificationSlot?: ReactNode;
}) => {
	const textareaRef = useRef<HTMLTextAreaElement>(null);
	const [value, setValue] = useState(section.body);

	useEffect(() => {
		if (autoFocus) textareaRef.current?.focus();
	}, [autoFocus]);

	const handleChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
		setValue(e.target.value);
		onChange(section.id, e.target.value);
	};

	return (
		<div className="rounded-lg border border-primary/60 bg-card p-5 ring-3 ring-primary/10">
			<div className="flex items-start justify-between gap-3">
				<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
				{certificationSlot}
			</div>
			<textarea
				ref={textareaRef}
				value={value}
				onChange={handleChange}
				rows={4}
				className={`mt-3 resize-y leading-relaxed ${TEXTAREA_CLASS}`}
			/>
			{onSave != null && (
				<div className="mt-3 flex justify-end">
					<Button
						theme={ButtonTheme.Primary}
						size={Size.SMALL}
						type="button"
						disabled={saving}
						onClick={onSave}
					>
						{saving ? (
							<>
								<Spinner aria-label="Saving" className="h-3.5 w-3.5" />
								Saving…
							</>
						) : (
							'Save'
						)}
					</Button>
				</div>
			)}
		</div>
	);
};

const EditableTagListCard = ({
	section,
	onChange,
	autoFocus = false,
}: {
	section: { id: string; title: string; values: string[]; hint?: string };
	onChange: (sectionId: string, value: string[]) => void;
	autoFocus?: boolean;
}) => {
	const [tags, setTags] = useState<string[]>(section.values);

	const handleChange = (next: string[]) => {
		setTags(next);
		onChange(section.id, next);
	};

	return (
		<div className="rounded-lg border border-primary/60 bg-card p-5 ring-3 ring-primary/10">
			<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
			<div className="mt-3">
				<TagInput
					value={tags}
					onChange={handleChange}
					autoFocus={autoFocus}
					placeholder="Type a Value And Press Enter"
					ariaLabel={section.title}
				/>
			</div>
			<p className="mt-2 text-[11px] text-muted-foreground">
				{section.hint ??
					'Press Enter or comma to add. Backspace to remove the last tag. Paste comma-separated values to add many at once.'}
			</p>
		</div>
	);
};

const ReadOnlyTagList = ({
	title,
	values,
	sectionId,
	hint,
}: {
	title: string;
	values: string[];
	sectionId: string;
	/** Shown under the values; used to say why they stayed read-only in edit mode. */
	hint?: string;
}) => {
	const nonEmptyValues = values.filter((v) => v.trim() !== '');
	return (
		<div
			id={sectionId === 'sample_values' ? 'sample-values-section' : undefined}
			className="rounded-lg border border-border bg-card p-5"
		>
			<h2 className="text-sm font-semibold text-foreground">{title}</h2>
			{nonEmptyValues.length === 0 ? (
				<p className="mt-3 text-sm italic text-muted-foreground">—</p>
			) : (
				<ul className="mt-3 flex flex-wrap gap-1.5">
					{nonEmptyValues.map((v, i) => (
						<li key={`${v}-${i}`}>
							<Label label={v} />
						</li>
					))}
				</ul>
			)}
			{hint ? <p className="mt-3 text-[11px] text-muted-foreground">{hint}</p> : null}
		</div>
	);
};

const byName = (a: ComposerTagChip, b: ComposerTagChip) =>
	a.name.toLowerCase().localeCompare(b.name.toLowerCase()) || a.id.localeCompare(b.id);

/**
 * The tags an object carries, while editing them.
 *
 * A pending edit like every other: adding and removing chips move a local list
 * and record the object's whole intended set of tag ids, which the Save button
 * flushes with the rest. That is what makes Cancel undo them — nothing has been
 * written yet — and it is why this card is mounted only in edit mode, so
 * leaving edit mode discards the list with the component.
 *
 * Sorted by name, which is the order the server returns them in, so the chips
 * do not rearrange themselves the moment a save is read back.
 */
const EditableEntityTagsCard = ({
	section,
	onChange,
}: {
	section: ComposerEntityTagsSection;
	onChange: (sectionId: string, value: string[]) => void;
}) => {
	const [tags, setTags] = useState<ComposerTagChip[]>(() => [...section.tags].sort(byName));

	const apply = (next: ComposerTagChip[]) => {
		setTags(next);
		onChange(
			section.id,
			next.map((tag) => tag.id),
		);
	};

	const assigned = new Set(tags.map((tag) => tag.id));
	const unassigned = section.options.filter((tag) => !assigned.has(tag.id));

	return (
		<div className="rounded-lg border border-primary/60 bg-card p-5 ring-3 ring-primary/10">
			<div className="flex items-center justify-between gap-3">
				<h2 className="text-sm font-semibold text-foreground">
					{section.title} ({tags.length})
				</h2>
				<PopoverMenu
					items={unassigned.map((tag) => ({
						label: tag.name,
						onClick: () => apply([...tags, tag].sort(byName)),
					}))}
					header={
						unassigned.length === 0 ? (
							<p className="px-3 py-1.5 text-xs text-muted-foreground">
								{section.options.length === 0
									? 'No tags exist yet'
									: 'Every tag is already applied'}
							</p>
						) : undefined
					}
					trigger={({ toggle }) => (
						<Button
							theme={ButtonTheme.Soft}
							size={Size.SMALL}
							type="button"
							onClick={toggle}
						>
							<Icon name={IconName.Plus} className="h-3.5 w-3.5" />
							Add Tag
						</Button>
					)}
				/>
			</div>
			{tags.length === 0 ? (
				<p className="mt-3 text-sm italic text-muted-foreground">—</p>
			) : (
				<ul className="mt-3 flex flex-wrap gap-2">
					{tags.map((tag) => (
						<li key={tag.id}>
							<Label
								label={tag.name}
								onRemove={() => apply(tags.filter((t) => t.id !== tag.id))}
							/>
						</li>
					))}
				</ul>
			)}
		</div>
	);
};

const ownerOption = (owner: Owner): ComposerOwnerOption => ({
	id: owner.id,
	name: owner.name,
	kind: owner.kind,
	color: owner.color,
});

/**
 * The directory the card was built with, replaced by a live read once it
 * arrives. Creating a group invalidates that read, so an open page picks the
 * group up without being rebuilt.
 */
const useLiveOwnerOptions = (section: ComposerOwnerSection): ComposerOwnerOption[] => {
	const { data } = useQuery(ownerQueries.all());
	if (data == null) return section.options;
	const source =
		section.editable === false ? data : ownerChoices(data, section.permission, section.ownerId);
	return source.map(ownerOption);
};

const OwnerSection = ({ section }: { section: ComposerOwnerSection }) => {
	const options = useLiveOwnerOptions(section);
	const owner = options.find((option) => option.id === section.ownerId);
	return (
		<div className="rounded-lg border border-border bg-card p-5">
			<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
			<div className="mt-3">
				<OwnerLabel owner={owner} />
			</div>
		</div>
	);
};

const EditableOwnerCard = ({
	section,
	onChange,
}: {
	section: ComposerOwnerSection;
	onChange: (sectionId: string, value: string) => void;
}) => {
	const options = useLiveOwnerOptions(section);
	const [ownerId, setOwnerId] = useState(section.ownerId ?? '');
	return (
		<div className="rounded-lg border border-primary/60 bg-card p-5 ring-3 ring-primary/10">
			<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
			<div className="mt-3">
				<OwnersSelect
					owners={options}
					value={ownerId}
					onChange={(next) => {
						setOwnerId(next);
						onChange(section.id, next);
					}}
				/>
			</div>
		</div>
	);
};

const EntityTagsSection = ({ section }: { section: ComposerEntityTagsSection }) => (
	<div className="rounded-lg border border-border bg-card p-5">
		<h2 className="text-sm font-semibold text-foreground">
			{section.title} ({section.tags.length})
		</h2>
		{section.tags.length === 0 ? (
			<p className="mt-3 text-sm italic text-muted-foreground">—</p>
		) : (
			<ul className="mt-3 flex flex-wrap gap-2">
				{section.tags.map((tag) => (
					<li key={tag.id}>
						<Label label={tag.name} />
					</li>
				))}
			</ul>
		)}
	</div>
);

function renderComposerSection(
	section: ComposerSection,
	onTermClick?: (termId: string) => void,
	onDataTableRowClick?: (sectionId: string, rowId: string) => void,
	isEditingActive = false,
	onEntityClick?: (focusId: string) => void,
	onDataTableCertificationChange?: (
		sectionId: string,
		rowId: string,
		certified: boolean,
	) => void | Promise<void>,
	canCertifyDataTableRow?: (sectionId: string, rowId: string, ownerId: string | null) => boolean,
): ReactNode {
	switch (section.type) {
		case ComposerSectionKind.TEXT_CARD:
			return (
				<div
					id={section.id === 'description' ? 'description-section' : undefined}
					className="space-y-3 rounded-lg border border-border bg-card p-5"
				>
					<div className="flex items-start justify-between gap-3">
						<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
						{section.certification ? (
							<CertificationBadge
								status={fieldStatus(section.certification.certified)}
								iconOnly
							/>
						) : null}
					</div>
					<Text as="p" text={section.body} lines={3} variant={TextVariant.Body} />
				</div>
			);
		case ComposerSectionKind.TAG_LIST:
			return (
				<ReadOnlyTagList
					title={section.title}
					values={section.values}
					sectionId={section.id}
					// A section that stays read-only through an edit owes the user a
					// reason; an editable one shows its hint on the input instead.
					hint={isEditingActive && section.editable !== true ? section.hint : undefined}
				/>
			);
		case ComposerSectionKind.INFO_GRID:
			return (
				<div className="rounded-lg border border-border bg-card p-5">
					<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
					<dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
						{section.items.map((item) => (
							<div
								key={item.label}
								className="rounded-lg border border-border bg-muted/40 p-3.5"
							>
								<dt className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
									{item.label}
								</dt>
								<dd className="mt-1.5 text-sm text-foreground">{item.value}</dd>
							</div>
						))}
					</dl>
				</div>
			);
		case ComposerSectionKind.DATA_TABLE: {
			const isClickable =
				section.rowIdKey != null && onDataTableRowClick != null && section.rowIdKey !== '';
			return (
				<div className="rounded-lg border border-border bg-card p-5">
					<h2 className="text-sm font-semibold text-foreground">{section.title}</h2>
					<Table
						className="mt-4"
						containerClassName="overflow-x-auto rounded-md border border-border"
						layout={section.layout ?? 'auto'}
						minWidthClass="min-w-[28rem]"
						cellClassName="px-3 py-2"
						bodyClassName="text-foreground"
						rowClassName="border-b border-border transition-colors hover:bg-muted/40"
						columns={section.columns.map((col) => {
							const alignClass =
								col.align === 'center'
									? 'text-center'
									: col.align === 'right'
										? 'text-right'
										: undefined;
							const textColumn =
								col.type == null || col.type === ComposerColumnType.TEXT
									? col
									: undefined;
							return {
								key: col.key,
								header: col.label,
								width: col.width,
								headerClassName: alignClass,
								className: alignClass,
								truncate: textColumn?.truncate,
								maxWidthClass: textColumn?.maxWidthClass,
								cell: (row: Record<string, string | string[]>) => {
									const value = row[col.key];
									if (col.type === ComposerColumnType.TAGS) {
										return (
											<LabelList values={Array.isArray(value) ? value : []} />
										);
									}
									if (col.type === ComposerColumnType.CERTIFICATION) {
										const status =
											typeof value === 'string'
												? (value as CertificationStatus)
												: CertificationStatus.Pending;
										const rowId = section.rowIdKey
											? row[section.rowIdKey]
											: undefined;
										const storedOwnerId =
											typeof row.owner_id === 'string' && row.owner_id !== ''
												? row.owner_id
												: null;
										const rowIdText = typeof rowId === 'string' ? rowId : '';
										const mayCertify =
											canCertifyDataTableRow != null
												? canCertifyDataTableRow(
														section.id,
														rowIdText,
														storedOwnerId,
													)
												: isEditingActive;
										const control =
											mayCertify &&
											onDataTableCertificationChange != null &&
											rowIdText !== '' ? (
												// Stop propagation so toggling certification
												// never triggers the row's navigation click.
												<span
													role="presentation"
													onClick={(e) => e.stopPropagation()}
												>
													<CertificationSelect
														certified={
															status === CertificationStatus.Certified
														}
														onChange={(next) =>
															onDataTableCertificationChange(
																section.id,
																rowIdText,
																next,
															)
														}
													/>
												</span>
											) : (
												// A clickable row is one tab stop, and
												// the badge's name folds into it, so the
												// badge does not take focus of its own.
												<CertificationBadge
													status={status}
													iconOnly
													focusable={!isClickable}
												/>
											);
										return col.align === 'center' ? (
											<span className="flex justify-center">{control}</span>
										) : (
											control
										);
									}
									const text = typeof value === 'string' ? value : '';
									return text || '—';
								},
							};
						})}
						rows={section.rows}
						rowKey={(row, index) => {
							const rowId = section.rowIdKey ? row[section.rowIdKey] : undefined;
							return isClickable && typeof rowId === 'string' ? rowId : String(index);
						}}
						onRowClick={
							isClickable && section.rowIdKey
								? (row) => {
										const rowId = row[section.rowIdKey as string];
										if (rowId) {
											onDataTableRowClick(section.id, rowId as string);
										}
									}
								: undefined
						}
						emptyMessage={section.emptyMessage}
					/>
				</div>
			);
		}
		case ComposerSectionKind.LOADING_PANEL:
			return (
				<div
					className="flex min-h-[min(50dvh,420px)] flex-col items-center justify-center gap-4 rounded-lg border border-border bg-card px-8 py-12"
					role="status"
				>
					<Spinner aria-label="Loading" className="h-8 w-8" />
					<p className="text-sm font-medium text-muted-foreground">{section.message}</p>
				</div>
			);
		case ComposerSectionKind.ENTITY_TAGS:
			return <EntityTagsSection section={section} />;
		case ComposerSectionKind.OWNER:
			return <OwnerSection section={section} />;
		case ComposerSectionKind.RELATED_TERMS_CHIPS:
			return (
				<div className="rounded-lg border border-border bg-card p-5">
					<h2 className="text-sm font-semibold text-foreground">
						{section.title} ({section.terms.length})
					</h2>
					{section.terms.length === 0 ? (
						<p className="mt-3 text-sm italic text-muted-foreground">—</p>
					) : (
						<ul className="mt-3 flex flex-wrap gap-2">
							{section.terms.map((term) => (
								<li key={term.id}>
									<Label
										label={term.name}
										onClick={
											onTermClick ? () => onTermClick(term.id) : undefined
										}
									/>
								</li>
							))}
						</ul>
					)}
				</div>
			);
		case ComposerSectionKind.ENTITY_CHIPS:
			return (
				<div className="rounded-lg border border-border bg-card p-5">
					<h2 className="text-sm font-semibold text-foreground">
						{section.title} ({section.entities.length})
					</h2>
					{section.entities.length === 0 ? (
						<p className="mt-3 text-sm italic text-muted-foreground">—</p>
					) : (
						<ul className="mt-3 flex flex-wrap gap-2">
							{section.entities.map((entity) => (
								<li key={entity.id}>
									<Label
										label={entity.name}
										onClick={
											onEntityClick
												? () => onEntityClick(entity.focusId)
												: undefined
										}
									/>
								</li>
							))}
						</ul>
					)}
				</div>
			);
		default:
			return null;
	}
}

function breadcrumbsFromPdf(headerProps: Record<string, unknown> | undefined): Breadcrumb[] {
	const raw = headerProps?.breadcrumbs;
	if (!Array.isArray(raw)) return [];
	return raw.filter(
		(b): b is Breadcrumb =>
			b !== null && typeof b === 'object' && typeof (b as Breadcrumb).name === 'string',
	);
}

export const SinglePageComposer = forwardRef<HTMLDivElement, SinglePageComposerProps>(
	function SinglePageComposer(props, ref) {
		const {
			sections,
			header,
			leftPanel,
			rightPanel,
			pdfProps,
			entityUpdatingProperties,
			isEditingMode: controlledEditingMode = false,
			onPatchEdits,
			onSave,
			onCancel,
			onDataTableRowClick,
			onCertificationChange,
			onDataTableCertificationChange,
			canCertifyDataTableRow,
			inlineSaveSectionId,
			hideEditToolbar = false,
			headerActions,
		} = props;
		const navigate = useNavigate();

		const handleTermClick = useCallback(
			(termId: string) => {
				navigate(`/terms?focus=${encodeURIComponent(termId)}`);
			},
			[navigate],
		);

		const handleEntityClick = useCallback(
			(focusId: string) => {
				navigate(catalogPathFromFocusId(focusId));
			},
			[navigate],
		);

		const {
			title,
			icon: headerIcon,
			entityId = '',
			certification: headerCertification,
			status: headerStatus,
		} = header.header;
		const titleEditable = header.header.titleEditable === true;
		const shouldAutofocusTitle = titleEditable;
		const pdfPageName = header.header.pdfProps?.pageName;
		const handleIsPDF = header.header.pdfProps?.handleIsPDF;

		// Autofocus goes to a text field, so only the two kinds that have one are
		// candidates for it.
		const firstEditableId =
			sections.find(
				(s): s is ComposerSection =>
					isComposerSection(s) &&
					(s.type === ComposerSectionKind.TEXT_CARD ||
						s.type === ComposerSectionKind.TAG_LIST) &&
					s.editable === true,
			)?.id ?? null;
		// Whether the toolbar offers Edit at all, which a tags section earns too
		// even though there is nothing in it to focus.
		const hasEditableSections =
			firstEditableId !== null ||
			sections.some(
				(s) =>
					isComposerSection(s) &&
					((s.type === ComposerSectionKind.ENTITY_TAGS && s.editable === true) ||
						(s.type === ComposerSectionKind.OWNER && s.editable === true)),
			);
		const [localEditingMode, setLocalEditingMode] = useState(false);
		const [saving, setSaving] = useState(false);
		const [saveError, setSaveError] = useState<string | null>(null);
		const isEditingActive = controlledEditingMode || localEditingMode;

		const renderCertControl = (id: string, cert: ComposerCertification): ReactNode =>
			onCertificationChange && isEditingActive ? (
				<CertificationSelect
					certified={cert.certified}
					showLabel={cert.showLabel}
					onChange={(next) => onCertificationChange(id, next)}
				/>
			) : (
				<CertificationBadge
					status={fieldStatus(cert.certified)}
					iconOnly={cert.showLabel !== true}
				/>
			);

		const titleInputRef = useRef<HTMLInputElement>(null);
		const pendingEditsRef = useRef<Record<string, ComposerEditValue>>({});

		// Reset the save error when an *externally* controlled `isEditingMode` prop
		// flips to true (e.g. a parent toggling edit mode) — mirrors what the
		// internal "Edit" button already does for `localEditingMode`. Adjusted
		// during render (not in an effect) per
		// https://react.dev/learn/you-might-not-need-an-effect#adjusting-some-state-when-a-prop-changes.
		const [prevIsEditingActive, setPrevIsEditingActive] = useState(isEditingActive);
		if (isEditingActive !== prevIsEditingActive) {
			setPrevIsEditingActive(isEditingActive);
			if (isEditingActive) {
				setSaveError(null);
			}
		}

		// Refs can't be mutated during render, so the pending-edits reset for
		// that same transition lives in its own effect (no setState here, so
		// it doesn't trip the "no setState in effects" rule above).
		useEffect(() => {
			if (isEditingActive) {
				pendingEditsRef.current = {};
			}
		}, [isEditingActive]);

		useEffect(() => {
			if (isEditingActive && shouldAutofocusTitle) {
				titleInputRef.current?.focus();
			}
		}, [isEditingActive, shouldAutofocusTitle]);

		const handleSave = async () => {
			const edits = pendingEditsRef.current;
			if (saving) return;

			const hasPendingEdits = Object.keys(edits).length > 0;
			const usesDefaultCatalogSave = onPatchEdits == null;
			const hasNothingToSave = !entityId || !hasPendingEdits;

			if (usesDefaultCatalogSave && hasNothingToSave) {
				setLocalEditingMode(false);
				setSaveError(null);
				onSave?.(edits);
				return;
			}

			setSaving(true);
			setSaveError(null);
			const res = onPatchEdits
				? await onPatchEdits(edits)
				: await datasources.updateNode(entityId, edits as NodePatch);
			setSaving(false);

			if (res.error) {
				setSaveError(res.message ?? 'Failed to save changes');
				return;
			}

			setLocalEditingMode(false);
			notify.success('Changes saved');
			onSave?.(edits);
		};

		const pdfHeader = pdfProps?.headerProps;
		const breadcrumbs = breadcrumbsFromPdf(pdfHeader);
		const isPDFView = pdfProps?.isPDFView ?? false;

		const gridTemplate =
			leftPanel && rightPanel
				? `[full-start] ${leftPanel.width} [main-start] 1fr [main-end] ${rightPanel.width} [full-end]`
				: leftPanel
					? `[full-start] ${leftPanel.width} [main-start] 1fr [main-end full-end]`
					: rightPanel
						? `[full-start main-start] 1fr [main-end] ${rightPanel.width} [full-end]`
						: `[full-start main-start] 1fr [main-end full-end]`;

		if (isPDFView) {
			return (
				<div
					ref={ref}
					className="flex min-h-[50vh] w-full flex-col gap-6 rounded-lg border border-border bg-background p-8 text-foreground shadow-sm"
				>
					<div className="border-b border-border pb-4">
						<p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
							PDF preview
							{pdfPageName ? (
								<span className="ml-2 font-normal normal-case text-foreground">
									{pdfPageName}
								</span>
							) : null}
						</p>
						<div className="mt-2 flex flex-wrap gap-1 text-sm text-foreground">
							{breadcrumbs.map((b, i) => (
								<span key={b.id ?? `${b.path}-${i}`}>
									{i > 0 ? (
										<span className="mx-1 text-muted-foreground">/</span>
									) : null}
									{b.name}
								</span>
							))}
						</div>
						<h1 className="mt-3 text-2xl font-semibold tracking-tight">{title}</h1>
					</div>
					<ol className="list-decimal space-y-4 pl-5 text-sm">
						{sections.map((s, i) => (
							<li key={i} className="text-foreground">
								<span className="font-medium">
									{isComposerSection(s) ? composerSectionHeading(s) : 'Section'}
								</span>
							</li>
						))}
					</ol>
					{handleIsPDF ? (
						<div className="self-start">
							<Button
								theme={ButtonTheme.Secondary}
								size={Size.REGULAR}
								type="button"
								onClick={() => handleIsPDF(false)}
							>
								Close PDF Preview
							</Button>
						</div>
					) : null}
				</div>
			);
		}

		const editControls =
			!hideEditToolbar &&
			((hasEditableSections && entityId && !isEditingActive) || isEditingActive) ? (
				<>
					{hasEditableSections && entityId && !isEditingActive && (
						<Button
							theme={ButtonTheme.Primary}
							size={Size.REGULAR}
							type="button"
							onClick={() => {
								pendingEditsRef.current = {};
								setSaveError(null);
								setLocalEditingMode(true);
							}}
						>
							<Icon name={IconName.Pencil} className="h-3.5 w-3.5" />
							Edit
						</Button>
					)}
					{isEditingActive && (
						<div className="flex items-center gap-2">
							<Button
								theme={ButtonTheme.Secondary}
								size={Size.REGULAR}
								type="button"
								disabled={saving}
								onClick={() => {
									if (saving) return;
									setLocalEditingMode(false);
									setSaveError(null);
									onCancel?.();
								}}
							>
								Cancel
							</Button>
							{inlineSaveSectionId == null && (
								<Button
									theme={ButtonTheme.Primary}
									size={Size.REGULAR}
									type="button"
									disabled={saving}
									onClick={() => {
										void handleSave();
									}}
								>
									{saving ? (
										<>
											<Spinner aria-label="Saving" className="h-3.5 w-3.5" />
											Saving…
										</>
									) : (
										'Save'
									)}
								</Button>
							)}
						</div>
					)}
				</>
			) : null;

		const certControl = headerCertification
			? renderCertControl('name', headerCertification)
			: null;

		const statusBadge =
			headerStatus != null ? <CertificationBadge status={headerStatus} /> : null;

		// The name's own certification sits beside the name it certifies, so the
		// title shrinks to its text to keep the two together.
		const titleBlock = (
			<div className="flex min-w-0 flex-1 items-center gap-2">
				{headerIcon ? (
					<Icon name={headerIcon} className="size-5 shrink-0 text-muted-foreground" />
				) : null}
				{isEditingActive && titleEditable ? (
					<input
						ref={titleInputRef}
						key={title}
						type="text"
						autoFocus
						defaultValue={title}
						onChange={(e) => {
							pendingEditsRef.current.name = e.target.value;
						}}
						className="h-9 min-w-0 flex-1 rounded-lg border border-input bg-muted px-2.5 text-lg font-semibold text-foreground transition-colors outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30"
						aria-label="Name"
					/>
				) : (
					<div className="min-w-0">
						<Text as="h1" text={title} variant={TextVariant.PageTitle} />
					</div>
				)}
				{certControl ? <div className="shrink-0">{certControl}</div> : null}
			</div>
		);

		return (
			<div
				ref={ref}
				className="box-border flex h-full min-h-0 w-full min-w-0 flex-1 flex-col gap-0 overflow-hidden bg-background"
			>
				{header.errorBanner ? (
					<div className="border-b border-warning/40 bg-warning/10 px-5 py-3 text-sm text-warning-foreground">
						{String(header.errorBanner)}
					</div>
				) : null}

				<header className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-card px-5 py-3">
					{titleBlock}
					{statusBadge ? <div className="shrink-0">{statusBadge}</div> : null}
					{editControls != null || headerActions != null ? (
						<div className="ml-auto flex shrink-0 items-center gap-2">
							{editControls}
							{headerActions}
						</div>
					) : null}
				</header>

				<div
					className="grid min-h-0 w-full min-w-0 flex-1 gap-0 overflow-hidden"
					style={{ gridTemplateColumns: gridTemplate }}
				>
					{leftPanel ? (
						<aside className="flex min-h-0 min-w-0 flex-col overflow-y-auto border-r border-border bg-card">
							{leftPanel.slot ? (
								<div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden p-0">
									{leftPanel.slot}
								</div>
							) : (
								<SidePanel
									bulks={leftPanel.bulks}
									isEditing={isEditingActive}
									onChange={(id, value) => {
										pendingEditsRef.current[id] = value;
									}}
								/>
							)}
						</aside>
					) : null}

					<main className="min-h-0 min-w-0 overflow-y-auto overflow-x-clip bg-background px-5 py-5">
						<div className="space-y-5">
							{sections.length === 0 ? (
								<EmptyState
									illustration={
										<div
											className="flex h-12 w-12 items-center justify-center rounded-lg bg-primary/15 text-xl"
											aria-hidden
										>
											◇
										</div>
									}
									title="Nothing Selected Yet"
									description="Pick a database, schema, table, column, or field in the explorer to load metadata, descriptions, and related entities."
								/>
							) : (
								sections.map((section, i) => {
									if (!isComposerSection(section)) {
										return (
											<section
												key={i}
												className="rounded-lg border border-border bg-card p-5"
											>
												<h2 className="text-sm font-semibold text-foreground">
													{typeof section === 'object' &&
													section !== null &&
													'title' in section &&
													typeof (section as { title: unknown }).title ===
														'string'
														? (section as { title: string }).title
														: 'Section'}
												</h2>
												<pre className="mt-2 max-h-40 overflow-auto rounded bg-muted p-2 text-xs text-foreground">
													{JSON.stringify(section, null, 2)}
												</pre>
											</section>
										);
									}

									const isEditableTextCard =
										isEditingActive &&
										section.type === ComposerSectionKind.TEXT_CARD &&
										section.editable === true;
									const isEditableTagList =
										isEditingActive &&
										section.type === ComposerSectionKind.TAG_LIST &&
										section.editable === true;
									const isEditableEntityTags =
										isEditingActive &&
										section.type === ComposerSectionKind.ENTITY_TAGS &&
										section.editable === true;
									const isEditableOwner =
										isEditingActive &&
										section.type === ComposerSectionKind.OWNER &&
										section.editable === true;
									return (
										<div key={section.id}>
											{isEditableTextCard ? (
												<EditableTextCard
													section={section}
													autoFocus={
														!shouldAutofocusTitle &&
														section.id === firstEditableId
													}
													onChange={(id, val) => {
														pendingEditsRef.current[id] = val;
													}}
													onSave={
														section.id === inlineSaveSectionId
															? () => {
																	void handleSave();
																}
															: undefined
													}
													saving={saving}
													certificationSlot={
														section.certification
															? renderCertControl(
																	section.id,
																	section.certification,
																)
															: undefined
													}
												/>
											) : isEditableTagList ? (
												<EditableTagListCard
													section={section}
													autoFocus={
														!shouldAutofocusTitle &&
														section.id === firstEditableId
													}
													onChange={(id, val) => {
														pendingEditsRef.current[id] = val;
													}}
												/>
											) : isEditableEntityTags ? (
												<EditableEntityTagsCard
													section={section}
													onChange={(id, val) => {
														pendingEditsRef.current[id] = val;
													}}
												/>
											) : isEditableOwner ? (
												<EditableOwnerCard
													section={section}
													onChange={(id, val) => {
														pendingEditsRef.current[id] = val;
													}}
												/>
											) : (
												renderComposerSection(
													section,
													handleTermClick,
													onDataTableRowClick,
													isEditingActive,
													handleEntityClick,
													onDataTableCertificationChange,
													canCertifyDataTableRow,
												)
											)}
										</div>
									);
								})
							)}
						</div>

						{entityUpdatingProperties &&
						Object.keys(entityUpdatingProperties).length > 0 ? (
							<div className="mt-6 rounded-lg border border-dashed border-input p-3">
								<p className="mb-2 text-xs font-semibold uppercase text-muted-foreground">
									Entity updates (preview)
								</p>
								<ul className="space-y-1 text-xs text-foreground">
									{Object.entries(entityUpdatingProperties).map(([k, v]) => (
										<li key={k}>
											<span className="font-mono text-foreground">{k}</span>:{' '}
											{Array.isArray(v) ? v.join(', ') : v}
										</li>
									))}
								</ul>
							</div>
						) : null}
					</main>

					{rightPanel ? (
						<aside className="flex min-h-0 min-w-0 flex-col overflow-y-auto border-l border-border bg-card">
							{rightPanel.slot ? (
								<div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden px-4 py-4 sm:px-5">
									{rightPanel.slot}
								</div>
							) : (
								<SidePanel
									bulks={rightPanel.bulks}
									isEditing={isEditingActive}
									onChange={(id, value) => {
										pendingEditsRef.current[id] = value;
									}}
								/>
							)}
						</aside>
					) : null}
				</div>

				<Toast
					open={saveError != null}
					message={saveError ?? ''}
					variant={ToastVariant.Error}
					onClose={() => setSaveError(null)}
				/>
			</div>
		);
	},
);
