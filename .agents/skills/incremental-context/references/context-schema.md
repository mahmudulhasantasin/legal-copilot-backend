# Context data conventions

## file_index.json
A generated list of relevant repository files. Each entry should include:
- `path` (repository-relative, POSIX separators)
- `extension`
- `size_bytes`
- `sha256`
- `modified_at` (UTC ISO-8601)

Do not index secrets, generated/vendor directories, or large binary artifacts.

## dependency_graph.json
- `nodes`: modules/packages/services, with stable path/name identifiers.
- `edges`: directed dependency relationships with `from`, `to`, `kind`, and `evidence`.
- `kind`: import, call, API, event, data, build, or other explicit relationship.
- `evidence`: source path and symbol/config reference.
- mark inferred relationships with `confidence: "inferred"`.

## metadata.json
Track schema/engine version, initialization state, baseline/last analyzed commit, timestamps, counts, and stale status.

Metadata is advisory. Always verify relevant source before relying on it.
