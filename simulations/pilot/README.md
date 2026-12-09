# Exploratory pilots

This directory contains isolated studies that inform, but do not replace, the P1 experiments. Each pilot retains its own protocol, configuration, results, and limitations.

- [C4 CBS/TAS study — consolidated report](README_C4_CBS_TAS.md): history, corrections, final reconciled evidence, and prospective C4 recommendation.
- [Reclassification pilot results](reclassification/results/analysis_corrected.md): historical pilot that informed the common PCP/TC mapping. Its results are excluded from official campaign aggregates.
- [`jitter_ipdv_screen/`](jitter_ipdv_screen/README.md): 12 short L0/A0 runs completed for packet-order IPDV instrumentation. Treat run completion as technical evidence only; verify effective TAS gates before using that arm as a gate comparison.
- [`jitter_l2a1_determinism/`](jitter_l2a1_determinism/README.md): 15 short L2/A1 runs and per-run IPDV summaries. The intended D3_TAS arm had empty gate schedules, so it is not a valid TAS contrast; the pilot's synthesis documents the limit.
- Read-only follow-up analyses are in [`../analysis/icit_latency_variability_audit_2026-11-12/`](../analysis/icit_latency_variability_audit_2026-11-12/), [`../analysis/icit_temporal_predictability_2026-11-12/`](../analysis/icit_temporal_predictability_2026-11-12/), and [`../analysis/c4_final_validation_variability_2026-12-09/`](../analysis/c4_final_validation_variability_2026-12-09/). They analyze latency spread and upper-tail concentration; they do not reconstruct packet-order jitter for the official campaign.

The C4 exploration is closed and its absolute profile was used in the completed 180/180 C4 matrix. The campaign dashboard still reports `official_c4_validated=false`; use the campaign checkpoint and ledger for current status. Pilot result directories and compiled runtime copies are local, ignored artifacts, not source files to commit.
