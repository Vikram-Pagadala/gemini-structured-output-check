# Roadmap / contribution ideas

These are contribution ideas; completed items are marked. Discuss scope before a major change.

1. **Implemented: contract coverage report.** Use `--coverage` to count present, absent, null and failed properties by contract pointer.
2. **Implemented: array bounds.** Optional minItems and maxItems enforce nonnegative integral inclusive limits on arrays, including nullable array unions.
3. **Help wanted: nested evaluation summary.** Aggregate failures by normalized JSON Pointer path (array indexes represented explicitly as a separate aggregate dimension) and finding code. Preserve existing per-record details; test escaping, repeated failures, and zero findings.
