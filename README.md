# Gemini Structured Output Check

A lightweight, offline contract checker for saved JSON responses and NDJSON evaluation batches. Find missing fields, wrong types, unexpected fields, or values outside an enumeration before the output reaches downstream data pipelines. Python standard library only; no API key or model call.

**Independent, unofficial project.** Not affiliated with or endorsed by Google or Gemini.

## Why this exists

The [official Gemini structured outputs guide](https://ai.google.dev/gemini-api/docs/structured-output) explains schema-constrained generation and the use of JSON Schema, Pydantic, and Zod. Local validation is useful when replaying saved outputs, testing application contracts or checking regressions. A structural pass does not establish semantic correctness.

## Quick start

Requires Python 3.10+; from a clone of this repository:

```sh
python output_check.py examples/contract.json examples/passing.json
python output_check.py examples/contract.json examples/batch.ndjson --ndjson
python output_check.py examples/contract.json examples/batch.ndjson --ndjson --json > report.json
python -m unittest discover -s tests -v
```

The clean fixture prints:

```text
Checked 1 record(s): 1 passed, 0 failed, 0 finding(s).
```

The synthetic NDJSON fixture intentionally exercises invalid responses:

```text
Checked 3 record(s): 1 passed, 2 failed, 5 finding(s).
record 2 "/confidence": type: expected number
record 2 "/priority": enum: value is outside the declared enum
record 2 "/tags/1": type: expected string
record 3 "/priority": required: required property missing
record 3 "/extra": additional-property: property is not declared
```

A report written using shell redirection remains useful even when the exit status is 1.

## Check your own output

1. Save the JSON text of a generation response (not the complete SDK or HTTP wrapper) in a local file. For a batch, save one complete JSON value per physical line.
2. Create a contract using the supported subset below.
3. Run the CLI with contract and response paths.
4. Inspect findings and independently verify content before accepting results.

Contract example:

```json
{
  "type": "object",
  "properties": {
    "ticket_id": {"type": "string"},
    "priority": {"type": "string", "enum": ["low", "normal", "high"]},
    "tags": {"type": "array", "items": {"type": "string"}}
  },
  "required": ["ticket_id", "priority"],
  "additionalProperties": false
}
```

### Deliberately limited subset

| Keyword | Local behavior |
| --- | --- |
| type | string or nonempty unique array of supported types: object, array, string, number, integer, boolean, null |
| properties | nested schemas for named object fields |
| required | unique list of declared object field names |
| additionalProperties | boolean only; defaults to true |
| items | required single schema when array is a declared type |
| minItems, maxItems | optional inclusive nonnegative integer array lengths (integral JSON numbers accepted, booleans rejected); minItems must not exceed maxItems |
| enum | nonempty list of JSON values, using JSON-aware equality (true is distinct from 1) |
| title, description, $schema | optional text metadata, not assertions |

For an array union, the bounds apply only to array values, not to other declared types such as null. Too-short or too-long arrays produce a `min-items` or `max-items` finding at the array path; item validation still runs.

Unsupported keywords (including references, numeric/string bounds, combinators, patterns, and custom formats) are rejected instead of ignored. This is not a complete JSON Schema implementation, a Gemini API schema validator, or a guarantee that the provider accepts the same schema. Use a complete JSON Schema validator for full standards compliance. Duplicate JSON keys, NaN/Infinity and unpaired Unicode surrogates are rejected; numeric decimals are parsed without binary floating-point coercion. Integral numeric values such as 1.0 match integer. Each file is capped at 2 MiB, document nesting at 64 levels. Blank NDJSON lines are ignored and finding record numbers refer to physical input lines. Malformed individual records are reported as failures.

### Reporting and exit codes

Human output is limited by --max-findings (default 20). --json lists every record and its findings. Paths use JSON Pointer escaping; an empty path in JSON means the root. Reports omit record values but can contain field names, including unexpected ones. Inspect them for privacy before sharing.

- 0: every supplied record passes.
- 1: at least one record has invalid JSON or does not satisfy the contract.
- 2: unsupported/malformed contract, unreadable input, empty NDJSON, or invalid CLI option.

No uploads, paid generation, model authentication, downloads or schema dereferencing. Tests use synthetic fixtures.

### Property coverage

Add `--coverage` for aggregate counts in either output format:

```sh
python output_check.py examples/contract.json examples/batch.ndjson --ndjson --coverage --json
```

The `coverage` keys are sorted JSON Pointers **into the contract**, so all
array items share one path. For example, `/properties/assigned_to` is optional
and absent in all three example records. A property is counted once per
containing object. An absent parent or an unparseable line provides no child
observations. Explicit nulls count as both present and null.

`failed` counts occurrences that failed validation (including invalid children)
once each, plus missing required properties. A failure can count at more than
one level, so these numbers need not sum to the finding count. No response
values are included in coverage. Omitting the flag keeps the original report.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [ROADMAP.md](ROADMAP.md), and [SECURITY.md](SECURITY.md). MIT licensed.
