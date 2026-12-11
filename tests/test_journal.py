"""Exercise durable claims with independent connections and process failures."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest

from execution_integrity import IntegrityError, Journal, Observation


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MESSAGE = b"synthetic: harmless local transfer description"
MAX_HEIGHT = 2**63 - 1

CRASH_BEFORE_COMMIT = """
import os
import sys
from execution_integrity import Journal, Observation

class InterruptedJournal(Journal):
    def _before_commit(self, operation):
        if operation == sys.argv[2]:
            os._exit(71)

journal = InterruptedJournal(sys.argv[1])
operation = sys.argv[2]
message = b"synthetic: harmless local transfer description"
if operation == "register":
    journal.register("demo:intent-a", message, 100)
elif operation == "claim":
    journal.claim("demo:intent-a", "demo:tx-a", message, 90)
elif operation == "observe":
    journal.observe(Observation("demo:event-a", "demo:tx-a", "finalized", 110, True))
else:
    raise RuntimeError("unexpected test operation")
raise RuntimeError("the failure hook did not run")
"""

EXIT_AFTER_COMMIT = """
import os
import sys
from execution_integrity import Journal

journal = Journal(sys.argv[1])
message = b"synthetic: harmless local transfer description"
journal.register("demo:intent-a", message, 100)
journal.claim("demo:intent-a", "demo:tx-a", message, 90)
os._exit(72)
"""


class SimulatedFailure(RuntimeError):
    """Abort a local database operation before it commits."""


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database = Path(self.temporary.name) / "journal.sqlite3"
        self.journal = Journal(self.database)

    def register(self):
        return self.journal.register("demo:intent-a", MESSAGE, 100)

    def claim(self):
        self.register()
        return self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 90)

    def record(self):
        return self.journal.snapshot()["intents"][0]

    def assert_crash_rolls_back(self, operation):
        before = self.journal.snapshot()
        completed = subprocess.run(
            [sys.executable, "-c", CRASH_BEFORE_COMMIT, str(self.database), operation],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(completed.returncode, 71, completed.stderr)
        self.assertEqual(Journal(self.database).snapshot(), before)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_registration_records_digest_and_starts_unclaimed(self):
        self.assertTrue(self.register())
        record = self.record()
        self.assertEqual(record["message_sha256"], hashlib.sha256(MESSAGE).hexdigest())
        self.assertEqual(record["last_valid_block_height"], 100)
        self.assertEqual(record["claim_state"], "unclaimed")
        self.assertIsNone(record["transaction_id"])
        self.assertIsNone(record["claim_block_height"])
        self.assertEqual(record["observation"]["observation_count"], 0)

    def test_identical_registration_is_idempotent(self):
        self.register()
        before = self.journal.snapshot()
        self.assertFalse(self.register())
        self.assertEqual(self.journal.snapshot(), before)

    def test_registration_cannot_change_message(self):
        self.register()
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.register("demo:intent-a", MESSAGE + b" changed", 100)
        self.assertEqual(self.journal.snapshot(), before)

    def test_registration_cannot_extend_expiry(self):
        self.register()
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.register("demo:intent-a", MESSAGE, 101)
        self.assertEqual(self.journal.snapshot(), before)

    def test_registration_does_not_reset_existing_claim(self):
        self.claim()
        before = self.journal.snapshot()
        self.assertFalse(self.register())
        self.assertEqual(self.journal.snapshot(), before)

    def test_snapshot_order_is_independent_of_registration_order(self):
        self.journal.register("demo:intent-z", MESSAGE, 100)
        self.register()
        identifiers = [record["intent_id"] for record in self.journal.snapshot()["intents"]]
        self.assertEqual(identifiers, ["demo:intent-a", "demo:intent-z"])

    def test_registration_rejects_non_synthetic_identifiers(self):
        for identifier in ("", "order-a", "demo:", "demo:A", "demo:a\n", "demo:" + "a" * 49, None, 1):
            with self.subTest(identifier=identifier), self.assertRaises(IntegrityError):
                self.journal.register(identifier, MESSAGE, 100)
        self.assertEqual(self.journal.snapshot()["intents"], [])

    def test_registration_rejects_invalid_message_types_and_lengths(self):
        for message in (b"", "synthetic:text", bytearray(MESSAGE), memoryview(MESSAGE), None, b"x" * 4097):
            with self.subTest(message_type=type(message).__name__), self.assertRaises(IntegrityError):
                self.journal.register("demo:intent-a", message, 100)
        self.assertEqual(self.journal.snapshot()["intents"], [])

    def test_message_limit_includes_4096_bytes(self):
        message = b"x" * 4096
        self.assertTrue(self.journal.register("demo:intent-a", message, 100))
        self.assertTrue(self.journal.claim("demo:intent-a", "demo:tx-a", message, 90))

    def test_registration_rejects_invalid_heights(self):
        for height in (-1, True, False, 1.0, "100", None, MAX_HEIGHT + 1):
            with self.subTest(height=height), self.assertRaises(IntegrityError):
                self.journal.register("demo:intent-a", MESSAGE, height)
        self.assertEqual(self.journal.snapshot()["intents"], [])

    def test_height_boundaries_are_exact(self):
        for height, suffix in ((0, "zero"), (MAX_HEIGHT, "maximum")):
            with self.subTest(height=height):
                self.assertTrue(self.journal.register(f"demo:intent-{suffix}", MESSAGE, height))
                self.assertTrue(self.journal.claim(f"demo:intent-{suffix}", f"demo:tx-{suffix}", MESSAGE, height))

    def test_unknown_intent_cannot_be_claimed(self):
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:missing", "demo:tx-a", MESSAGE, 90)
        self.assertEqual(self.journal.snapshot()["intents"], [])

    def test_changed_message_cannot_be_claimed(self):
        self.register()
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE + b" changed", 90)
        self.assertEqual(self.journal.snapshot(), before)
        self.assertTrue(self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 90))

    def test_expired_intent_is_not_claimed(self):
        self.register()
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 101)
        self.assertEqual(self.journal.snapshot(), before)

    def test_last_valid_height_is_inclusive(self):
        self.register()
        self.assertTrue(self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 100))

    def test_claim_rejects_invalid_observed_heights(self):
        self.register()
        before = self.journal.snapshot()
        for height in (-1, True, 1.0, "90", None, MAX_HEIGHT + 1):
            with self.subTest(height=height), self.assertRaises(IntegrityError):
                self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, height)
        self.assertEqual(self.journal.snapshot(), before)

    def test_claim_rejects_invalid_transaction_identifier(self):
        self.register()
        before = self.journal.snapshot()
        for transaction_id in ("tx-a", "demo:", None, True, "demo:a\n"):
            with self.subTest(transaction_id=transaction_id), self.assertRaises(IntegrityError):
                self.journal.claim("demo:intent-a", transaction_id, MESSAGE, 90)
        self.assertEqual(self.journal.snapshot(), before)

    def test_duplicate_claim_keeps_original_height(self):
        self.assertTrue(self.claim())
        self.assertFalse(self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 91))
        self.assertEqual(self.record()["claim_block_height"], 90)
        self.assertEqual(self.record()["claim_state"], "claimed_unknown")

    def test_alternative_transaction_cannot_replace_claim(self):
        self.claim()
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:intent-a", "demo:replacement", MESSAGE, 91)
        self.assertEqual(self.journal.snapshot(), before)

    def test_transaction_identifier_cannot_cross_intents(self):
        self.claim()
        self.journal.register("demo:intent-b", MESSAGE, 100)
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:intent-b", "demo:tx-a", MESSAGE, 90)
        self.assertEqual(self.journal.snapshot(), before)

    def test_independent_connections_grant_one_duplicate_claim(self):
        self.register()
        barrier = Barrier(8)

        def attempt(worker):
            journal = Journal(self.database)
            barrier.wait(timeout=15)
            return journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 90)

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(attempt, range(8)))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 7)
        self.assertEqual(self.record()["transaction_id"], "demo:tx-a")

    def test_concurrent_alternative_claims_choose_one_transaction(self):
        self.register()
        barrier = Barrier(8)

        def attempt(worker):
            journal = Journal(self.database)
            barrier.wait(timeout=15)
            transaction_id = f"demo:tx-{worker}"
            try:
                return transaction_id, journal.claim("demo:intent-a", transaction_id, MESSAGE, 90)
            except IntegrityError:
                return transaction_id, False

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(attempt, range(8)))
        winners = [transaction_id for transaction_id, claimed in results if claimed]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.record()["transaction_id"], winners[0])

    def test_unknown_transaction_evidence_is_rejected(self):
        self.register()
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.observe(Observation("demo:event-a", "demo:unknown", "processed", 110, True))
        self.assertEqual(self.journal.snapshot(), before)

    def test_non_observation_input_is_rejected(self):
        self.claim()
        before = self.journal.snapshot()
        for value in (None, {}, True, "processed"):
            with self.subTest(value=value), self.assertRaises(IntegrityError):
                self.journal.observe(value)
        self.assertEqual(self.journal.snapshot(), before)

    def test_identical_evidence_is_idempotent(self):
        self.claim()
        observation = Observation("demo:event-a", "demo:tx-a", "processed", 110, True)
        self.assertTrue(self.journal.observe(observation))
        self.assertFalse(self.journal.observe(observation))
        self.assertEqual(self.record()["observation"]["observation_count"], 1)

    def test_event_id_cannot_change_payload(self):
        self.claim()
        self.journal.observe(Observation("demo:event-a", "demo:tx-a", "processed", 110, True))
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.observe(Observation("demo:event-a", "demo:tx-a", "finalized", 110, True))
        self.assertEqual(self.journal.snapshot(), before)

    def test_event_id_cannot_cross_transactions(self):
        self.claim()
        self.journal.register("demo:intent-b", MESSAGE, 100)
        self.journal.claim("demo:intent-b", "demo:tx-b", MESSAGE, 90)
        self.journal.observe(Observation("demo:event-a", "demo:tx-a", "processed", 110, True))
        before = self.journal.snapshot()
        with self.assertRaises(IntegrityError):
            self.journal.observe(Observation("demo:event-a", "demo:tx-b", "processed", 110, True))
        self.assertEqual(self.journal.snapshot(), before)

    def test_delayed_weak_evidence_does_not_overwrite_finality(self):
        self.claim()
        self.journal.observe(Observation("demo:final", "demo:tx-a", "finalized", 110, True))
        self.journal.observe(Observation("demo:late", "demo:tx-a", "processed", 109, False))
        observation = self.record()["observation"]
        self.assertEqual(observation["commitment"], "finalized")
        self.assertEqual(observation["outcome"], "success")
        self.assertEqual(observation["slot"], 110)
        self.assertFalse(observation["needs_reconciliation"])

    def test_conflicting_finality_has_no_trusted_outcome(self):
        self.claim()
        self.journal.observe(Observation("demo:final-a", "demo:tx-a", "finalized", 110, True))
        self.journal.observe(Observation("demo:final-b", "demo:tx-a", "finalized", 110, False))
        observation = self.record()["observation"]
        self.assertEqual(observation["commitment"], "finalized")
        self.assertTrue(observation["needs_reconciliation"])
        self.assertIsNone(observation["outcome"])
        self.assertIsNone(observation["slot"])
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:intent-a", "demo:replacement", MESSAGE, 91)

    def test_observed_failure_does_not_release_claim(self):
        self.claim()
        self.journal.observe(Observation("demo:failure", "demo:tx-a", "finalized", 110, False))
        self.assertEqual(self.record()["observation"]["outcome"], "failure")
        self.assertEqual(self.record()["claim_state"], "claimed_unknown")
        self.assertFalse(self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 91))
        with self.assertRaises(IntegrityError):
            self.journal.claim("demo:intent-a", "demo:replacement", MESSAGE, 91)

    def test_reopen_preserves_claim_and_evidence(self):
        self.claim()
        self.journal.observe(Observation("demo:event-a", "demo:tx-a", "confirmed", 110, True))
        reopened = Journal(str(self.database))
        self.assertEqual(reopened.snapshot(), self.journal.snapshot())
        self.assertFalse(reopened.claim("demo:intent-a", "demo:tx-a", MESSAGE, 91))

    def test_exception_before_commit_rolls_back_each_operation(self):
        for target in ("register", "claim", "observe"):
            with self.subTest(operation=target):
                path = Path(self.temporary.name) / f"exception-{target}.sqlite3"
                normal = Journal(path)
                if target != "register":
                    normal.register("demo:intent-a", MESSAGE, 100)
                if target == "observe":
                    normal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 90)
                before = normal.snapshot()

                class InterruptedJournal(Journal):
                    def _before_commit(self, operation):
                        if operation == target:
                            raise SimulatedFailure(operation)

                interrupted = InterruptedJournal(path)
                with self.assertRaises(SimulatedFailure):
                    if target == "register":
                        interrupted.register("demo:intent-a", MESSAGE, 100)
                    elif target == "claim":
                        interrupted.claim("demo:intent-a", "demo:tx-a", MESSAGE, 90)
                    else:
                        interrupted.observe(Observation("demo:event-a", "demo:tx-a", "processed", 110, True))
                self.assertEqual(normal.snapshot(), before)

    def test_process_exit_before_registration_commit_rolls_back(self):
        self.assert_crash_rolls_back("register")
        self.assertTrue(self.register())

    def test_process_exit_before_claim_commit_rolls_back(self):
        self.register()
        self.assert_crash_rolls_back("claim")
        self.assertTrue(self.journal.claim("demo:intent-a", "demo:tx-a", MESSAGE, 90))

    def test_process_exit_before_observation_commit_rolls_back(self):
        self.claim()
        self.assert_crash_rolls_back("observe")
        self.assertTrue(self.journal.observe(Observation("demo:event-a", "demo:tx-a", "finalized", 110, True)))

    def test_process_exit_after_commit_keeps_claim_reserved(self):
        completed = subprocess.run(
            [sys.executable, "-c", EXIT_AFTER_COMMIT, str(self.database)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(completed.returncode, 72, completed.stderr)
        reopened = Journal(self.database)
        record = reopened.snapshot()["intents"][0]
        self.assertEqual(record["transaction_id"], "demo:tx-a")
        self.assertEqual(record["claim_state"], "claimed_unknown")
        self.assertFalse(reopened.claim("demo:intent-a", "demo:tx-a", MESSAGE, 91))
        with self.assertRaises(IntegrityError):
            reopened.claim("demo:intent-a", "demo:replacement", MESSAGE, 91)


if __name__ == "__main__":
    unittest.main()
