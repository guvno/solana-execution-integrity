"""Measure arrival-order effects on the bundled lifecycle through the public CLI."""

from collections import Counter
import hashlib
from itertools import permutations
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
LEVELS = ("processed", "confirmed", "finalized")


def schedules(commands):
    """Keep setup fixed. Enumerate distinct sequences of the six input reports."""
    prefix, events = commands[:-6], commands[-6:]
    if len(events) != 6 or any(e["op"] != "observe" for e in events):
        raise ValueError("the study requires a suffix of six observations")
    if any(e["op"] not in ("register", "claim") for e in prefix):
        raise ValueError("the study requires all setup commands first")
    # Equality includes the full event, so only exact duplicates collapse.
    encoded = [json.dumps(e, sort_keys=True) for e in events]
    for order in sorted(set(permutations(encoded))):
        yield prefix + [json.loads(item) for item in order]


def baselines(events):
    """Compare raw arrivals with two deliberately simple update policies."""
    latest = {}
    strongest = {}
    for event in events:
        tx = event["transaction_id"]
        latest[tx] = event
        if tx not in strongest or (
            LEVELS.index(event["commitment"]) >= LEVELS.index(strongest[tx]["commitment"])
        ):
            strongest[tx] = event
    return {"last_arrival": latest, "strongest_last_tie": strongest}


def replay_cli(path):
    process = subprocess.run(
        [sys.executable, "-m", "execution_integrity", "replay", str(path)],
        cwd=ROOT, capture_output=True, timeout=30, check=True,
    )
    report = json.loads(process.stdout)
    encoded = json.dumps(report["snapshot"], sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != report["snapshot_sha256"]:
        raise ValueError("replay fingerprint disagrees with the returned snapshot")
    return report


def counts_for_model(report):
    records = {row["transaction_id"]: row["observation"] for row in report["snapshot"]["intents"]}
    a, b = records["demo:tx-a"], records["demo:tx-b"]
    return {
        "a_finalized_success": a["commitment"] == "finalized" and a["outcome"] == "success",
        "a_failure": a["outcome"] == "failure",
        "b_success": b["outcome"] == "success",
        "b_failure": b["outcome"] == "failure",
        "b_reconciliation": b["needs_reconciliation"] and b["outcome"] is None and b["slot"] is None,
    }


def counts_for_baseline(records):
    a, b = records["demo:tx-a"], records["demo:tx-b"]
    return {
        "a_finalized_success": a["commitment"] == "finalized" and a["success"],
        "a_failure": not a["success"],
        "b_success": b["success"],
        "b_failure": not b["success"],
        "b_reconciliation": False,
    }


def measure():
    fixture = json.loads((ROOT / "fixtures/lifecycle.json").read_text(encoding="utf-8"))
    totals = {k: Counter() for k in ("last_arrival", "strongest_last_tie", "journal")}
    reference = replay_cli(ROOT / "fixtures/lifecycle.json")
    orders = 0
    with TemporaryDirectory() as directory:
        path = Path(directory) / "order.json"
        for commands in schedules(fixture["commands"]):
            path.write_text(json.dumps(dict(fixture, commands=commands)), encoding="utf-8")
            report = replay_cli(path)
            orders += 1
            if report != reference:
                raise ValueError(f"replay differs from the original at order {orders}")
            totals["journal"].update(counts_for_model(report))
            for name, values in baselines(commands[-6:]).items():
                totals[name].update(counts_for_baseline(values))
    return {
        "orders": orders,
        "policies": totals,
        "lifecycle": {k: reference[k] for k in ("commands_processed", "applied_operations", "snapshot_sha256")},
        "status_window_sha256": replay_cli(ROOT / "fixtures/status-window.json")["snapshot_sha256"],
    }


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2, sort_keys=True))
