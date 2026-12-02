// SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES.
// All rights reserved.
// SPDX-License-Identifier: Apache-2.0

import type { GraphStep } from '@/types/chat';
import { Icon, IconName } from '@/common/icons';
import { SqlBlock } from '@/common/SqlBlock';
import { Spinner } from '@/common/Spinner';

type ThinkingMessageProps = {
	steps: GraphStep[];
	/**
	 * The validated query the agent is running, shown while it executes.
	 * Replaced in place if execution fails and the query is rebuilt, so a run
	 * that retries doesn't stack up discarded attempts.
	 */
	liveSql?: string | null;
};

/**
 * The answer while it is worked on, as the factory chat shows Claude working:
 * each step done as a card with its check, the current one with a spinner,
 * the query once it runs.
 */
export const ThinkingMessage = ({ steps, liveSql }: ThinkingMessageProps) => {
	const activeStep = [...steps].reverse().find((s) => s.status === 'active');
	const completedSteps = steps.filter((s) => s.status === 'completed');

	return (
		<div className="flex min-w-0 flex-col gap-2" role="status" aria-label="Answering">
			{completedSteps.map((step, i) => (
				<StepCard key={`${step.node}-${i}`} step={step} done />
			))}
			{activeStep && <StepCard step={activeStep} done={false} />}
			{/* Below the active step, not above it: the query is cleared for
			    execution by the step currently showing, so rendering it higher
			    up would read as having happened first. */}
			{liveSql && <SqlBlock sql={liveSql} label="SQL being run" />}
			{activeStep == null && (
				<p className="flex items-center gap-2 text-xs text-muted-foreground">
					<Spinner className="size-3.5 text-primary" />
					Working
				</p>
			)}
		</div>
	);
};

const StepCard = ({ step, done }: { step: GraphStep; done: boolean }) => (
	<div className="flex items-start gap-2 rounded-md border border-border bg-card px-2.5 py-1.5 text-xs">
		{done ? (
			<Icon name={IconName.Check} className="mt-0.5 size-3.5 shrink-0 text-primary" />
		) : (
			<Spinner className="mt-0.5 size-3.5 shrink-0 text-primary" />
		)}
		<span className="min-w-0 flex-1">
			<span className="font-medium text-foreground">{step.label}</span>
			{step.thought && <span className="block text-muted-foreground">{step.thought}</span>}
		</span>
	</div>
);
