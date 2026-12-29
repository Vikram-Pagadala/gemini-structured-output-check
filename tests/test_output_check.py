import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from output_check import (audit, check_schema, ContractError, parse_json,
                          ParseError, validate)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "examples/contract.json").read_text())


class ContractTests(unittest.TestCase):
    def test_optional_coverage(self):
        schema = {
            "type": "object",
            "required": ["id"],
            "properties": {
                "tag": {"type": ["string", "null"]},
                "id": {"type": "integer"},
                "note": {"type": "string"},
            },
        }
        lines = ['{"id":1,"tag":"private example"}', '{"id":2,"tag":null}',
                 '{"id":3,"tag":9}', '{}', 'invalid', 'null']
        source = "\n".join(lines)
        report = audit(schema, source, True, coverage=True)
        counts = report.pop("coverage")
        self.assertEqual(report, audit(schema, source, True))
        self.assertEqual(list(counts), ["/properties/id", "/properties/note", "/properties/tag"])
        self.assertEqual(counts["/properties/tag"], {
            "required": False, "present": 3, "absent": 1, "null": 1, "failed": 1,
        })
        self.assertEqual(counts["/properties/note"]["absent"], 4)
        self.assertTrue(counts["/properties/id"]["required"])
        self.assertEqual(counts["/properties/id"]["failed"], 1)
        self.assertNotIn("private example", json.dumps(counts))
        reverse = audit(schema, "\n".join(reversed(lines)), True, coverage=True)
        self.assertEqual(json.dumps(counts), json.dumps(reverse["coverage"]))

    def test_nested_coverage_per_containing_object(self):
        item = {"type": "object", "properties": {"a/b~": {"type": "integer"}}}
        schema = {"type": "object", "properties": {
            "rows": {"type": "array", "items": item},
        }}
        source = '{}\n{"rows":[{"a/b~":null},{},{"a/b~":true}]}\n{"rows":[]}'
        counts = audit(schema, source, True, coverage=True)["coverage"]
        self.assertEqual(counts["/properties/rows/items/properties/a~1b~0"], {
            "required": False, "present": 2, "absent": 1, "null": 1, "failed": 2,
        })
        self.assertEqual(counts["/properties/rows"]["failed"], 1)

    def test_coverage_cli(self):
        args = [sys.executable, str(ROOT / "output_check.py"), str(ROOT / "examples/contract.json"),
                str(ROOT / "examples/batch.ndjson"), "--ndjson", "--coverage"]
        human = subprocess.run(args, text=True, capture_output=True)
        machine = subprocess.run([*args, "--json"], text=True, capture_output=True)
        self.assertEqual((human.returncode, machine.returncode), (1, 1))
        self.assertIn('"/properties/assigned_to"', human.stdout)
        self.assertNotIn("A001", human.stdout + machine.stdout)
        field = json.loads(machine.stdout)["coverage"]["/properties/assigned_to"]
        self.assertEqual(field["absent"], 3)

    def test_clean(self):
        report = audit(SCHEMA, (ROOT / "examples/passing.json").read_text())
        self.assertEqual((report["passed"], report["findings"]), (1, 0))

    def test_batch(self):
        report = audit(SCHEMA, (ROOT / "examples/batch.ndjson").read_text(), True)
        self.assertEqual((report["records"], report["failed"], report["findings"]), (3, 2, 5))
        self.assertEqual([x["code"] for x in report["results"][1]["findings"]],
                         ["type", "enum", "type"])

    def test_unknown_keyword_not_ignored(self):
        with self.assertRaises(ContractError):
            check_schema({"type": "string", "pattern": "^x$"})

    def test_malformed_schema(self):
        for schema in ({"type": []}, {"type": ["string", "string"]}, {"type": "object", "required": ["bad"]},
                       {"type": "object", "additionalProperties": {}}, {"type": "array"}, {"type": "number", "enum": []},
                       {"type": "string", "properties": {}}, {"type": "object", "required": [42]}):
            with self.subTest(schema=schema), self.assertRaises(ContractError):
                check_schema(schema)

    def test_numeric_semantics(self):
        self.assertFalse(validate(parse_json("1.0"), {"type": "integer"}))
        self.assertTrue(validate(True, {"type": "integer"}))
        self.assertTrue(validate(parse_json("1.2"), {"type": "integer"}))
        self.assertFalse(validate(parse_json("1e9999"), {"type": "number"}))

    def test_enum_type_identity(self):
        self.assertTrue(validate(True, {"type": ["integer", "boolean"], "enum": [1]}))
        self.assertFalse(validate(parse_json("1.0"), {"type": "integer", "enum": [1]}))
        self.assertTrue(validate({"a": True}, {"type": "object", "enum": [{"a": 1}]}))

    def test_null_union(self):
        for value in (None, "ok"):
            self.assertEqual(validate(value, {"type": ["string", "null"]}), [])
        self.assertTrue(validate(0, {"type": ["string", "null"]}))

    def test_array_bounds_exact_and_empty(self):
        schema = {"type": "array", "items": {"type": "number"},
                  "minItems": 1, "maxItems": 2}
        check_schema(schema)
        for value in ([1], [1, 2]):
            self.assertEqual(validate(value, schema), [])
        self.assertEqual([f["code"] for f in validate([], schema)], ["min-items"])
        self.assertEqual([f["code"] for f in validate([1, 2, 3], schema)], ["max-items"])
        for limit in ("minItems", "maxItems"):
            zero = {"type": "array", "items": {"type": "number"}, limit: 0}
            self.assertFalse(validate([], zero))
        self.assertTrue(validate([1], {**schema, "minItems": 0, "maxItems": 0}))

    def test_nullable_array_bounds_and_children(self):
        schema = {"type": "object", "properties": {
            "items/~": {"type": ["array", "null"], "items": {"type": "string"},
                        "minItems": 1, "maxItems": 1}}}
        check_schema(schema)
        self.assertEqual(validate({"items/~": None}, schema), [])
        self.assertEqual(validate({"items/~": ["ok"]}, schema), [])
        self.assertEqual([(f["code"], f["path"]) for f in
                          validate({"items/~": ["ok", 22]}, schema)],
                         [("max-items", "/items~1~0"), ("type", "/items~1~0/1")])
        self.assertEqual([f["code"] for f in validate({"items/~": True}, schema)], ["type"])

    def test_invalid_array_bounds_rejected(self):
        base = {"type": "array", "items": {"type": "string"}}
        for keyword in ("minItems", "maxItems"):
            for bad in (-1, True, "2", None, parse_json("1.5")):
                with self.subTest(keyword=keyword, bad=bad), self.assertRaisesRegex(
                        ContractError, keyword + " must be a nonnegative integer"):
                    check_schema({**base, keyword: bad})
            with self.assertRaisesRegex(ContractError, keyword + " requires array type"):
                check_schema({"type": "string", keyword: 1})
        with self.assertRaisesRegex(ContractError, "minItems must not exceed maxItems"):
            check_schema({**base, "minItems": 2, "maxItems": 1})

    def test_array_bounds_accept_integral_json_numbers(self):
        schema = parse_json('{"type":"array","items":{"type":"integer"},'
                            '"minItems":1.0,"maxItems":2e0}')
        check_schema(schema)
        self.assertEqual(validate([1], schema), [])
        self.assertTrue(validate([1, 2, 3], schema))

    def test_pointer_escape(self):
        schema = {"type": "object", "properties": {"a/~": {"type": "array", "items": {"type": "number"}}}}
        self.assertEqual(validate({"a/~": ["wrong"]}, schema)[0]["path"], "/a~1~0/0")

    def test_strict_parse(self):
        for text in ('{"x":1,"x":2}', 'NaN', 'Infinity', 'not JSON', '"\\ud800"'):
            with self.subTest(text=text), self.assertRaises(ParseError):
                parse_json(text)

    def test_ndjson_uses_physical_lines(self):
        report = audit({"type": "string"}, '"first"\n\n"one\u2028two"\nwrong\n', True)
        self.assertEqual([r["record"] for r in report["results"]], [1, 3, 4])
        self.assertEqual((report["passed"], report["failed"]), (2, 1))

    def test_empty_ndjson(self):
        with self.assertRaises(ParseError):
            audit({"type": "string"}, "\n\n", True)

    def test_nested_schema_checks(self):
        with self.assertRaises(ContractError):
            check_schema({"type": "array", "items": {"type": "string", "unsupported": 1}})

    def test_optional_properties_and_default_unknown(self):
        schema = {"type": "object", "properties": {"optional": {"type": "string"}}}
        check_schema(schema)
        self.assertFalse(validate({"extra": 1}, schema))


class CliTests(unittest.TestCase):
    def run_cli(self, schema, records, *flags):
        return subprocess.run([sys.executable, str(ROOT / "output_check.py"), str(schema),
                               str(records), *flags], capture_output=True, text=True)

    def test_cli_pass_and_fail(self):
        s = ROOT / "examples/contract.json"
        result = self.run_cli(s, ROOT / "examples/passing.json")
        self.assertEqual(result.returncode, 0)
        self.assertIn("1 passed", result.stdout)
        result = self.run_cli(s, ROOT / "examples/batch.ndjson", "--ndjson", "--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["findings"], 5)

    def test_cli_array_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            schema, records = Path(tmp) / "contract.json", Path(tmp) / "responses.ndjson"
            schema.write_text('{"type":"array","items":{"type":"string"},"minItems":1,"maxItems":1}')
            records.write_text('[]\n["ok"]\n["a","b"]\n')
            result = self.run_cli(schema, records, "--ndjson", "--json")
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertEqual((report["passed"], report["failed"]), (1, 2))
            self.assertEqual([r["findings"] for r in report["results"]][1], [])
            self.assertEqual([r["findings"][0]["code"] for r in report["results"] if not r["valid"]],
                             ["min-items", "max-items"])
            schema.write_text('{"type":"array","items":{"type":"string"},"maxItems":true}')
            self.assertEqual(self.run_cli(schema, records, "--ndjson").returncode, 2)

    def test_cli_limit(self):
        result = self.run_cli(ROOT / "examples/contract.json", ROOT / "examples/batch.ndjson",
                              "--ndjson", "--max-findings", "0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("5 more finding", result.stdout)
        self.assertNotIn("record 2", result.stdout)

    def test_cli_input_error_and_value_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong.json"
            path.write_text('{"type":"bogus"}')
            result = self.run_cli(path, ROOT / "examples/passing.json")
            self.assertEqual(result.returncode, 2)
            path.write_text('{"ticket_id":"redacted","priority":"do-not-log-value","confidence":1,"tags":[]}')
            result = self.run_cli(ROOT / "examples/contract.json", path)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn("do-not-log-value", result.stdout + result.stderr)

    def test_cli_duplicate_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong.json"
            path.write_text('{"x":1,"x":2}')
            result = self.run_cli(ROOT / "examples/contract.json", path, "--json")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)["results"][0]["findings"][0]["code"], "json")
