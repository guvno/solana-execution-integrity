"""A durable local claim ledger. This module does not submit transactions."""

from contextlib import contextmanager
import hashlib
import hmac
from pathlib import Path
import sqlite3

from .observations import (
    IntegrityError,
    Observation,
    summarize_observations,
    validate_height,
    validate_identifier,
)


MAX_MESSAGE_BYTES = 4096
SCHEMA_VERSION = 1
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS intents (
        intent_id TEXT PRIMARY KEY NOT NULL,
        message_sha256 TEXT NOT NULL,
        last_valid_block_height INTEGER NOT NULL CHECK(last_valid_block_height >= 0),
        transaction_id TEXT UNIQUE,
        claim_block_height INTEGER,
        CHECK ((transaction_id IS NULL AND claim_block_height IS NULL) OR
               (transaction_id IS NOT NULL AND claim_block_height IS NOT NULL
                AND claim_block_height >= 0
                AND claim_block_height <= last_valid_block_height))
    )""",
    """CREATE TABLE IF NOT EXISTS observations (
        event_id TEXT PRIMARY KEY NOT NULL,
        transaction_id TEXT NOT NULL REFERENCES intents(transaction_id),
        commitment TEXT NOT NULL CHECK(commitment IN ('processed','confirmed','finalized')),
        slot INTEGER NOT NULL CHECK(slot >= 0),
        success INTEGER NOT NULL CHECK(success IN (0,1))
    )""",
    "CREATE INDEX IF NOT EXISTS observations_by_transaction ON observations(transaction_id)",
)


def message_digest(message: bytes) -> str:
    """Bind opaque bytes; do not interpret or verify a Solana signature."""
    if type(message) is not bytes or not 1 <= len(message) <= MAX_MESSAGE_BYTES:
        raise IntegrityError(f"message must contain 1 to {MAX_MESSAGE_BYTES} bytes")
    return hashlib.sha256(message).hexdigest()


class Journal:
    """Coordinate cooperating workers that share one local SQLite file.

    A successful claim reserves one local attempt before any hypothetical send.
    A crash can leave that claim unresolved. No API clears or replaces a claim.
    The database and all calls to this API belong to the trusted boundary.
    """

    def __init__(self, path: str | Path):
        if not isinstance(path, (str, Path)) or str(path) in ("", ":memory:"):
            raise IntegrityError("journal requires a persistent local file path")
        self.path = Path(path).absolute()
        with self._connection() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise IntegrityError("unsupported journal schema version")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("BEGIN IMMEDIATE")
            try:
                for statement in _SCHEMA:
                    connection.execute(statement)
                connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=10.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write(self, operation: str):
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                self._before_commit(operation)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def _before_commit(self, operation: str) -> None:
        """Test hook for a local failure after writes and before commit."""

    def register(self, intent_id: str, message: bytes, last_valid_block_height: int) -> bool:
        validate_identifier(intent_id, "intent_id")
        validate_height(last_valid_block_height, "last_valid_block_height")
        digest = message_digest(message)
        with self._write("register") as connection:
            previous = connection.execute(
                "SELECT message_sha256,last_valid_block_height FROM intents WHERE intent_id=?",
                (intent_id,),
            ).fetchone()
            if previous is not None:
                if tuple(previous) != (digest, last_valid_block_height):
                    raise IntegrityError("intent_id is already bound to different data")
                return False
            connection.execute(
                "INSERT INTO intents(intent_id,message_sha256,last_valid_block_height) VALUES(?,?,?)",
                (intent_id, digest, last_valid_block_height),
            )
        return True

    def claim(
        self, intent_id: str, transaction_id: str, message: bytes, observed_block_height: int
    ) -> bool:
        validate_identifier(intent_id, "intent_id")
        validate_identifier(transaction_id, "transaction_id")
        validate_height(observed_block_height, "observed_block_height")
        digest = message_digest(message)
        with self._write("claim") as connection:
            intent = connection.execute(
                "SELECT * FROM intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if intent is None:
                raise IntegrityError("intent must be registered before claim")
            if not hmac.compare_digest(intent["message_sha256"], digest):
                raise IntegrityError("message bytes differ from the registered intent")
            if observed_block_height > intent["last_valid_block_height"]:
                raise IntegrityError("intent is expired at the supplied block height")
            if intent["transaction_id"] is not None:
                if intent["transaction_id"] != transaction_id:
                    raise IntegrityError("intent already has a different claimed transaction")
                return False
            try:
                connection.execute(
                    "UPDATE intents SET transaction_id=?,claim_block_height=? WHERE intent_id=?",
                    (transaction_id, observed_block_height, intent_id),
                )
            except sqlite3.IntegrityError as error:
                raise IntegrityError("transaction_id is already bound to another intent") from error
        return True

    @staticmethod
    def _require_claim(connection: sqlite3.Connection, transaction_id: str) -> None:
        row = connection.execute(
            "SELECT 1 FROM intents WHERE transaction_id=?", (transaction_id,)
        ).fetchone()
        if row is None:
            raise IntegrityError("observation must refer to a claimed transaction")

    def require_claim(self, transaction_id: str) -> None:
        """Check the subject of an empty poll without creating an observation."""
        validate_identifier(transaction_id, "transaction_id")
        with self._connection() as connection:
            self._require_claim(connection, transaction_id)

    def observe(self, observation: Observation) -> bool:
        if type(observation) is not Observation:
            raise IntegrityError("observation must be an Observation value")
        observation.__post_init__()
        values = (
            observation.event_id,
            observation.transaction_id,
            observation.commitment,
            observation.slot,
            int(observation.success),
        )
        with self._write("observe") as connection:
            previous = connection.execute(
                "SELECT event_id,transaction_id,commitment,slot,success FROM observations WHERE event_id=?",
                (observation.event_id,),
            ).fetchone()
            if previous is not None:
                if tuple(previous) != values:
                    raise IntegrityError("event_id is already bound to different evidence")
                return False
            self._require_claim(connection, observation.transaction_id)
            connection.execute("INSERT INTO observations VALUES(?,?,?,?,?)", values)
        return True

    def snapshot(self) -> dict:
        """Read one consistent snapshot, in a stable order, without message bytes."""
        with self._connection() as connection:
            connection.execute("BEGIN")
            intents = connection.execute("SELECT * FROM intents ORDER BY intent_id").fetchall()
            by_transaction: dict[str, list[Observation]] = {}
            for row in connection.execute("SELECT * FROM observations ORDER BY event_id"):
                observation = Observation(
                    row["event_id"], row["transaction_id"], row["commitment"], row["slot"], bool(row["success"])
                )
                by_transaction.setdefault(row["transaction_id"], []).append(observation)
            records = []
            for row in intents:
                record = dict(row)
                record["claim_state"] = "unclaimed" if row["transaction_id"] is None else "claimed_unknown"
                record["observation"] = summarize_observations(by_transaction.get(row["transaction_id"], []))
                records.append(record)
            connection.commit()
        return {"intents": records}
