"""Reduce synthetic status evidence without using arrival order as authority."""

from collections.abc import Iterable
from dataclasses import dataclass
import re


COMMITMENTS = ("processed", "confirmed", "finalized")
MAX_HEIGHT = 2**63 - 1
_IDENTIFIER = re.compile(r"demo:[a-z0-9][a-z0-9_-]{0,47}")


class IntegrityError(ValueError):
    """Input or stored evidence violates the model's integrity rules."""


def validate_identifier(value: object, field: str = "identifier") -> str:
    """Accept only short, explicitly synthetic identifiers."""
    if type(value) is not str or _IDENTIFIER.fullmatch(value) is None:
        raise IntegrityError(f"{field} must be a synthetic demo: identifier")
    return value


def validate_height(value: object, field: str = "height") -> int:
    """Accept a non-negative integer that SQLite can store without truncation."""
    if type(value) is not int or not 0 <= value <= MAX_HEIGHT:
        raise IntegrityError(f"{field} must be an integer from 0 to {MAX_HEIGHT}")
    return value


@dataclass(frozen=True, slots=True)
class Observation:
    """One synthetic assertion, not an authenticated network response."""

    event_id: str
    transaction_id: str
    commitment: str
    slot: int
    success: bool

    def __post_init__(self) -> None:
        validate_identifier(self.event_id, "event_id")
        validate_identifier(self.transaction_id, "transaction_id")
        if type(self.commitment) is not str or self.commitment not in COMMITMENTS:
            raise IntegrityError("commitment must be processed, confirmed, or finalized")
        validate_height(self.slot, "slot")
        if type(self.success) is not bool:
            raise IntegrityError("success must be a boolean")


def summarize_observations(observations: Iterable[Observation]) -> dict:
    """Summarize all accepted evidence for one transaction.

    Repeated identical event IDs count once. A reused ID with different data is
    an error. Only the strongest commitment tier determines the result. If that
    tier contains different (slot, success) pairs, the result needs reconciliation.
    A caller must supply the complete evidence set to preserve earlier evidence.
    """
    by_event_id: dict[str, Observation] = {}
    transaction_id = None
    for observation in observations:
        if type(observation) is not Observation:
            raise IntegrityError("observations must contain Observation values")
        if transaction_id is None:
            transaction_id = observation.transaction_id
        elif transaction_id != observation.transaction_id:
            raise IntegrityError("observations must belong to one transaction")
        previous = by_event_id.get(observation.event_id)
        if previous is not None and previous != observation:
            raise IntegrityError("event_id was reused with different data")
        by_event_id[observation.event_id] = observation

    if not by_event_id:
        return {
            "commitment": None,
            "slot": None,
            "outcome": None,
            "needs_reconciliation": False,
            "observation_count": 0,
        }

    strongest = max(COMMITMENTS.index(item.commitment) for item in by_event_id.values())
    commitment = COMMITMENTS[strongest]
    strongest_states = {
        (item.slot, item.success)
        for item in by_event_id.values()
        if item.commitment == commitment
    }
    needs_reconciliation = len(strongest_states) != 1
    if needs_reconciliation:
        slot = None
        outcome = None
    else:
        slot, success = next(iter(strongest_states))
        outcome = "success" if success else "failure"
    return {
        "commitment": commitment,
        "slot": slot,
        "outcome": outcome,
        "needs_reconciliation": needs_reconciliation,
        "observation_count": len(by_event_id),
    }
