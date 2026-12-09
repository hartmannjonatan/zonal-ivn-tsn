# C4 continuation amendment: exclude the jitter pilot NED tree

Date: 2026-12-07 (America/Sao_Paulo)
Snapshot: `c4-d3-fee029e1ee116b48`

## Cause

The official C4 command searches NED files recursively from `simulations/`.
The subsequently added `simulations/pilot/jitter_ipdv_screen/runtime/src`
contains a second `CatalogUdpApp.ned` whose declared package is
`zonal_ivn_tsn.applications`. Under the broad `simulations/` NED root,
OMNeT++ expects a package derived from the pilot directory path and exits
before network initialization. The failed `C4_L2_A1_seed1007` attempt on
2026-12-07 therefore produced no experimental result and was not a resource
failure.

## Narrow correction

`run_c4_campaign.py` now passes this NED package exclusion:

`zonal_ivn_tsn.simulations.pilot.jitter_ipdv_screen`

The existing official NED roots, network, INET sources, traffic, CBS, GCL,
clocks, buffers, and evaluation rules are unchanged. The exclusion only
prevents the separate pilot's duplicate NED source from entering the C4
model. The continuation wrapper permits this one exact source-file hash in
addition to the previously reviewed nonfunctional exceptions; the original
snapshot manifest and snapshot ID are unchanged.

Pinned runner SHA-256:
`899a272e9ff75df8580626cf8044e7ea2d04b22488bb664217c6a679fca9d11b`

Reviewed runner SHA-256:
`c074e6844bff3355b710aa13ab2c539bfaeb805eb347991c96312a7a72bb4dbc`

## Verification

A configuration-query-only check using the same NED roots and the exclusion
loaded `Validate_C4_L2_A1` successfully and reported one run (`-q numruns`).
This check did not execute a simulation. The continuation wrapper's regular
preflight remains required before any resumption.

## Attempt accounting

At the time this NED amendment was first recorded, the technical-attempt ledger
already contained two invalid attempts for
`C4_L2_A1_seed1007`: a 2026-11-12 interrupted simulation and the 2026-12-07
NED startup failure. The frozen manifest permits one audited replacement per
execution. The user subsequently authorized exactly one additional technical
attempt for this position; see
[`2026-12-07-seed1007-single-extra-technical-retry.md`](2026-12-07-seed1007-single-extra-technical-retry.md).
Do not delete or rewrite either attempt record.
