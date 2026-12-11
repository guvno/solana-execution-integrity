# When the last report disagrees

Can a local journal give the same answer for every arrival order of a fixed
set of transaction status reports? What should it say when two reports of
equal strength disagree?

The [experiment](scripts/study.py) runs the public replay command once per
distinct ordering of the six reports in [lifecycle.json](fixtures/lifecycle.json).
Across **360 orders**, the journal returned **one identical report**. A rule that
kept the last arrival reported failure for A in **90** orders. A rule that
preferred stronger evidence still decided B by arrival order in **all 360**.

## Reproduce the result

Use a full Git checkout with Git and Python 3.11 or later. No third-party
Python package or network connection is required after checkout.

```sh
python3 -m scripts.verify
```

This runs the unit tests, checks publication hygiene including reachable
history, then compares fresh measurements and file hashes with
[RESULTS.json](docs/RESULTS.json). It starts a fresh Python process and SQLite
journal for every ordering. Allow time for several hundred CLI launches.
To print the measurements alone, run `python3 -m scripts.study`.

## Experiment 1. Delivery order

Keep the first five commands fixed. They register two intents and include a
duplicate claim. Permute only the six subsequent observations. The table
uses short labels for the synthetic transactions and events.

| Subject | Event | Level | Slot | Reported result | Copies |
| --- | --- | --- | ---: | --- | ---: |
| A | a1 | processed | 101 | success | 1 |
| A | a2 | finalized | 101 | success | 2 |
| A | a3 | processed | 100 | failure | 1 |
| B | b1 | confirmed | 111 | success | 1 |
| B | b2 | confirmed | 112 | failure | 1 |

The two deliveries of a2 are identical, including their event identifier.
This gives 6! / 2! = 360 distinct input sequences. The two baselines read
the raw sequence, including repeats. The journal stores an identical event
once. All three policies see the same inputs.

1. **Last arrival** keeps the most recent report for each transaction.
2. **Strongest, last on ties** replaces a report when the new level is
   stronger or equal.
3. **Journal** selects the strongest level, then checks all distinct
   `(slot, success)` pairs at that level. If they disagree, it leaves the slot
   and outcome unset and requests reconciliation.

| Policy | A finalized success | A failure | B success | B failure | B unresolved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Last arrival | 180 | 90 | 180 | 180 | 0 |
| Strongest, last on ties | 360 | 0 | 180 | 180 | 0 |
| Journal | **360** | **0** | **0** | **0** | **360** |

Each column counts orders out of 360. The remaining 90 A results under
last arrival are processed successes. The A and B columns describe different
transactions in the same runs.

### Two small cases explain the counts

**A delayed failure.** Deliver a2, then a3. The last report says failure,
but the finalized report says success. The last-arrival policy chooses
failure. Both strength-aware policies preserve finalized success. Of A's
four deliveries, one is a failure. It arrives last for A in exactly one
quarter of the distinct orders.

**A tie without agreement.** Deliver b1, then b2. Reverse those two reports.
Both baselines flip their answer. Each ordering of the pair occurs 180 times.
The journal retains the confirmed level and asks for reconciliation in
both cases. The experiment has no independent evidence of B's true outcome.

The [study tests](tests/test_study.py) check the input multiset, both
counterexamples and the original snapshot. The baselines are comparison
rules constructed for this study. Neither represents a previous release.

### What is compared

The runner first replays the original file. For each ordering it compares the
**entire parsed CLI report** against that reference and independently hashes
the returned snapshot. Every report has 11 commands, 9 applied changes and
the same reduced state. The original [validation record](docs/VALIDATION.json)
also fixes the expected lifecycle fingerprint across revisions.

## Experiment 2. Missing status and expiration

Replay two small fixtures through the same entry point.

```sh
python3 -m execution_integrity replay fixtures/status-window.json
python3 -m execution_integrity replay fixtures/expired.json
```

The second command intentionally exits with code `2`. The
[regression tests](tests/test_status.py) check that it emits an error on
standard error and no success report.

| Input | Expected observation |
| --- | --- |
| Claim at height 120 with last valid height 120 | Accepted at the inclusive boundary |
| Same first claim at height 121 | Rejected as expired |
| Empty status for a claimed transaction | Zero observations and no outcome |
| A reported status with a null error | Success at its stated level |
| Finalized failure, then an empty poll and weaker success | Failure at slot 902 remains visible |

The [status fixture](fixtures/status-window.json) deliberately uses slots
901 and 902 alongside block height 120. Comparing a slot to the last valid
block height would mix two different quantities. The fixture processes nine
commands and applies seven changes. The empty polls contribute no evidence.

The model uses a small projection of a single status item, documented in
[Design](docs/DESIGN.md#synthetic-status-input). Solana documents the
[status response fields](https://solana.com/docs/rpc/http/getsignaturestatuses),
the [last valid block height](https://solana.com/docs/rpc/http/getlatestblockhash),
and the [observed block height](https://solana.com/docs/rpc/http/getblockheight)
separately. The [confirmation guide](https://solana.com/docs/advanced/confirmation)
describes the expiration comparison.

## Interpretation and limits

These counts exhaust the distinct orders of one synthetic input. They do
not estimate the frequency of delayed reports or errors on a live network.
The experiment holds registration and claims fixed. It does not enumerate
worker schedules, authenticate reports, or prove chain finality. The
separate [concurrency and restart tests](tests/test_journal.py) exercise
the local persistence boundary.

The trade-off is explicit. A worker that stops after claiming may have sent
nothing. The journal preserves its claim even if a poll returns no status.
Resolving that uncertainty requires evidence outside this model.
