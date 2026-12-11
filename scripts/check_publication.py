"""Conservative publication checks. These heuristics are not a secret audit."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit


MAX_FILE_BYTES = 1_048_576
SKIP_DIRECTORIES = {".git", "__pycache__", ".venv", ".pytest_cache", ".mypy_cache"}
ALLOWED_HOSTS = {
    "github.com", "docs.github.com", "solana.com", "www.sqlite.org", "sqlite.org",
    "docs.python.org", "0xmondo.xyz", "opensource.org",
}
_RULES = {
    "private-key-block": re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
    "github-token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    "api-token": re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}\b"),
    "cloud-access-key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "personal-email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "absolute-user-path": re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\Users\\)[A-Za-z0-9_.-]+(?:[/\\][^\s'\"]*)?"),
    "ip-address": re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"),
    "assigned-secret": re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|access[_-]?token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"
    ),
}
_URL = re.compile(r"https?://[^\s<>\"')]+")
_BASE58 = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,88}(?![A-Za-z0-9])")
_BYTE_ARRAY = re.compile(r"\[\s*\d{1,3}(?:\s*,\s*\d{1,3}){31,63}\s*\]")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str


def scan_text(name: str, text: str) -> list[Finding]:
    findings = []
    for rule, pattern in _RULES.items():
        for match in pattern.finditer(text):
            if rule == "personal-email" and match.group().endswith("@users.noreply.github.com"):
                continue
            findings.append(Finding(name, text.count("\n", 0, match.start()) + 1, rule))
    for match in _URL.finditer(text):
        try:
            url = urlsplit(match.group().rstrip(".,;"))
            allowed = (
                url.scheme == "https" and url.hostname in ALLOWED_HOSTS
                and not url.username and not url.password and not url.query and not url.fragment
                and url.port in (None, 443)
            )
        except ValueError:
            allowed = False
        if not allowed:
            findings.append(Finding(name, text.count("\n", 0, match.start()) + 1, "unreviewed-url"))
    for match in _BASE58.finditer(text):
        if re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", match.group()):
            continue
        findings.append(Finding(name, text.count("\n", 0, match.start()) + 1, "possible-wallet-or-key"))
    for match in _BYTE_ARRAY.finditer(text):
        values = [int(value) for value in re.findall(r"\d+", match.group())]
        if len(values) in (32, 64) and all(0 <= value <= 255 for value in values):
            findings.append(Finding(name, text.count("\n", 0, match.start()) + 1, "possible-keypair-array"))
    return findings


def scan_blob(name: str, content: bytes) -> list[Finding]:
    filename = Path(name).name.lower()
    if filename.startswith(".env") or re.search(r"\.(?:pem|key|p12|pfx|sqlite3?|db|log)(?:-|$)", filename):
        return [Finding(name, 0, "sensitive-file-type")]
    if len(content) > MAX_FILE_BYTES:
        return [Finding(name, 0, "oversized-file")]
    try:
        decoded = content.decode("utf-8")
    except UnicodeError:
        return [Finding(name, 0, "binary-file-needs-review")]
    if any((ord(character) < 32 and character not in "\t\n\r") or ord(character) == 127 for character in decoded):
        return [Finding(name, 0, "binary-file-needs-review")]
    return scan_text(name, decoded)


def _git(root: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *arguments], check=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=30,
    ).stdout


def scan(root: Path, history: bool = False) -> tuple[list[Finding], int, int]:
    root = root.resolve()
    findings = []
    file_count = 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if set(relative.parts) & SKIP_DIRECTORIES:
            continue
        if path.is_symlink():
            findings.append(Finding(relative.as_posix(), 0, "symbolic-link-needs-review"))
            continue
        if not path.is_file():
            continue
        file_count += 1
        with path.open("rb") as source:
            findings.extend(scan_blob(relative.as_posix(), source.read(MAX_FILE_BYTES + 1)))
    revision_count = 0
    if history:
        revisions = _git(root, "rev-list", "--all").decode("ascii").splitlines()
        revision_count = len(revisions)
        for revision in revisions:
            metadata = _git(root, "show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", revision)
            findings.extend(scan_blob(f"history/{revision[:12]}/commit", metadata))
            for entry in _git(root, "ls-tree", "-rz", revision).split(b"\0"):
                if not entry:
                    continue
                meta, raw_name = entry.split(b"\t", 1)
                mode, kind, object_id = meta.decode("ascii").split()
                name = raw_name.decode("utf-8")
                label = f"history/{revision[:12]}/{name}"
                if mode != "100644" or kind != "blob":
                    findings.append(Finding(label, 0, "non-regular-git-entry"))
                    continue
                size = int(_git(root, "cat-file", "-s", object_id))
                if size > MAX_FILE_BYTES:
                    findings.append(Finding(label, 0, "oversized-file"))
                    continue
                findings.extend(scan_blob(label, _git(root, "cat-file", "blob", object_id)))
    return findings, file_count, revision_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="also inspect every reachable commit and author identity")
    arguments = parser.parse_args()
    try:
        findings, files, revisions = scan(Path(__file__).resolve().parents[1], arguments.history)
    except (OSError, UnicodeError, subprocess.SubprocessError, ValueError) as error:
        print(json.dumps({"status": "error", "error_type": type(error).__name__}))
        return 2
    for finding in findings:
        print(f"{finding.path}:{finding.line}: {finding.rule}")
    print(json.dumps({
        "status": "pass" if not findings else "review_required", "files": files,
        "revisions": revisions, "findings": len(findings), "scope": "heuristic checks only",
    }, sort_keys=True))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
