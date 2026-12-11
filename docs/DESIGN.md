# Design

## Purpose

The model answers a narrow question: can local execution bookkeeping preserve
its invariants when requests repeat, workers run at the same time, and status
evidence arrives in a different order?

It does not determine whether a transaction is safe to sign. It does not send a
transaction. Synthetic identifiers and opaque byte strings keep the example
separate from a live wallet or a trading strategy.

## Intent registration

An intent has an identifier, a SHA-256 message digest, and a last valid block
height. Registration fixes these values. An exact retry is idempotent. A retry
that changes the message or its validity bound is rejected.

The hash binds exact bytes. It is not a signature, an authorization token, or a
Solana transaction parser. The registration caller remains a trusted authority.

Heights are integers. Booleans are rejected even though Python treats them as
integer subclasses. Heights must fit the non-negative signed 64-bit range used
by the database.

## Claim boundary

Claim checks and writes occur in one `BEGIN IMMEDIATE` transaction. A claim:

1. Requires an existing intent.
2. Requires the same message bytes that were registered.
3. Requires an observed block height no greater than the stored last valid
   block height.
4. Binds one synthetic transaction identifier to the intent.
5. Commits before returning success to the caller.

The observed height is an input from the caller. The model does not verify its
freshness or obtain it from a network. Slots and block heights are different
fields; an observation slot does not serve as an expiry check.

A unique transaction identifier cannot be assigned to a second intent. An
identical repeated claim does not grant another attempt. A changed binding is
rejected.

Duplicate prevention is scoped to a stable intent identifier. Cooperating
callers must use that same identifier for the same intended action. Two
separately registered identifiers can contain identical message bytes.

The guarantee covers cooperating callers that use the same SQLite file on one
host. It does not cover callers that bypass the journal, remove its records,
restore an older database, or use independent database files.

## The uncertain-send window

There is no atomic transaction spanning SQLite and a blockchain submission. The
model records the local claim first. That leaves two distinct failure cases:

| Stop point | Result after restart |
| --- | --- |
| Before the claim commits | The uncommitted change rolls back; the intent can still be claimed. |
| After the claim commits | The claim remains; the model does not permit another attempt. |

The second case can lose availability. A worker may stop before it sends
anything. A worker may also send something and stop before it records a
response. The journal cannot distinguish these cases from local state alone.

No timeout, failed observation, or process restart clears a claim. A production
system would need a separate, reviewed reconciliation policy. This reference
model intentionally provides no retry or reconciliation override.

SQLite transaction guarantees also depend on the filesystem and storage stack.
Process-stop tests do not prove resistance to every power-loss or hardware
failure mode.

## Observation evidence

An observation contains:

- A unique synthetic event identifier.
- The claimed synthetic transaction identifier.
- A commitment label: `processed`, `confirmed`, or `finalized`.
- A slot number.
- An explicit Boolean execution result.

An identical event repeated under the same identifier is idempotent. Reusing
that identifier for different content is an error. Unknown transaction
identifiers are rejected.

The reducer first selects the strongest recorded commitment. It then compares
the `(slot, success)` pairs at that level:

| Strongest evidence | Derived result |
| --- | --- |
| No observations | No commitment, slot, or outcome. |
| One distinct pair | That slot and its success or failure result. |
| More than one distinct pair | `needs_reconciliation` is true; slot and outcome are unset. |

Lower commitment evidence remains stored but cannot replace a stronger result.
For example, later `processed` evidence cannot erase recorded `finalized`
evidence. Two conflicting finalized reports retain the `finalized` evidence
label but produce no trusted outcome. The label describes the input reports,
not a conclusion independently verified by this model.

The reducer uses the set of recorded evidence, not the last event received.
Equivalent evidence sets therefore produce the same view. A stronger evidence
level can supersede a conflict at a weaker level. Authentication and source
selection must happen outside this model.

## Synthetic status input

Version 1 accepts a `status` command alongside `register`, `claim` and
`observe`. It represents one synthetic item from a status lookup. A caller
supplies the synthetic transaction identifier separately. The fixture never
contains a signature, RPC endpoint or full RPC envelope.

```json
{"op":"status","transaction_id":"demo:tx-pending","event_id":null,"value":null}
```

An empty lookup must name an existing claim and carry a null event identifier.
It changes neither the journal nor the observation count. Repeating an empty
lookup therefore cannot erase a prior result or permit another claim.

```json
{"op":"status","transaction_id":"demo:tx-pending","event_id":"demo:sample","value":{"slot":901,"confirmationStatus":"confirmed","err":null}}
```

A nonempty item requires an event identifier and exactly three fields.

| Field | Accepted input | Mapping |
| --- | --- | --- |
| `slot` | Non-negative integer in the journal's range | Transaction slot |
| `confirmationStatus` | `processed`, `confirmed` or `finalized` | Evidence level |
| `err` | `null` or the literal `"synthetic:failure"` | Success or failure |

The replay command maps the item to an ordinary `Observation`. Both input
forms use the same event identity checks and database transaction. A missing
level, unrecognized error or extra field falls outside this small projection
and is rejected. Real responses can contain fields and variants outside
this format. See the [field definitions](https://solana.com/docs/rpc/http/getsignaturestatuses)
and [worked examples](../RESEARCH.md).

## Replay and test boundaries

Replay applies a synthetic fixture to a fresh temporary journal. It lets a
reviewer reproduce the model's output without private source code, live chain
data, or access credentials. It is not a replay of Solana program execution.

`snapshot_sha256` fingerprints the reduced final snapshot. It does not
authenticate the fixture or prove that the complete event history is unchanged.
Distinct histories can produce the same final view.

The test suite covers the local contract, including rejected inputs, duplicate
requests, concurrent claims, persisted state, and observation ordering. Fault
tests exercise the supplied database transaction boundary. They do not model a
real network outage or prove correctness of an external sender.

## Sources

- [Solana sendTransaction](https://solana.com/docs/rpc/http/sendtransaction)
- [Solana getSignatureStatuses](https://solana.com/docs/rpc/http/getsignaturestatuses)
- [SQLite transaction control](https://www.sqlite.org/lang_transaction.html)
