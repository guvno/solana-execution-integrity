# Security

## Scope

This repository is an offline reference model. Security reports should concern
its source, tests, workflow configuration, or documented local invariants.

Do not send production keys, seed phrases, access tokens, private transaction
data, or confidential source code. A small synthetic example is usually enough
to describe a defect in this model.

## Reporting

For a sensitive report, use GitHub's private vulnerability reporting option if
it is enabled for this repository. Otherwise, contact the maintainer through
[the GitHub profile](https://github.com/guvno) to arrange a private channel before
sharing details. Do not assume that a public issue or pull request is private.

Include the affected commit, the violated local invariant, a minimal synthetic
input, and the expected and observed behaviour. There is no guaranteed response
time, bug bounty, or formal support commitment.

## Safe use

Run the examples with synthetic data in a local environment. Keep the journal
file under operator control. Do not use this model as a wallet, signer, RPC
authenticator, or production authorization boundary.

Review the [threat model](docs/THREAT_MODEL.md) before adapting the code. Reported
and tested results apply only to this repository, not to other systems used by
the maintainer.
