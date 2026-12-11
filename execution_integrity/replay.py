"""Replay bounded synthetic JSON commands into a fresh, temporary journal."""

import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from .journal import Journal
from .observations import IntegrityError, Observation


MAX_FIXTURE_BYTES = 1_048_576
MAX_COMMANDS = 2048
_FIELDS = {
    "register": {"op", "intent_id", "message", "last_valid_block_height"},
    "claim": {"op", "intent_id", "transaction_id", "message", "observed_block_height"},
    "observe": {"op", "event_id", "transaction_id", "commitment", "slot", "success"},
    "status": {"op", "event_id", "transaction_id", "value"},
}


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise IntegrityError("duplicate JSON object key")
        result[key] = value
    return result


def _reject_constant(value: str):
    raise IntegrityError("non-finite JSON numbers are not accepted")


def load_fixture(path: str | Path) -> dict:
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise IntegrityError("fixture must be a regular file")
        raw = source.read(MAX_FIXTURE_BYTES + 1)
    if len(raw) > MAX_FIXTURE_BYTES:
        raise IntegrityError("fixture exceeds the 1 MiB size limit")
    try:
        fixture = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise IntegrityError("fixture must be bounded, valid UTF-8 JSON without duplicate keys") from error
    return fixture


def _apply_status(journal: Journal, transaction_id: str, event_id: str | None, value: dict | None) -> bool:
    """Translate one synthetic status item into the same evidence used by observe."""
    if value is None:
        if event_id is not None:
            raise IntegrityError("an empty status has no event_id")
        journal.require_claim(transaction_id)
        return False
    if type(value) is not dict or set(value) != {"slot", "confirmationStatus", "err"}:
        raise IntegrityError("status requires slot, confirmationStatus and err")
    if event_id is None:
        raise IntegrityError("a reported status requires an event_id")
    if value["err"] not in (None, "synthetic:failure"):
        raise IntegrityError("status err must be null or synthetic:failure")
    return journal.observe(Observation(
        event_id=event_id, transaction_id=transaction_id,
        commitment=value["confirmationStatus"], slot=value["slot"], success=value["err"] is None,
    ))


def replay(fixture: dict) -> dict:
    if type(fixture) is not dict or set(fixture) != {"schema_version", "commands"}:
        raise IntegrityError("fixture must contain only schema_version and commands")
    if type(fixture["schema_version"]) is not int or fixture["schema_version"] != 1:
        raise IntegrityError("unsupported fixture schema_version")
    commands = fixture["commands"]
    if type(commands) is not list or not 1 <= len(commands) <= MAX_COMMANDS:
        raise IntegrityError(f"fixture requires 1 to {MAX_COMMANDS} commands")
    applied_operations = 0
    with TemporaryDirectory(prefix="execution-integrity-") as directory:
        journal = Journal(Path(directory) / "replay.sqlite3")
        for command in commands:
            if type(command) is not dict or type(command.get("op")) is not str:
                raise IntegrityError("each command requires an op string")
            operation = command["op"]
            if operation not in _FIELDS or set(command) != _FIELDS[operation]:
                raise IntegrityError("unknown operation or unexpected command fields")
            arguments = {key: value for key, value in command.items() if key != "op"}
            if operation in ("register", "claim"):
                message = arguments["message"]
                if type(message) is not str or not message.startswith("synthetic:"):
                    raise IntegrityError("fixture messages must start with synthetic:")
                try:
                    arguments["message"] = message.encode("utf-8")
                except UnicodeError as error:
                    raise IntegrityError("fixture message must contain valid UTF-8 text") from error
            if operation == "register":
                changed = journal.register(**arguments)
            elif operation == "claim":
                changed = journal.claim(**arguments)
            elif operation == "status":
                changed = _apply_status(journal, **arguments)
            else:
                changed = journal.observe(Observation(**arguments))
            applied_operations += int(changed)
        snapshot = journal.snapshot()
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "schema_version": 1,
        "commands_processed": len(commands),
        "applied_operations": applied_operations,
        "snapshot_sha256": hashlib.sha256(encoded).hexdigest(),
        "snapshot": snapshot,
    }
