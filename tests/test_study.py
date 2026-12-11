"""Cross-check the study design independently of the recorded results."""

from collections import Counter
import json
import unittest

from scripts.study import ROOT, baselines, counts_for_baseline, counts_for_model, replay_cli, schedules


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / "fixtures/lifecycle.json"
        self.commands = json.loads(self.path.read_text(encoding="utf-8"))["commands"]

    def test_all_orders_preserve_the_prefix_and_multiset(self):
        expected = Counter(e["event_id"] for e in self.commands[5:])
        unique = set()
        for commands in schedules(self.commands):
            self.assertEqual(commands[:5], self.commands[:5])
            order = tuple(e["event_id"] for e in commands[5:])
            self.assertEqual(Counter(order), expected)
            self.assertNotIn(order, unique)
            unique.add(order)
        self.assertEqual(len(unique), 360)

    def test_a_weaker_last_arrival_changes_only_the_first_baseline(self):
        events = self.commands[5:]
        events.append(events.pop(2))  # Move the processed failure to the end.
        policies = baselines(events)
        self.assertTrue(counts_for_baseline(policies["last_arrival"])["a_failure"])
        self.assertTrue(counts_for_baseline(policies["strongest_last_tie"])["a_finalized_success"])

    def test_reversing_the_conflict_flips_both_baselines(self):
        events = self.commands[5:]
        for sequence, expected in ((events, False), (list(reversed(events)), True)):
            for outcome in baselines(sequence).values():
                self.assertEqual(outcome["demo:tx-b"]["success"], expected)

    def test_original_snapshot_stays_compatible_and_conflict_stays_unresolved(self):
        recorded = json.loads((ROOT / "docs/VALIDATION.json").read_text(encoding="utf-8"))
        report = replay_cli(self.path)
        for key, value in recorded["lifecycle"].items():
            self.assertEqual(report[key], value)
        self.assertEqual(counts_for_model(report), {
            "a_finalized_success": True, "a_failure": False,
            "b_success": False, "b_failure": False, "b_reconciliation": True,
        })
