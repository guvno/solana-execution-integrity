# Solana Execution Integrity

An offline reference model for the parts of an execution system that must stay
consistent when workers race, a process stops, or status events arrive out of
order.

The project uses Python and SQLite from the standard library. All supplied data
is synthetic. It does not connect to Solana, hold keys, sign transactions, or
place trades.

## Research result

**360 arrival orders, one replay result.** A single fixture contains a delayed
failure, a repeated success and two conflicting reports. Keeping the last
arrival reports failure for A in 90 orders. Even when stronger reports take
priority, breaking ties by arrival gives B 180 successes and 180 failures.
The journal preserves A's finalized success and leaves B unresolved in every
order.

[Read the experiment and comparison table](RESEARCH.md) ·
[Inspect the input](fixtures/lifecycle.json) ·
[Check the measured results](docs/RESULTS.json)

From a full Git checkout, use Python 3.11 or later and Git to reproduce the
tests, history check, 360 CLI replays and artifact hashes in one command.

```sh
python3 -m scripts.verify
```

For a quick example, run `python3 -m execution_integrity replay fixtures/lifecycle.json`.
Expect 11 commands and 9 applied operations. The first transaction has
`outcome: "success"`. The second has `outcome: null` and
`needs_reconciliation: true`.

## What it tests

| Question | Control in this model |
| --- | --- |
| Can two workers claim the same intent? | A write transaction permits one durable claim. |
| Can a retry change the message? | Registration binds the intent to the SHA-256 digest of its exact bytes. |
| Can one transaction identifier belong to two intents? | A database constraint rejects the second binding. |
| Can a restart silently permit another attempt? | A committed claim stays claimed. There is no automatic reclaim. |
| Can a late event replace stronger evidence? | The observation view uses the strongest recorded commitment level. |
| What if the strongest evidence disagrees? | The view requires reconciliation and exposes no trusted outcome. |
| Does a missing status mean failure? | An empty poll adds no evidence. A reported execution error is separate. |
| Can the same input be reviewed again? | A fixture can be replayed in a fresh temporary database. |

These are local invariants. They do not establish exactly-once execution on a
blockchain or prove that an external status report is true.

## Run locally

Use Python 3.11 or later. No package download is needed. Run these commands from
the repository root:

```sh
python3 -m unittest discover -s tests -v
python3 -m execution_integrity replay fixtures/lifecycle.json
python3 -m execution_integrity replay fixtures/status-window.json
python3 scripts/check_publication.py
```

The replay command uses a temporary database and prints the resulting state. The
tests create their own temporary files. The publication check is a separate
repository hygiene check; it is not a proof that a file is safe to publish.

After committing, include reachable Git history in the publication review:

```sh
python3 scripts/check_publication.py --history
```

This mode also checks commit author and committer metadata. The email heuristic
allows GitHub noreply addresses; it flags other email addresses for review. It
does not prove that a name, a GitHub identity, or the text itself is appropriate
to disclose. Review the files and history manually as well.

## How it works

1. Register an intent with a synthetic identifier, message bytes, and a last
   valid block height.
2. Claim the intent in a SQLite write transaction. Check the message digest and
   the observed block height before recording the claim.
3. Record synthetic status observations for the claimed transaction identifier.
4. Derive a view from the complete recorded evidence, independent of arrival
   order.

A claim must be durable before any hypothetical external send. This order
favours duplicate prevention over availability. A stop after the claim and
before a send can leave an intent blocked even though nothing was sent. The
model does not guess what happened or reset the claim.

The claim state and the observation result are separate. A successful or failed
observation does not grant permission to create a second attempt.

```mermaid
flowchart TD
    R[Registered intent] --> C{Claim checks pass?}
    C -->|No| E[Reject without changing the intent]
    C -->|Yes| D[Commit one local claim]
    D --> P[Read status]
    P -->|Empty poll| U[Keep current view]
    P -->|Report| S[Collect strongest evidence]
    S --> T{One distinct slot and outcome pair?}
    T -->|Yes| O[Show reported success or failure]
    T -->|No| X[Leave outcome unset for reconciliation]
```

The claim remains reserved in all three observation branches. See the
[status and expiration examples](RESEARCH.md#experiment-2-missing-status-and-expiration)
for the difference between an empty poll and a reported failure.

## Scope

This repository models application bookkeeping around a Solana-style execution
workflow. It uses the commitment labels `processed`, `confirmed`, and
`finalized`, but it does not implement Solana consensus or an RPC adapter.

The following are outside its scope:

- Signature verification, key custody, and transaction authorization.
- Parsing Solana wire transactions or validating program instructions.
- Fork selection, provider authentication, and independent finality checks.
- Durable nonce handling, blockhash refresh, and automatic transaction retries.
- Coordination across hosts, replicated databases, or network filesystems.
- Production deployment guarantees, strategy performance, and profit estimates.

The digest check detects a change in bytes. It does not authenticate who approved
those bytes. A caller must protect the database and the inputs used to create an
intent. Read the [design](docs/DESIGN.md) and [threat model](docs/THREAT_MODEL.md)
before adapting any part of this code.

## Project layout

| Path | Purpose |
| --- | --- |
| `execution_integrity/` | Journal, observation rules, and replay command. |
| `tests/` | Local regression, concurrency, and recovery tests. |
| `fixtures/` | Synthetic replay inputs. |
| `scripts/` | CLI experiments, reproducibility checks and publication hygiene. |
| `docs/` | Design, trust boundaries, and review notes. |

## Origin and review

This is a purpose-built reference model. It was written independently for this
repository with AI assistance. It was not extracted from a private trading
codebase, and its tests are not an audit of any private deployment.

The repository makes no claim of a CVE, bug bounty award, external security
certification, or mainnet vulnerability discovery. Test results apply to the
version that was run and to the assumptions documented here.

The [initial review](docs/REVIEW.md#initial-review) preserves the original results and
resolved findings. The [current study](RESEARCH.md) adds two comparison
policies, a complete ordering experiment and synthetic status examples.

Maintained by [mondo](https://0xmondo.xyz/).

## CI template

[The prepared workflow](docs/ci-checks.example.yml) targets Python 3.11, 3.12,
and 3.13, uses pinned actions, and gives them read-only repository access.
It runs the same verification command shown above. The template is inactive.
The [measured runs](docs/REVIEW.md#follow-up-validation) were local.

## References

- [Solana: sendTransaction](https://solana.com/docs/rpc/http/sendtransaction).
  Acceptance by an RPC service does not establish that a transaction executed.
- [Solana: getSignatureStatuses](https://solana.com/docs/rpc/http/getsignaturestatuses).
  Status responses include commitment and execution error information.
- [SQLite: transactions](https://www.sqlite.org/lang_transaction.html).
  SQLite permits one write transaction at a time. This model uses that local
  coordination boundary.

## License

[MIT](LICENSE).
