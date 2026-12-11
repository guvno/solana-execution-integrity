"""Verify the checked-in offline research from a Git checkout."""

import hashlib
import json
import subprocess
import sys

from .study import ROOT, measure


def artifact_hashes():
    paths = [ROOT / "docs/ci-checks.example.yml"]
    for folder in ("execution_integrity", "scripts", "tests"):
        paths.extend((ROOT / folder).rglob("*.py"))
    paths.extend((ROOT / "fixtures").rglob("*.json"))
    return {
        path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(paths)
    }


def main():
    expected = json.loads((ROOT / "docs/RESULTS.json").read_text(encoding="utf-8"))
    for args in (
        ["-m", "unittest", "discover", "-s", "tests"],
        ["scripts/check_publication.py", "--history"],
    ):
        run = subprocess.run([sys.executable, *args], cwd=ROOT)
        if run.returncode:
            return run.returncode
    print("Replaying the distinct arrival orders through the CLI...", flush=True)
    observed = measure()
    if observed != expected["experiment"]:
        print("Experiment differs from docs/RESULTS.json", file=sys.stderr)
        print(json.dumps(observed, indent=2, sort_keys=True))
        return 1
    current = artifact_hashes()
    if current != expected["sha256"]:
        changed = set(current.items()) ^ set(expected["sha256"].items())
        print("Review changed artifacts", sorted({name for name, _ in changed}), file=sys.stderr)
        return 1
    print(f"Matched {observed['orders']} orders and {len(current)} artifact hashes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
