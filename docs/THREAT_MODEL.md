# Threat Model

## System and assets

The system is a local Python library and replay command with a SQLite journal.
It has no network listener, RPC client, wallet, or signer. Supplied fixtures are
synthetic.

The assets protected by this model are:

- The immutable relationship between an intent and its message digest.
- The single local claim for an intent.
- The unique relationship between a transaction identifier and an intent.
- Recorded status evidence and the reproducibility of its derived view.

The system does not hold funds or enforce a real spending limit.

## Trust boundaries

| Boundary | Assumption |
| --- | --- |
| Registration caller | May approve an intent and its exact message bytes. |
| Claim caller | Supplies a current observed block height and follows the returned result. |
| Observation caller | Has already selected and authenticated its evidence source. |
| Database path and filesystem | Controlled by the operator; not writable by an untrusted party. |
| Worker coordination | All participating workers use the same database file on a local filesystem. |
| Python and SQLite | Their installed implementations and runtime environment are trusted. |

Synthetic identifier validation catches malformed inputs. It does not establish
identity or authorization. The database is not encrypted and is not a signed,
tamper-evident audit log.

## Failures considered

| Failure | Control | Practical limit |
| --- | --- | --- |
| Two workers claim one intent at the same time | One SQLite write transaction covers the decision and the write. | Callers must share the same database and honour the result. |
| A retry supplies different message bytes | Compare their SHA-256 digest with the registered digest. | A trusted caller can still register the wrong intent initially. |
| One transaction identifier is reused for another intent | Unique database binding. | Identifiers are synthetic labels, not verified signatures. |
| A process stops during a write | Database rollback for uncommitted changes. | The test environment does not reproduce every storage failure. |
| A process stops after claiming | The committed claim persists. | The model may block work that was never sent. |
| A delayed status arrives | Derive the view from the strongest recorded commitment. | The model does not authenticate commitment claims. |
| A status lookup returns no item | Preserve the claim and all existing observations. | Missing information cannot resolve the send outcome. |
| A slot is mistaken for a block height | The claim and status inputs use separate fields. | The caller must supply the right quantity in each field. |
| Strongest-level evidence disagrees | Require reconciliation; expose no trusted slot or outcome. | No automatic resolution policy is supplied. |
| An event identifier is reused with different content | Reject the conflicting record. | Separate identifiers can still carry false evidence from a trusted caller. |
| An invalid type, bound, or identifier enters the API | Validate before mutation. | Input validation is not a substitute for access control. |

## Outside the model

An actor with write access to the database can alter or remove records. A
privileged caller can bypass the journal or create a new one. Neither action is
prevented here.

Callers must share a stable intent identifier for the same intended action.
Registering a new identifier for identical bytes creates a separate intent;
this model does not infer that the two intents describe the same action.

A false `finalized` observation from a trusted caller can become the strongest
evidence. The model offers no consensus proof, provider quorum, or authenticated
RPC transport. A false block height can also invalidate the caller's intended
expiry policy.

The journal does not coordinate separate hosts. Copying its file to another
machine does not create a distributed lock. Restoring an old backup can remove
previously committed claims. These require separate operational controls.

The project also does not address trading strategy leakage, production access
control, secret storage, dependency compromise outside the standard library,
or application-level program instruction safety.

## Review interpretation

Passing tests provide evidence for the tested local invariants. They do not
certify a deployment, prove absence of vulnerabilities, or establish that a
live transaction executed exactly once.

Only synthetic data belongs in fixtures and examples. Review the complete
staged diff and commit history before publication. A pattern-based publication
check can miss confidential information that does not resemble a known secret.
