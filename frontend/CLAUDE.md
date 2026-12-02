<!--
SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES.
All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

@AGENTS.md

## Frontend Rules

- **Formatting**: Prettier. **After editing ANY frontend file, ALWAYS run `pnpm format` (or `cd frontend && npx prettier --write <file>`) to auto-format it.** Never rely on manual formatting: let Prettier handle it. CI will reject unformatted code.
- **Linting**: ESLint. Fix all lint errors; do not disable rules without a comment explaining why.
- **Checks**: `pnpm typecheck`, `pnpm lint`, `pnpm test` and `pnpm build` must pass.
- **Components**: Arrow function components. No class components.
- **Styling**: Tailwind CSS 4. Do not write inline styles or separate CSS files for component styling. The theme is the Hopsworks one, defined once in `styles/globals.css` (light and dark, set by `lib/theme.ts` as Hopsworks sets it): use its tokens through Tailwind classes (`bg-card`, `text-muted-foreground`, `border-border`, `bg-primary`, `text-primary-strong` for green text, the `quartz-*` palette), never a colour of a component's own. Icons are Lucide, through `common/icons`.
- **Types**: TypeScript strict mode. No `any` without a comment. Types go in `/frontend/types`, enums in `/frontend/enums`.
- **API layer**: Use the `requests` wrapper from `frontend/api/requests.ts`; do not call axios directly. Base URL and error handling are already centralised there.
