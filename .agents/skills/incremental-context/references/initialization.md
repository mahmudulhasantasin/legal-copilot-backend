# Initialization checklist

## Inventory
- [ ] Confirm repository root and monorepo boundaries.
- [ ] Read root instructions and ignore rules.
- [ ] Record Git status before analysis.
- [ ] Identify manifests, lockfiles, build tools, runtimes, and deployment files.
- [ ] Exclude generated, vendor, binary, cache, and secret files.

## Architecture discovery
- [ ] Identify executable entry points.
- [ ] Identify apps, services, packages, and major domains.
- [ ] Trace representative request/event/data flows.
- [ ] Identify routes/controllers/handlers and service layers.
- [ ] Identify models, schemas, migrations, persistence and caches.
- [ ] Identify authn/authz and validation boundaries.
- [ ] Identify external APIs, queues, scheduled jobs and integrations.
- [ ] Identify tests and how to run focused checks.
- [ ] Identify build, CI, deployment and runtime configuration.

## Context quality
- [ ] Every important claim is supported by a path, symbol, config, or test.
- [ ] Uncertain relationships are labeled as inferred.
- [ ] No secrets or private data are copied.
- [ ] File map is navigational, not an exhaustive prose dump.
- [ ] Dependency graph contains only verified or explicitly inferred edges.
- [ ] JSON files parse successfully.
- [ ] Existing documentation was merged safely.
- [ ] Initialization is marked complete only after validation.
