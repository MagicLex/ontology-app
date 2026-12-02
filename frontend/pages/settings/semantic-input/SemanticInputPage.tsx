// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useRef, useState } from 'react';
import { Icon, IconName } from '@/common/icons';
import { INPUT_CLASS, TEXTAREA_CLASS } from '@/common/fieldClasses';
import { SkeletonBlock, SkeletonTable } from '@/common/Skeleton';
import { TABLE_THEAD_CLASSNAME } from '@/common/Table';
import { Button } from '@/common/Button';
import { EmptyState } from '@/common/EmptyState';
import { Size, ButtonTheme } from '@/enums/button';
import { EmptyStateVariant } from '@/enums/emptyState';
import { ModalCreateNewItem, ConfirmModal } from '@/common/modal';
import { PopoverMenu } from '@/common/PopoverMenu';
import { notify } from '@/common/notifier';
import { acronymsApi, promptsApi, type Acronym, type Prompt } from '@/api/settings';
import { SkeletonVariant } from '@/enums/skeleton';

type SettingsSectionProps = {
	title: string;
	subtitle: string;
	prompts: Prompt[];
	loading: boolean;
	onCreate: (content: string) => Promise<void>;
	onUpdate: (id: string, content: string) => Promise<void>;
	onDelete: (id: string) => Promise<void>;
};

const PromptEditor = ({
	initialValue,
	onSave,
	onCancel,
}: {
	initialValue: string;
	onSave: (content: string) => void;
	onCancel: () => void;
}) => {
	const [value, setValue] = useState(initialValue);
	const textareaRef = useRef<HTMLTextAreaElement>(null);

	useEffect(() => {
		textareaRef.current?.focus();
	}, []);

	return (
		<div className="space-y-3 p-4">
			<div className="rounded-lg border border-border bg-card p-4">
				<span className="mb-2 block text-xs font-semibold uppercase tracking-wide text-muted-foreground">
					Prompt
				</span>
				<div className="space-y-2">
					<textarea
						ref={textareaRef}
						value={value}
						onChange={(e) => setValue(e.target.value)}
						rows={3}
						placeholder="Enter Your Custom Prompt Prefix…"
						className={`resize-y leading-relaxed ${TEXTAREA_CLASS}`}
					/>
					<div className="flex justify-end gap-2">
						<Button
							theme={ButtonTheme.Secondary}
							size={Size.SMALL}
							type="button"
							onClick={onCancel}
						>
							Cancel
						</Button>
						<Button
							theme={ButtonTheme.Primary}
							size={Size.SMALL}
							type="button"
							onClick={() => onSave(value)}
						>
							Save
						</Button>
					</div>
				</div>
			</div>
		</div>
	);
};

const AcronymRow = ({
	acronym,
	onEdit,
	onDelete,
}: {
	acronym: Acronym;
	onEdit: (a: Acronym) => void;
	onDelete: (a: Acronym) => void;
}) => (
	<tr className="border-b border-border transition-colors last:border-b-0 hover:bg-muted/40">
		<td className="px-3 py-2 font-medium text-foreground">{acronym.name}</td>
		<td className="px-3 py-2 wrap-anywhere text-foreground">{acronym.description}</td>
		<td className="relative px-2 py-2 text-right">
			<PopoverMenu
				items={[
					{
						label: 'Edit',
						icon: <Icon name={IconName.Pencil} className="h-3.5 w-3.5" />,
						onClick: () => onEdit(acronym),
					},
					{
						label: 'Delete',
						icon: <Icon name={IconName.Trash} className="h-3.5 w-3.5" />,
						onClick: () => onDelete(acronym),
						danger: true,
					},
				]}
				trigger={({ toggle }) => (
					<Button
						theme={ButtonTheme.IconNeutral}
						size={Size.SMALL}
						iconOnly
						type="button"
						onClick={toggle}
					>
						<Icon name={IconName.DotsVertical} className="h-4 w-4" />
					</Button>
				)}
			/>
		</td>
	</tr>
);

const AcronymsSection = () => {
	const [acronyms, setAcronyms] = useState<Acronym[]>([]);
	const [loading, setLoading] = useState(true);
	const [modalOpen, setModalOpen] = useState(false);
	const [editingAcronym, setEditingAcronym] = useState<Acronym | null>(null);
	const [confirmDelete, setConfirmDelete] = useState<Acronym | null>(null);
	const [name, setName] = useState('');
	const [description, setDescription] = useState('');
	const [nameExists, setNameExists] = useState(false);
	const [checkingName, setCheckingName] = useState(false);
	const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

	const isEditing = editingAcronym !== null;

	const fetchAcronyms = useCallback(async () => {
		setLoading(true);
		try {
			const data = await acronymsApi.get();
			setAcronyms(data);
		} catch {
			setAcronyms([]);
		} finally {
			setLoading(false);
		}
	}, []);

	useEffect(() => {
		fetchAcronyms();
	}, [fetchAcronyms]);

	useEffect(() => {
		const trimmed = name.trim();
		if (!trimmed || (isEditing && trimmed === editingAcronym.name)) {
			setNameExists(false);
			setCheckingName(false);
			return;
		}

		setCheckingName(true);
		if (debounceRef.current) clearTimeout(debounceRef.current);

		debounceRef.current = setTimeout(async () => {
			try {
				const { exists } = await acronymsApi.checkName(trimmed);
				setNameExists(exists);
			} catch {
				setNameExists(false);
			} finally {
				setCheckingName(false);
			}
		}, 1000);

		return () => {
			if (debounceRef.current) clearTimeout(debounceRef.current);
		};
	}, [name, isEditing, editingAcronym]);

	const openAddModal = () => {
		setEditingAcronym(null);
		setName('');
		setDescription('');
		setModalOpen(true);
	};

	const openEditModal = (a: Acronym) => {
		setEditingAcronym(a);
		setName(a.name);
		setDescription(a.description);
		setModalOpen(true);
	};

	const handleClose = () => {
		setModalOpen(false);
		setEditingAcronym(null);
		setName('');
		setDescription('');
		setNameExists(false);
		setCheckingName(false);
		if (debounceRef.current) clearTimeout(debounceRef.current);
	};

	const canSubmit = name.trim() && description.trim() && !nameExists && !checkingName;

	const handleSubmit = async () => {
		if (!canSubmit) return;
		try {
			if (isEditing) {
				await acronymsApi.update(editingAcronym.id, {
					name: name.trim(),
					description: description.trim(),
				});
			} else {
				await acronymsApi.create({ name: name.trim(), description: description.trim() });
			}
			notify.success(
				isEditing ? 'Glossary entry saved' : 'Glossary entry added',
				name.trim(),
			);
		} catch {
			notify.error('The glossary entry was not saved');
		}
		handleClose();
		await fetchAcronyms();
	};

	const handleDelete = async () => {
		if (!confirmDelete) return;
		const response = await acronymsApi.delete(confirmDelete.id);
		if (response.ok) notify.success('Glossary entry deleted', confirmDelete.name);
		else notify.error('The glossary entry was not deleted');
		setConfirmDelete(null);
		await fetchAcronyms();
	};

	const hasAcronyms = acronyms.length > 0;

	return (
		<div className="rounded-lg border border-border bg-card p-5 shadow-sm">
			<div className="flex items-center justify-between">
				<div className="flex items-baseline gap-2">
					<h2 className="text-sm font-semibold text-foreground">Glossary</h2>
					<span className="text-sm text-muted-foreground">
						Define definitions for your account, department, or database context
					</span>
				</div>
				{hasAcronyms && (
					<Button
						theme={ButtonTheme.Soft}
						size={Size.REGULAR}
						type="button"
						onClick={openAddModal}
					>
						<Icon name={IconName.Plus} />
						Add
					</Button>
				)}
			</div>

			{loading ? (
				<div className="mt-4" role="status" aria-label="Loading glossary definitions">
					<SkeletonTable columns={3} rows={5} />
				</div>
			) : hasAcronyms ? (
				<div className="mt-4 overflow-visible rounded-md border border-border">
					<table className="w-full min-w-[28rem] text-left text-sm">
						<thead>
							<tr className={TABLE_THEAD_CLASSNAME}>
								<th className="px-3 py-2">Name</th>
								<th className="px-3 py-2">Description</th>
								<th className="w-10" />
							</tr>
						</thead>
						<tbody>
							{acronyms.map((a) => (
								<AcronymRow
									key={a.id}
									acronym={a}
									onEdit={openEditModal}
									onDelete={setConfirmDelete}
								/>
							))}
						</tbody>
					</table>
				</div>
			) : (
				<EmptyState
					variant={EmptyStateVariant.Inline}
					title="No Glossary Definitions Created Yet"
					action={{
						label: 'Add Definition',
						icon: IconName.Plus,
						onClick: openAddModal,
					}}
					className="mt-4 rounded-lg border border-dashed border-input bg-card/70"
				/>
			)}

			<ModalCreateNewItem
				open={modalOpen}
				onClose={handleClose}
				title={isEditing ? 'Edit Glossary Definition' : 'Add Glossary Definition'}
				submitLabel="Save"
				onSubmit={handleSubmit}
				canSubmit={Boolean(canSubmit)}
			>
				<div>
					<label className="mb-1.5 block text-sm font-medium text-foreground">Name</label>
					<input
						type="text"
						value={name}
						onChange={(e) => setName(e.target.value)}
						placeholder="Name"
						className={INPUT_CLASS}
						aria-invalid={nameExists || undefined}
					/>
					{nameExists && (
						<p className="mt-1 text-xs text-destructive-foreground">
							An acronym with this name already exists
						</p>
					)}
					{checkingName && name.trim() && (
						<p className="mt-1 text-xs text-muted-foreground">Checking name…</p>
					)}
				</div>
				<div>
					<label className="mb-1.5 block text-sm font-medium text-foreground">
						Description
					</label>
					<textarea
						value={description}
						onChange={(e) => setDescription(e.target.value)}
						placeholder="Add Short Description"
						rows={4}
						className={`resize-y ${TEXTAREA_CLASS}`}
					/>
				</div>
			</ModalCreateNewItem>

			<ConfirmModal
				open={confirmDelete !== null}
				title="Delete Acronym"
				message="Are you sure you want to delete this acronym? This action cannot be undone."
				onConfirm={handleDelete}
				onCancel={() => setConfirmDelete(null)}
			/>
		</div>
	);
};

const SettingsSection = ({
	title,
	subtitle,
	prompts,
	loading,
	onCreate,
	onUpdate,
	onDelete,
}: SettingsSectionProps) => {
	const hasPrompts = prompts.length > 0;
	const [editing, setEditing] = useState(false);

	const handleButtonClick = () => {
		setEditing(true);
	};

	const handleSave = async (content: string) => {
		const trimmed = content.trim();
		if (hasPrompts) {
			if (trimmed) {
				await onUpdate(prompts[0].id, trimmed);
			} else {
				await onDelete(prompts[0].id);
			}
		} else if (trimmed) {
			await onCreate(trimmed);
		}
		setEditing(false);
	};

	const handleCancel = () => {
		setEditing(false);
	};

	return (
		<div className="rounded-lg border border-border bg-card">
			<div className="flex items-center justify-between border-b border-border px-5 py-3.5">
				<div className="flex items-baseline gap-2">
					<h2 className="text-sm font-semibold text-foreground">{title}</h2>
					<span className="text-sm text-muted-foreground">{subtitle}</span>
				</div>
				<Button
					theme={ButtonTheme.Outline}
					size={Size.SMALL}
					type="button"
					onClick={handleButtonClick}
				>
					<Icon name={hasPrompts ? IconName.Pencil : IconName.Plus} />
					{hasPrompts ? 'Edit' : 'Add'}
				</Button>
			</div>

			{editing ? (
				<PromptEditor
					initialValue={hasPrompts ? prompts[0].content : ''}
					onSave={handleSave}
					onCancel={handleCancel}
				/>
			) : hasPrompts ? (
				<div className="space-y-3 p-4">
					<div className="rounded-lg border border-border bg-card p-4">
						<span className="mb-2 block text-xs font-semibold uppercase tracking-wide text-muted-foreground">
							Prompt
						</span>
						<p className="whitespace-pre-wrap wrap-anywhere text-sm leading-relaxed text-foreground">
							{prompts[0].content}
						</p>
					</div>
				</div>
			) : loading ? (
				<div
					className="space-y-3 rounded-b-lg bg-muted/40 p-4"
					role="status"
					aria-label="Loading custom prompts"
				>
					<SkeletonBlock className="h-3 w-20" />
					<SkeletonBlock variant={SkeletonVariant.RECTANGLE} className="h-24 w-full" />
				</div>
			) : (
				<EmptyState
					variant={EmptyStateVariant.Inline}
					icon={IconName.ChatBubble}
					title="No Prompt"
					className="rounded-b-lg bg-muted/40"
				/>
			)}
		</div>
	);
};

export function SemanticInputPage() {
	const [prompts, setPrompts] = useState<Prompt[]>([]);
	const [loading, setLoading] = useState(true);
	const [error, setError] = useState<string | null>(null);

	const fetchPrompts = useCallback(async () => {
		try {
			setError(null);
			const data = await promptsApi.get();
			setPrompts(data);
		} catch {
			setError('Failed to load custom prompts.');
		} finally {
			setLoading(false);
		}
	}, []);

	useEffect(() => {
		fetchPrompts();
	}, [fetchPrompts]);

	const handleCreate = async (content: string) => {
		try {
			setError(null);
			const created = await promptsApi.create({ content });
			setPrompts((prev) => [created, ...prev]);
			notify.success('Custom prompt added');
		} catch {
			setError('Failed to create custom prompt.');
		}
	};

	const handleUpdate = async (id: string, content: string) => {
		try {
			setError(null);
			const updated = await promptsApi.update(id, { content });
			setPrompts((prev) => prev.map((p) => (p.id === id ? updated : p)));
			notify.success('Custom prompt saved');
		} catch {
			setError('Failed to save custom prompt.');
		}
	};

	const handleDelete = async (id: string) => {
		try {
			setError(null);
			await promptsApi.delete(id);
			setPrompts((prev) => prev.filter((p) => p.id !== id));
			notify.success('Custom prompt deleted');
		} catch {
			setError('Failed to delete custom prompt.');
		}
	};

	return (
		<>
			{error ? (
				<div className="shrink-0 border-b border-destructive/30 bg-destructive/10 px-5 py-3 text-sm text-destructive-foreground">
					{error}
				</div>
			) : null}

			<main className="min-h-0 min-w-0 flex-1 overflow-y-auto bg-background px-5 py-5">
				<div className="w-full max-w-5xl space-y-5">
					<SettingsSection
						title="Custom Prompts"
						subtitle="Default prompt prefixes automatically applied to all user prompts in this account"
						prompts={prompts}
						loading={loading}
						onCreate={handleCreate}
						onUpdate={handleUpdate}
						onDelete={handleDelete}
					/>
					<AcronymsSection />
				</div>
			</main>
		</>
	);
}
