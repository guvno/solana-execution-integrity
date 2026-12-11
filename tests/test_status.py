"""Replay a synthetic projection of a single signature-status result."""

import json
from pathlib import Path
import subprocess
import sys
import unittest

from execution_integrity import IntegrityError
from execution_integrity.replay import load_fixture, replay


ROOT = Path(__file__).resolve().parents[1]


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.fixture = load_fixture(ROOT / "fixtures/status-window.json")
        self.commands = self.fixture["commands"]

    def cli(self, name):
        return subprocess.run(
            [sys.executable, "-m", "execution_integrity", "replay", "fixtures/" + name],
            cwd=ROOT, capture_output=True, timeout=15, text=True,
        )

    def test_missing_status_and_finalized_failure_have_distinct_cli_results(self):
        run = self.cli("status-window.json")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual((report["commands_processed"], report["applied_operations"]), (9, 7))
        pending, reported = report["snapshot"]["intents"]
        for record in (pending, reported):
            self.assertEqual(record["claim_block_height"], record["last_valid_block_height"])
            self.assertEqual(record["claim_state"], "claimed_unknown")
        self.assertEqual(pending["observation"], {
            "commitment": None, "slot": None, "outcome": None,
            "observation_count": 0, "needs_reconciliation": False,
        })
        self.assertEqual(reported["observation"], {
            "commitment": "finalized", "slot": 902, "outcome": "failure",
            "observation_count": 3, "needs_reconciliation": False,
        })

    def test_first_height_beyond_the_boundary_is_rejected_by_cli(self):
        expired = load_fixture(ROOT / "fixtures/expired.json")
        start = self.commands[:2]
        self.assertEqual(expired["commands"], [start[0], dict(start[1], observed_block_height=121)])
        run = self.cli("expired.json")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, "")
        self.assertIn("expired", json.loads(run.stderr)["error"])

    def test_null_poll_cannot_erase_a_known_result(self):
        before = replay(dict(self.fixture, commands=self.commands[:7]))
        after = replay(dict(self.fixture, commands=self.commands[:8]))
        self.assertEqual(before["snapshot"], after["snapshot"])
        self.assertEqual(before["applied_operations"], after["applied_operations"])

    def test_null_error_describes_success_only_inside_a_status(self):
        report = replay(dict(self.fixture, commands=self.commands[:6]))
        self.assertEqual(report["snapshot"]["intents"][1]["observation"]["outcome"], "success")

    def test_same_event_in_either_format_counts_once(self):
        self.commands.append(dict(
            op="observe", transaction_id="demo:tx-reported", event_id="demo:final",
            slot=902, commitment="finalized", success=False,
        ))
        self.assertEqual(replay(self.fixture)["applied_operations"], 7)
        self.commands[-1]["success"] = True
        with self.assertRaises(IntegrityError):
            replay(self.fixture)

    def test_missing_poll_needs_a_known_transaction_and_no_event_id(self):
        for change in ({"transaction_id": "demo:absent"}, {"event_id": "demo:invented"}):
            with self.subTest(change=change), self.assertRaises(IntegrityError):
                replay(dict(self.fixture, commands=self.commands[:2] + [dict(self.commands[2], **change)]))

    def test_reported_status_requires_an_event_identifier(self):
        self.commands[5]["event_id"] = None
        with self.assertRaisesRegex(IntegrityError, "event_id"):
            replay(self.fixture)

    def test_empty_poll_and_finalized_failure_cannot_release_a_claim(self):
        for index in (1, 4):
            retry = dict(self.commands[index], transaction_id="demo:replacement")
            with self.subTest(index=index), self.assertRaisesRegex(IntegrityError, "already"):
                replay(dict(self.fixture, commands=self.commands + [retry]))

    def test_only_the_documented_status_projection_is_accepted(self):
        valid = self.commands[5]["value"]
        for value in (
            [], {}, dict(valid, err=False), dict(valid, err="unknown"),
            dict(valid, confirmationStatus=None), dict(valid, slot=True),
            dict(valid, context={}), {"slot": 901, "confirmationStatus": "processed"},
        ):
            with self.subTest(value=value), self.assertRaises(IntegrityError):
                self.commands[5]["value"] = value
                replay(self.fixture)
