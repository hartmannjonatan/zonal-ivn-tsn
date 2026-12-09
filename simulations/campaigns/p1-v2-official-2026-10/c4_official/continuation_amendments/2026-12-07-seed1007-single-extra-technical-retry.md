# C4 continuation amendment: one additional technical retry for seed 1007

Date: 2026-12-07 (America/Sao_Paulo)
Snapshot: `c4-d3-fee029e1ee116b48`
Execution: `C4_L2_A1_seed1007`

The user explicitly authorized one additional technical attempt for this exact
position after the frozen one-replacement allowance had been consumed. The two
prior invalid attempts remain preserved in `results/C4/technical_attempts.jsonl`:

1. 2026-11-12: OMNeT++ was interrupted during simulation; no valid result.
2. 2026-12-07: NED package discovery failed before network initialization
   because the broad NED root included the jitter pilot's duplicate source;
   no valid result.

The NED discovery defect is corrected by excluding only
`zonal_ivn_tsn.simulations.pilot.jitter_ipdv_screen`, and was verified with a
configuration-query-only OMNeT++ invocation. The user authorized exactly one
additional attempt at the same seed and snapshot. The runner encodes this
single exception with `prior_attempts == 2`; it does not relax the general
one-replacement policy. Any failure of this additional attempt will stop the
campaign for manual review and will not be retried automatically.

This amendment does not change the C4 treatment, workload, calendar, CBS,
GCL, clocks, buffers, criteria, or any previously accepted result.
