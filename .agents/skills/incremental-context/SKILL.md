---
name: incremental-context
description: Maintains reusable project understanding and performs Git-aware, dependency-aware incremental code retrieval. Use for first-time repository onboarding, feature implementation, debugging, refactoring, code review, architecture changes, and context maintenance in any language or stack.
---

# Incremental Codebase Context

## Mission

Use **one-time project understanding followed by incremental, evidence-based retrieval**. Reduce repeated broad reading without sacrificing correctness.

This skill is stack-agnostic. Detect the actual languages, frameworks, build systems, package managers, and repository conventions. Never assume Python, JavaScript, or a specific framework.

## Modes

Choose exactly one mode per task:

### INITIALIZATION_MODE
Use when `.context-engine/metadata.json` is missing, `initialization_status` is not `complete`, core context documents are missing/placeholder, or the user explicitly requests a full re-analysis.

### INCREMENTAL_MODE
Use when the context is initialized and sufficiently fresh. Reuse it, inspect Git changes, and retrieve only task-relevant code plus required dependencies/contracts/tests.

### REPAIR_CONTEXT_MODE
Use when context files contradict source code, metadata is invalid, an index is stale, or a structural change has made part of the map unreliable. Repair only affected context sections unless the user asks for a full rebuild.

## Non-negotiable safety rules

1. Never blindly read every source file on every task.
2. Never assume cached context is correct without checking freshness and relevant source evidence.
3. Never reset, stash, clean, checkout, or discard user changes.
4. Never overwrite existing user documentation without reviewing and merging it.
5. Never edit application source during initialization unless explicitly requested.
6. Never run migrations, install dependencies, destructive commands, or broad auto-fixers without explicit authorization.
7. Never include secrets, credentials, tokens, private keys, `.env` values, or personal data in context.
8. If Git or Serena is unavailable, explain the limitation and use a safe fallback.
9. Correctness, security, and compatibility take priority over minimizing reads.
10. Do not claim that a script, MCP server, test, or installation succeeded unless you observed the result.

## Required task protocol

### Step 1 — Establish repository boundary
- Confirm the actual workspace/repository root.
- Inspect root-level instructions and existing context.
- Do not assume the current working directory is the repository root.
- Respect nested project boundaries and monorepo packages.

### Step 2 — Read existing knowledge first
Read:
- root `AGENTS.md` and relevant applicable instruction files;
- `.context-engine/metadata.json`;
- `.context-engine/PROJECT_CONTEXT.md`;
- `.context-engine/project_map.md`;
- only the relevant sections of `.context-engine/architecture.md`.

If a document is absent, do not pretend it exists.

### Step 3 — Detect changes before source reading
Use Git safely:
- `git status --short --untracked-files=all`
- `git diff --name-status`
- `git diff --cached --name-status`
- inspect relevant diffs for changed tracked files.
- detect untracked and deleted files.
- if needed, compare current HEAD with `last_analyzed_commit`.

Do not use `git diff` as the only source of truth: untracked files are not included. Do not treat user changes as agent changes. Never stage or commit unless asked.

If the helper exists, run:
`python .context-engine/tools/context_engine.py status`

If Git is unavailable, use a conservative inventory and clearly state that change history could not be determined.

### Step 4 — Build a task-specific retrieval plan
Translate the user request into:
- target behavior / feature;
- likely entry points;
- relevant modules;
- affected data/API contracts;
- callers and callees;
- tests;
- configuration and deployment concerns.

Start with project_map and file_index. Do not open every file.

### Step 5 — Retrieve symbols and dependencies
Prefer Serena semantic tools when connected:
- activate the current project if required;
- inspect file symbols/structure;
- find symbol definitions;
- find references/callers;
- retrieve only relevant symbol bodies or code ranges.

Use language-native alternatives when useful:
- Python: AST, language server, import/reference search;
- TypeScript/JavaScript: TypeScript language service, imports, references;
- Java: language server / IDE symbol search;
- C/C++: clangd / compile database;
- other stacks: available language server, compiler, framework tooling, or precise text search.

If Serena is unavailable, use targeted `rg`/`grep`, IDE search, and narrow file reads. Do not fabricate Serena results.

### Step 6 — Expand retrieval when required
Read more unchanged code when:
- a called function's behavior is unknown;
- a contract/schema/interface may be affected;
- security or authorization boundaries are involved;
- a migration or persistence behavior is involved;
- a test reveals an unexpected dependency;
- the context conflicts with source;
- the task crosses module boundaries.

Record why the scope expanded. Never stop at a symbol name if its behavior is necessary.

### Step 7 — Implement and validate
Before editing:
- identify exact files and intended changes;
- inspect existing user diffs;
- preserve local conventions;
- avoid unrelated refactors.

After editing:
- inspect the resulting diff;
- run focused tests/checks first;
- run broader checks when risk or scope warrants;
- report tests not run and why.

### Step 8 — Maintain context
Update context only when evidence supports a meaningful change:
- new/removed modules or entry points;
- changed architecture or module boundaries;
- changed APIs, schemas, events, or important contracts;
- changed dependencies/build/runtime;
- changed security/authentication model;
- important conventions or decisions.

Routine function-body changes usually do not require rewriting architecture docs.

Update:
- `PROJECT_CONTEXT.md`: concise high-level facts and constraints;
- `architecture.md`: verified structural flows and decisions;
- `project_map.md`: navigation and module ownership;
- `file_index.json`: refresh using helper;
- `dependency_graph.json`: update affected nodes/edges only when verified;
- `metadata.json`: freshness, commit, timestamps, stale status.

Do not mark initialization complete until all required context has been reviewed. If context is only partially refreshed, mark the affected area stale.

## INITIALIZATION_MODE procedure

1. Inspect repository root, Git status, existing instructions, ignore rules, and existing docs.
2. Inventory top-level directories and file types. Exclude vendor/build/cache/generated/binary folders. Do not dump huge source files into context.
3. Detect stack from manifests and configuration (examples: `pyproject.toml`, `requirements*.txt`, `package.json`, lockfiles, `pom.xml`, `build.gradle`, `Cargo.toml`, `go.mod`, solution/project files, Docker files).
4. Identify entry points, apps/services, routing, domain modules, models/schemas, persistence, integrations, configuration, tests, build and deployment.
5. Use Serena to inspect symbols/references where available. If not available, use language-aware tooling and targeted search.
6. Build a verified module dependency map. Label inferred/uncertain edges.
7. Create `.context-engine/` files from templates if absent. If files already exist, review and merge; do not overwrite blindly.
8. Populate all documents with concise, actionable facts and source paths. Cite paths and symbol names internally in the docs.
9. Generate/refresh `file_index.json` with the helper.
10. Validate links/paths, JSON syntax, and key claims against source.
11. Record baseline commit and last analyzed commit only after analysis. Set `initialization_status` to `complete` only if all core documents are meaningfully populated and verified.
12. Do not modify application source code in this mode unless explicitly requested.

## INCREMENTAL_MODE procedure

1. Read compact context.
2. Detect Git changes before opening source.
3. Classify changes: user-uncommitted, committed since baseline, untracked, deleted, renamed.
4. Map task intent to candidate modules using project_map and file_index.
5. Retrieve changed files and relevant symbols/callers/contracts/tests.
6. Expand only when correctness requires it.
7. Implement, test, and inspect diff.
8. Refresh index and context sections affected by structural changes.
9. Update `last_analyzed_commit` only when the relevant repository state has been reviewed. Do not silently claim full context freshness if unrelated changes remain unanalyzed.

## Expected final report

For implementation/debugging tasks, briefly report:
- mode used;
- changed files;
- relevant context/symbols inspected;
- tests/checks run and results;
- context files updated or why not;
- known gaps or unverified assumptions.

For initialization, report:
- detected stack and repository shape;
- created/updated documentation;
- Serena availability;
- known unknowns;
- initialization status (`complete` or `partial`).
