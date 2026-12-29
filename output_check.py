"""Validate saved JSON or NDJSON model outputs against a small local contract."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

MAX_BYTES = 2 * 1024 * 1024
MAX_DEPTH = 64
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
KEYWORDS = {"type", "properties", "required", "enum", "items", "additionalProperties",
            "minItems", "maxItems", "title", "description", "$schema"}


class ContractError(ValueError):
    """Invalid or unsupported contract."""


class ParseError(ValueError):
    """Invalid strict JSON."""


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ParseError("duplicate JSON object key")
        result[key] = value
    return result


def invalid_constant(_):
    raise ParseError("non-standard JSON constant")


def reject_surrogates(value, depth=0):
    if depth > MAX_DEPTH:
        raise ParseError("document nesting exceeds 64 levels")
    if isinstance(value, str):
        if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise ParseError("unpaired Unicode surrogate")
    elif isinstance(value, dict):
        for key, child in value.items():
            reject_surrogates(key, depth + 1)
            reject_surrogates(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            reject_surrogates(child, depth + 1)


def parse_json(text):
    try:
        value = json.loads(text, object_pairs_hook=strict_object, parse_float=Decimal,
                           parse_constant=invalid_constant)
        reject_surrogates(value)
        return value
    except (ValueError, RecursionError, ArithmeticError) as error:
        raise ParseError("invalid strict JSON" if type(error) is not ParseError
                         else str(error)) from None


def read_text(path):
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ParseError("file exceeds 2 MiB")
    return data.decode("utf-8")


def pointer(path, child):
    return path + "/" + str(child).replace("~", "~0").replace("/", "~1")


def format_path(path):
    return path or "<root>"


def declared_types(schema):
    types = schema["type"]
    return {types} if isinstance(types, str) else set(types)


def check_schema(schema, path="", depth=0):
    """Fail closed on unsupported keywords rather than falsely passing a contract."""
    def fail(message):
        raise ContractError(f"{format_path(path)}: {message}")
    if depth > MAX_DEPTH:
        fail("contract nesting exceeds 64 levels")
    if not isinstance(schema, dict):
        fail("expected schema object")
    if schema.keys() - KEYWORDS:
        fail("unsupported keyword(s): " + ", ".join(sorted(schema.keys() - KEYWORDS)))
    spec = schema.get("type")
    types = [spec] if isinstance(spec, str) else spec
    if (not isinstance(types, list) or not types
            or any(not isinstance(t, str) or t not in TYPES for t in types)
            or len(set(types)) != len(types)):
        fail("type must be a supported type or non-empty unique type list")
    for key in ("title", "description", "$schema"):
        if key in schema and not isinstance(schema[key], str):
            fail(f"{key} must be text")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        fail("enum must be a non-empty array")
    for key in ("properties", "required", "additionalProperties"):
        if key in schema and "object" not in types:
            fail(f"{key} requires object type")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        fail("properties must be an object")
    required = schema.get("required", [])
    if (not isinstance(required, list) or any(not isinstance(k, str) for k in required)
            or len(set(required)) != len(required)):
        fail("required must be an array of unique strings")
    if set(required) - properties.keys():
        fail("required names must be declared in properties")
    if "additionalProperties" in schema and type(schema["additionalProperties"]) is not bool:
        fail("additionalProperties must be true or false")
    if "items" in schema and "array" not in types:
        fail("items requires array type")
    if "array" in types and "items" not in schema:
        fail("array type requires an items schema")
    for key in ("minItems", "maxItems"):
        if key in schema:
            if "array" not in types:
                fail(f"{key} requires array type")
            if not matches_type(schema[key], "integer") or schema[key] < 0:
                fail(f"{key} must be a nonnegative integer")
    if "minItems" in schema and "maxItems" in schema and schema["minItems"] > schema["maxItems"]:
        fail("minItems must not exceed maxItems")
    for key, child in properties.items():
        check_schema(child, pointer(pointer(path, "properties"), key), depth + 1)
    if "items" in schema:
        check_schema(schema["items"], pointer(path, "items"), depth + 1)


def numeric(value):
    return type(value) is int or isinstance(value, Decimal)


def matches_type(value, kind):
    if kind == "integer":
        return numeric(value) and (type(value) is int or value == value.to_integral_value())
    if kind == "number":
        return numeric(value)
    return {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "boolean": type(value) is bool,
        "null": value is None,
    }.get(kind, False)


def json_equal(a, b):
    # bool is not a number in JSON; Python's True == 1 is not appropriate.
    if numeric(a) and numeric(b):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return a == b


def validate(value, schema, path="", *, counts=None, schema_path=""):
    """Return deterministic findings containing paths, not record values."""
    findings = []

    def add(code, message, at=path):
        findings.append({"path": at, "code": code, "message": message})

    types = declared_types(schema)
    if not any(matches_type(value, kind) for kind in types):
        add("type", "expected " + " or ".join(sorted(types)))
        return findings
    if "enum" in schema and not any(json_equal(value, x) for x in schema["enum"]):
        add("enum", "value is outside the declared enum")
    if isinstance(value, dict):
        if counts is not None:
            counts[schema_path]["objects"] += 1
        properties = schema.get("properties", {})
        for key in sorted(set(schema.get("required", [])) - value.keys()):
            add("required", "required property missing", pointer(path, key))
        for key in sorted(value):
            if key in properties:
                field = pointer(schema_path + "/properties", key) if counts is not None else ""
                errors = validate(value[key], properties[key], pointer(path, key),
                                  counts=counts, schema_path=field)
                if counts is not None:
                    counts[field]["present"] += 1
                    counts[field]["null"] += value[key] is None
                    counts[field]["failed"] += bool(errors)
                findings.extend(errors)
            elif schema.get("additionalProperties", True) is False:
                add("additional-property", "property is not declared", pointer(path, key))
    elif isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            add("min-items", "array contains fewer items than minItems")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            add("max-items", "array contains more items than maxItems")
        for index, element in enumerate(value):
            findings.extend(validate(element, schema["items"], pointer(path, index),
                                     counts=counts, schema_path=schema_path + "/items"))
    return findings


def property_coverage(schema, counts):
    """Report one row per declared property, even if it never occurred."""
    fields = {}

    def visit(spec, path):
        required = set(spec.get("required", []))
        for name, child in spec.get("properties", {}).items():
            field = pointer(path + "/properties", name)
            row = counts[field]
            absent = counts[path]["objects"] - row["present"]
            fields[field] = {
                "required": name in required,
                "present": row["present"],
                "absent": absent,
                "null": row["null"],
                "failed": row["failed"] + (absent if name in required else 0),
            }
            visit(child, field)
        if "items" in spec:
            visit(spec["items"], path + "/items")

    visit(schema, "")
    return dict(sorted(fields.items()))


def audit(schema, source, ndjson=False, *, coverage=False):
    check_schema(schema)
    records = [(index, line) for index, line in enumerate(source.split("\n"), 1)
               if line.strip()] if ndjson else [(1, source)]
    if not records:
        raise ParseError("NDJSON input has no nonblank records")
    counts = defaultdict(Counter) if coverage else None
    rows = []
    for number, text in records:
        try:
            findings = validate(parse_json(text), schema, counts=counts)
        except ParseError as error:
            findings = [{"path": "", "code": "json", "message": str(error)}]
        rows.append({"record": number, "valid": not findings, "findings": findings})
    passed = sum(row["valid"] for row in rows)
    report = {"records": len(rows), "passed": passed, "failed": len(rows) - passed,
              "findings": sum(len(row["findings"]) for row in rows),
              "results": rows}
    if coverage:
        report["coverage"] = property_coverage(schema, counts)
    return report


def render(report, limit):
    lines = [f'Checked {report["records"]} record(s): {report["passed"]} passed, '
             f'{report["failed"]} failed, {report["findings"]} finding(s).']
    shown = 0
    for row in report["results"]:
        for finding in row["findings"]:
            if shown >= limit:
                break
            path = json.dumps(format_path(finding["path"]), ensure_ascii=True)
            lines.append(f'record {row["record"]} {path}: '
                         f'{finding["code"]}: {finding["message"]}')
            shown += 1
        if shown >= limit:
            break
    if report["findings"] > shown:
        lines.append(f'{report["findings"] - shown} more finding(s); use --json for details.')
    if "coverage" in report:
        lines.append("Property coverage (contract pointers):")
        for field, counts in report["coverage"].items():
            kind = "required" if counts["required"] else "optional"
            lines.append(f'{json.dumps(field)} ({kind}): present={counts["present"]} '
                         f'absent={counts["absent"]} null={counts["null"]} failed={counts["failed"]}')
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schema", help="JSON contract (supported subset)")
    parser.add_argument("responses", help="file of saved generation outputs")
    parser.add_argument("--ndjson", action="store_true", help="one response per nonblank line")
    parser.add_argument("--json", action="store_true", help="emit full machine-readable report")
    parser.add_argument("--coverage", action="store_true", help="include property counts by contract path")
    parser.add_argument("--max-findings", type=int, default=20, help="human output limit")
    args = parser.parse_args(argv)
    if args.max_findings < 0:
        parser.error("--max-findings must be nonnegative")
    try:
        schema = parse_json(read_text(args.schema))
        report = audit(schema, read_text(args.responses), args.ndjson, coverage=args.coverage)
    except (ContractError, ParseError, OSError, UnicodeError, RecursionError) as error:
        # Encode user-controlled schema paths and keyword names before terminal output.
        message = str(error) if type(error) in (ContractError, ParseError) else type(error).__name__
        print("Input error: " + json.dumps(message, ensure_ascii=True), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, indent=2) if args.json
          else render(report, args.max_findings))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
