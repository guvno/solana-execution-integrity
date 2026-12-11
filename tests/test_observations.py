"""Contract tests for synthetic evidence reduction."""

from dataclasses import FrozenInstanceError, replace
from itertools import permutations
import unittest

from execution_integrity.observations import (
    IntegrityError,
    MAX_HEIGHT,
    Observation,
    summarize_observations,
    validate_height,
    validate_identifier,
)


class ObservationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.processed = Observation("demo:event-a", "demo:tx-a", "processed", 10, True)
        self.confirmed = Observation("demo:event-b", "demo:tx-a", "confirmed", 10, True)
        self.finalized = Observation("demo:event-c", "demo:tx-a", "finalized", 10, True)

    def test_empty_evidence_has_no_execution_result(self) -> None:
        self.assertEqual(
            summarize_observations([]),
            {
                "commitment": None,
                "slot": None,
                "outcome": None,
                "needs_reconciliation": False,
                "observation_count": 0,
            },
        )

    def test_all_arrival_orders_produce_the_same_finalized_result(self) -> None:
        events = [self.processed, self.confirmed, self.finalized]
        expected = {
            "commitment": "finalized",
            "slot": 10,
            "outcome": "success",
            "needs_reconciliation": False,
            "observation_count": 3,
        }
        for ordering in permutations(events):
            with self.subTest(order=[item.event_id for item in ordering]):
                self.assertEqual(summarize_observations(ordering), expected)

    def test_lower_commitment_cannot_override_finalized_evidence(self) -> None:
        late_failure = replace(self.processed, slot=MAX_HEIGHT, success=False)
        for ordering in permutations([self.finalized, late_failure]):
            result = summarize_observations(ordering)
            self.assertEqual(result["commitment"], "finalized")
            self.assertEqual(result["slot"], 10)
            self.assertEqual(result["outcome"], "success")
            self.assertFalse(result["needs_reconciliation"])
            self.assertEqual(result["observation_count"], 2)

    def test_repeated_identical_event_is_idempotent(self) -> None:
        result = summarize_observations([self.confirmed, self.confirmed, self.confirmed])
        self.assertEqual(result["observation_count"], 1)
        self.assertEqual(result["commitment"], "confirmed")
        self.assertEqual(result["outcome"], "success")

    def test_separate_events_with_matching_evidence_do_not_conflict(self) -> None:
        repeated_evidence = replace(self.finalized, event_id="demo:event-d")
        result = summarize_observations([self.finalized, repeated_evidence])
        self.assertEqual(result["observation_count"], 2)
        self.assertEqual(result["outcome"], "success")
        self.assertFalse(result["needs_reconciliation"])

    def test_reused_event_id_with_different_content_is_rejected(self) -> None:
        for altered in (
            replace(self.processed, commitment="confirmed"),
            replace(self.processed, slot=11),
            replace(self.processed, success=False),
        ):
            for ordering in permutations([self.processed, altered]):
                with self.subTest(altered=altered, ordering=ordering):
                    with self.assertRaises(IntegrityError):
                        summarize_observations(ordering)

    def test_finalized_failure_is_distinct_from_missing_evidence(self) -> None:
        failed = replace(self.finalized, success=False)
        result = summarize_observations([failed])
        self.assertEqual(result["commitment"], "finalized")
        self.assertEqual(result["outcome"], "failure")
        self.assertFalse(result["needs_reconciliation"])

    def test_conflicting_finalized_outcomes_do_not_choose_first_arrival(self) -> None:
        failed = replace(self.finalized, event_id="demo:event-d", success=False)
        for ordering in permutations([self.finalized, failed]):
            result = summarize_observations(ordering)
            self.assertEqual(result["commitment"], "finalized")
            self.assertIsNone(result["outcome"])
            self.assertIsNone(result["slot"])
            self.assertTrue(result["needs_reconciliation"])
            self.assertEqual(result["observation_count"], 2)

    def test_conflicting_slots_at_the_strongest_tier_require_reconciliation(self) -> None:
        alternate_slot = replace(self.confirmed, event_id="demo:event-d", slot=11)
        for ordering in permutations([self.confirmed, alternate_slot]):
            result = summarize_observations(ordering)
            self.assertEqual(result["commitment"], "confirmed")
            self.assertIsNone(result["outcome"])
            self.assertIsNone(result["slot"])
            self.assertTrue(result["needs_reconciliation"])

    def test_stronger_consistent_evidence_resolves_lower_tier_disagreement(self) -> None:
        alternate_slot = replace(self.processed, event_id="demo:event-d", slot=11)
        for ordering in permutations([self.processed, alternate_slot, self.confirmed]):
            result = summarize_observations(ordering)
            self.assertEqual(result["commitment"], "confirmed")
            self.assertEqual(result["outcome"], "success")
            self.assertEqual(result["slot"], 10)
            self.assertFalse(result["needs_reconciliation"])

    def test_events_from_different_transactions_are_not_combined(self) -> None:
        unrelated = replace(self.confirmed, transaction_id="demo:tx-b")
        for ordering in permutations([self.processed, unrelated]):
            with self.assertRaises(IntegrityError):
                summarize_observations(ordering)

    def test_reducer_accepts_a_generator(self) -> None:
        result = summarize_observations(item for item in [self.processed, self.finalized])
        self.assertEqual(result["commitment"], "finalized")
        self.assertEqual(result["observation_count"], 2)

    def test_reducer_rejects_untyped_records(self) -> None:
        for invalid in (None, {}, "demo:event-a", 1):
            with self.subTest(invalid=invalid):
                with self.assertRaises(IntegrityError):
                    summarize_observations([invalid])

    def test_observation_is_immutable(self) -> None:
        with self.assertRaises(FrozenInstanceError):
            self.processed.success = False

    def test_identifier_validation_rejects_non_synthetic_or_malformed_values(self) -> None:
        for invalid in (
            None, True, 123, b"demo:a", "", "a", "demo:", "demo:_a", "demo:-a",
            "demo:A", "demo:a/b", "demo:a\n", "demo:é", "demo:" + "a" * 49,
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(IntegrityError):
                    validate_identifier(invalid)
                with self.assertRaises(IntegrityError):
                    replace(self.processed, event_id=invalid)
                with self.assertRaises(IntegrityError):
                    replace(self.processed, transaction_id=invalid)

    def test_identifier_length_boundaries_and_allowed_characters(self) -> None:
        for valid in ("demo:a", "demo:0", "demo:a_0-b", "demo:" + "a" * 48):
            self.assertEqual(validate_identifier(valid), valid)

    def test_height_rejects_bools_negative_floats_strings_and_overflow(self) -> None:
        for invalid in (True, False, -1, MAX_HEIGHT + 1, 0.0, float("nan"), "10", None):
            with self.subTest(invalid=invalid):
                with self.assertRaises(IntegrityError):
                    validate_height(invalid)
                with self.assertRaises(IntegrityError):
                    replace(self.processed, slot=invalid)

    def test_height_boundaries_are_valid(self) -> None:
        for valid in (0, MAX_HEIGHT):
            self.assertEqual(validate_height(valid), valid)
            self.assertEqual(replace(self.processed, slot=valid).slot, valid)

    def test_invalid_commitments_are_rejected(self) -> None:
        for invalid in ("", "Finalized", "finalized ", "unknown", None, True, 1, []):
            with self.subTest(invalid=invalid):
                with self.assertRaises(IntegrityError):
                    replace(self.processed, commitment=invalid)

    def test_outcome_requires_an_actual_bool(self) -> None:
        for invalid in (0, 1, "true", "false", "success", None, []):
            with self.subTest(invalid=invalid):
                with self.assertRaises(IntegrityError):
                    replace(self.processed, success=invalid)


if __name__ == "__main__":
    unittest.main()
