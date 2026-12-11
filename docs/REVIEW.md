# Review and validation

## Follow-up validation

On 2026-12-12 (Asia/Seoul), two local Linux ARM64 runs used the same
[19 recorded artifacts](RESULTS.json). Each run invoked
`python3 -m scripts.verify` with the indicated interpreter.

| Python | SQLite | Tests passed | Skipped | Orders matched | SHA-256 matches |
| --- | --- | ---: | ---: | ---: | ---: |
| 3.11.15 | 3.50.4 | 109 | 0 | 360 | 19 |
| 3.12.3 | 3.45.1 | 109 | 0 | 360 | 19 |

Both runs reproduced the [policy comparison](../RESEARCH.md) and the
original lifecycle fingerprint. The additional 13 tests cover synthetic
status handling and the design of the ordering experiment. The x86_64 results
below apply only to the initial revision. No hosted CI result is claimed.

### Regression evidence

| Case | Earlier behavior or comparison | Current check |
| --- | --- | --- |
| Empty status vs reported failure | The initial CLI rejected the new `status` command as unknown. | [Replay both cases](../fixtures/status-window.json) and check the distinct outcomes in [test_status.py](../tests/test_status.py). |
| Inclusive expiry boundary | The original journal already rejected expired claims. | The [expired example](../fixtures/expired.json) changes only the height of the first claim and expects exit code 2. |
| Delayed and conflicting reports | Two comparison policies can change their answer when input order changes. | [test_study.py](../tests/test_study.py) checks the counterexamples. The full CLI experiment compares all 360 orders. |

The fixture, code, tests and template hashes in [RESULTS.json](RESULTS.json)
identify the material used for this follow-up. To update the record after
a change, inspect the output of `python3 -m scripts.study` and the mapping
returned by `scripts.verify.artifact_hashes()`. Review any difference before
updating the corresponding fields and rerunning the verifier.

## Initial review

The remaining sections preserve the initial review. Its 96-test counts,
12 hashes and [validation record](VALIDATION.json) apply to the original
source revision. The current experiment retains that lifecycle result as a
compatibility check.

Review date: 2026-12-12 (Asia/Seoul).

### Scope and method

This review covers the initial, independently written reference model, its
synthetic fixture, tests, documentation, publication checker, and CI template.
It does not cover a private deployment or a Solana network service.

The implementation used AI assistance. Separate AI review and test passes
checked the authoring pass. This is a recorded source review, not independent
third-party certification or a commercial penetration test.

### Measured local results

Environment: Linux x86_64, Python 3.12.16, SQLite 3.53.1.

A second run used Linux aarch64, Python 3.12.3, and SQLite 3.45.1. The same 96
tests passed without skips or failures. The 12 recorded artifact hashes and
the lifecycle snapshot fingerprint matched. That run tested source commit
`94778715f4a88468330fcabc68cdce4eeb433bbb`. The initial documentation
update at `02439a3` left those executable artifacts unchanged.

| Check | Result |
| --- | --- |
| Standard-library test suite | 96 tests passed; no skips or failures. |
| Durable journal tests | 36 passed, including competing connections and subprocess exits. |
| Observation reducer tests | 20 passed, including permutations and conflicting finality. |
| Replay and CLI tests | 20 passed, including malformed JSON, size limits, and special files. |
| Publication checker tests | 20 passed, including generated secret shapes and commit identity checks. |
| Supplied lifecycle replay | 11 commands; 9 applied operations. |
| Lifecycle outcome | One finalized success and one unresolved strongest-tier conflict. |
| Python compilation | Source, scripts, and tests compiled without syntax errors. |

The lifecycle snapshot fingerprint is
`c77ed8f7809f89f9a159159bf17e4aa6c8fc9bffe377b28f83c957a4d5d3fb2b`.
It identifies the reduced snapshot, not an authenticated event history.

The concurrency tests use eight independent connections. Fault tests stop a
child process before a database commit and after a committed claim. These tests
do not emulate a physical power failure or a blockchain submission.

The initial CI template targeted Python 3.11, 3.12, and 3.13. The initial
review exercised only Python 3.12 locally.

### Issues found and fixed before the first commit

| ID | Finding | Change and evidence |
| --- | --- | --- |
| SEI-R001 | Low availability issue: a non-regular fixture file could block the CLI. | Open without blocking where supported; require a regular file before reading. A named-pipe regression returns a structured error promptly on Linux. |
| SEI-R002 | Publication-check gap: some binary control bytes decode as UTF-8. | Flag control bytes; keep normal text whitespace. A generated NUL/control-byte test passes. |
| SEI-R003 | Publication-check gap: URL fragments were not checked. | Flag fragments as well as credentials and query strings. A generated URL test passes. |

These are findings in this new local model and its review tooling. They are not
CVEs or claims about another project.

### Privacy and provenance review

All supplied identifiers, payloads, and fixture events were created for this
repository. No private repository, commit history, transaction log, strategy,
watch list, account balance, credential, or deployment configuration was used.
The public maintainer name, GitHub account, and portfolio URL are intentional.

The checker covers selected token formats, private key markers, possible key
arrays and addresses, personal emails, unreviewed URLs, local user paths,
binary/control-byte files, and selected file types. With `--history`, it also
checks all reachable commits and author/committer metadata. Findings print
locations and rule names rather than matched secret text.

Source review found no trading rules or operational details to remove. Pattern
checks cannot prove the absence of confidential meaning. Review new changes
and their history before any later publication.

### Reproduce the initial review

Run these commands from a Git checkout of `02439a3` to reproduce the initial
96-test suite. For the current revision use `python3 -m scripts.verify`.

```sh
python3 -m unittest discover -s tests -v
python3 -m execution_integrity replay fixtures/lifecycle.json
python3 -m compileall -q execution_integrity scripts tests
python3 scripts/check_publication.py --history
```

[VALIDATION.json](VALIDATION.json) records hashes of the reviewed executable
artifacts, test files, fixture, and workflow template. The recorded local test result
applies to those bytes. Future edits require a new run.

### Remaining limits

No unresolved blocker was found for this offline model under the documented
trust assumptions. That conclusion does not establish production readiness.
There is no real signer, signature verification, RPC authentication, consensus
proof, distributed lock, transaction sender, or automatic retry mechanism.
Duplicate prevention needs a stable intent identifier and one shared local
database. A committed claim can remain blocked without a known send outcome.

Only Linux was exercised in these runs. Cross-platform filesystem,
database locking, and special-file behaviour require separate validation.
