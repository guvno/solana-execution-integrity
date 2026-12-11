"""Check replay determinism and the bounded, offline command-line interface."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from execution_integrity import IntegrityError
from execution_integrity.replay import load_fixture, replay


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def example_fixture():
    return {
        "schema_version": 1,
        "commands": [
            {"op": "register", "intent_id": "demo:replay", "message": "synthetic:example", "last_valid_block_height": 100},
            {"op": "claim", "intent_id": "demo:replay", "transaction_id": "demo:tx", "message": "synthetic:example", "observed_block_height": 90},
            {"op": "observe", "event_id": "demo:final", "transaction_id": "demo:tx", "commitment": "finalized", "slot": 110, "success": True},
            {"op": "observe", "event_id": "demo:late", "transaction_id": "demo:tx", "commitment": "processed", "slot": 109, "success": False},
        ],
    }


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.fixture_path = self.directory / "fixture.json"

    def write_fixture(self, fixture):
        self.fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
        return self.fixture_path

    def run_cli(self, path):
        return subprocess.run(
            [sys.executable, "-m", "execution_integrity", "replay", str(path)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def assert_cli_error(self, path):
        completed = self.run_cli(path)
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        error = json.loads(completed.stderr)
        self.assertIsInstance(error["error"], str)
        self.assertTrue(error["error"])
        return error

    def test_repeated_replay_produces_identical_snapshot_and_digest(self):
        fixture = example_fixture()
        original = deepcopy(fixture)
        first = replay(fixture)
        second = replay(fixture)
        self.assertEqual(first, second)
        self.assertEqual(fixture, original)
        self.assertRegex(first["snapshot_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(first["snapshot"]["intents"][0]["observation"]["outcome"], "success")

    def test_delayed_observation_order_does_not_change_snapshot(self):
        fixture = example_fixture()
        reordered = deepcopy(fixture)
        reordered["commands"][2:] = list(reversed(reordered["commands"][2:]))
        self.assertEqual(replay(fixture), replay(reordered))

    def test_duplicate_commands_are_counted_without_duplicate_effects(self):
        fixture = example_fixture()
        duplicated = deepcopy(fixture)
        duplicated["commands"] = [command for command in fixture["commands"] for _ in range(2)]
        baseline = replay(fixture)
        report = replay(duplicated)
        self.assertEqual(report["commands_processed"], 8)
        self.assertEqual(report["applied_operations"], 4)
        self.assertEqual(report["snapshot"], baseline["snapshot"])
        self.assertEqual(report["snapshot_sha256"], baseline["snapshot_sha256"])

    def test_message_change_changes_snapshot_digest(self):
        original = example_fixture()
        changed = deepcopy(original)
        for command in changed["commands"][:2]:
            command["message"] = "synthetic:changed-example"
        self.assertNotEqual(replay(original)["snapshot_sha256"], replay(changed)["snapshot_sha256"])

    def test_fixture_schema_rejects_missing_extra_and_wrong_types(self):
        valid = example_fixture()
        invalid = [None, [], {}, {"commands": valid["commands"]}, dict(valid, extra=1)]
        invalid.extend(dict(valid, schema_version=version) for version in (True, False, "1", 1.0, 2, None))
        for fixture in invalid:
            with self.subTest(fixture_type=type(fixture).__name__), self.assertRaises(IntegrityError):
                replay(fixture)

    def test_command_count_and_list_type_are_bounded(self):
        registration = example_fixture()["commands"][0]
        for commands in ([], None, {}, (registration,), [registration] * 2049):
            with self.subTest(commands_type=type(commands).__name__), self.assertRaises(IntegrityError):
                replay({"schema_version": 1, "commands": commands})

    def test_commands_require_known_operation_and_exact_fields(self):
        registration = example_fixture()["commands"][0]
        missing = dict(registration)
        del missing["message"]
        invalid = [None, [], {}, dict(registration, op=True), dict(registration, op="send"), dict(registration, extra=1), missing]
        for command in invalid:
            with self.subTest(command_type=type(command).__name__), self.assertRaises(IntegrityError):
                replay({"schema_version": 1, "commands": [command]})

    def test_messages_require_synthetic_prefix_valid_text_and_byte_limit(self):
        for message in ("", "payload", b"synthetic:bytes", None, True, "synthetic:\ud800", "synthetic:" + "x" * 4096):
            fixture = example_fixture()
            fixture["commands"][0]["message"] = message
            with self.subTest(message_type=type(message).__name__), self.assertRaises(IntegrityError):
                replay(fixture)

    def test_typed_values_are_not_coerced_by_replay(self):
        changes = [(0, "last_valid_block_height", True), (1, "observed_block_height", "90"), (2, "success", 1), (2, "slot", True), (2, "commitment", None), (2, "transaction_id", "tx")]
        for command_index, field, value in changes:
            fixture = example_fixture()
            fixture["commands"][command_index][field] = value
            with self.subTest(field=field), self.assertRaises(IntegrityError):
                replay(fixture)

    def test_duplicate_json_keys_are_rejected_at_any_depth(self):
        documents = [
            b'{"schema_version":1,"schema_version":1,"commands":[]}',
            b'{"schema_version":1,"commands":[{"op":"register","op":"claim"}]}',
        ]
        for document in documents:
            self.fixture_path.write_bytes(document)
            with self.subTest(document=document), self.assertRaises(IntegrityError):
                load_fixture(self.fixture_path)

    def test_nonfinite_json_numbers_are_rejected(self):
        for number in ("NaN", "Infinity", "-Infinity"):
            self.fixture_path.write_text('{"schema_version":1,"commands":[{"height":' + number + ' }]}', encoding="utf-8")
            with self.subTest(number=number), self.assertRaises(IntegrityError):
                load_fixture(self.fixture_path)

    def test_malformed_utf8_and_json_are_rejected(self):
        documents = [b"\xff", b"{", b'{"message":"\xc0\xaf"}']
        for document in documents:
            self.fixture_path.write_bytes(document)
            with self.subTest(size=len(document)), self.assertRaises(IntegrityError):
                load_fixture(self.fixture_path)

    def test_one_mebibyte_regular_file_is_accepted(self):
        fixture = example_fixture()
        encoded = json.dumps(fixture).encode("utf-8")
        self.fixture_path.write_bytes(encoded + b" " * (1_048_576 - len(encoded)))
        self.assertEqual(load_fixture(self.fixture_path), fixture)

    def test_file_over_one_mebibyte_is_rejected(self):
        self.fixture_path.write_bytes(b" " * 1_048_577)
        with self.assertRaisesRegex(IntegrityError, "size limit"):
            load_fixture(self.fixture_path)

    def test_cli_success_returns_report_only(self):
        fixture = example_fixture()
        completed = self.run_cli(self.write_fixture(fixture))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        self.assertEqual(json.loads(completed.stdout), replay(fixture))

    def test_cli_reports_missing_or_invalid_input_without_traceback(self):
        self.assert_cli_error(self.directory / "missing.json")
        self.fixture_path.write_bytes(b"{invalid-json")
        self.assert_cli_error(self.fixture_path)
        fixture = example_fixture()
        fixture["schema_version"] = True
        self.assert_cli_error(self.write_fixture(fixture))

    def test_cli_reports_escaped_surrogate_without_traceback(self):
        fixture = example_fixture()
        fixture["commands"][0]["message"] = "synthetic:\ud800"
        self.assert_cli_error(self.write_fixture(fixture))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes are unavailable on this platform")
    def test_cli_rejects_named_pipe_without_waiting_for_a_writer(self):
        pipe = self.directory / "fixture.pipe"
        os.mkfifo(pipe)
        error = self.assert_cli_error(pipe)
        self.assertIn("regular file", error["error"])

    def test_cli_rejects_directory_without_traceback(self):
        self.assert_cli_error(self.directory)

    def test_committed_example_matches_documented_scenarios(self):
        fixture = load_fixture(PROJECT_ROOT / "fixtures" / "lifecycle.json")
        report = replay(fixture)
        self.assertEqual(report["commands_processed"], 11)
        self.assertEqual(report["applied_operations"], 9)
        records = {record["intent_id"]: record for record in report["snapshot"]["intents"]}
        self.assertEqual(records["demo:intent-a"]["observation"]["outcome"], "success")
        self.assertEqual(records["demo:intent-a"]["observation"]["commitment"], "finalized")
        self.assertTrue(records["demo:intent-b"]["observation"]["needs_reconciliation"])
        self.assertIsNone(records["demo:intent-b"]["observation"]["outcome"])


if __name__ == "__main__":
    unittest.main()
