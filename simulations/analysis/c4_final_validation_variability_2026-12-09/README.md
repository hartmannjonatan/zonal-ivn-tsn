# C4 completion and variability audit

Read-only analysis of the completed 180-run C4 matrix, compared with the earlier C0/C1/C2 campaign results. Paper treatment labels are mapped in `analysis.md` and `analysis_manifest.json`.

Regenerate derived CSVs with:

```bash
python3 simulations/analysis/c4_final_validation_variability_2026-12-09/analyze.py
```

`per_execution_flow_metrics.csv` contains report metrics and latency-distribution variability by run/flow. `critical_group_per_run.csv` and `critical_group_summary.csv` summarize the maximum flow-level statistic within the radar and brake groups, keeping execution as the comparison unit. `paired_critical_group_deltas.csv` and `paired_C3_vs_C2_by_flow.csv` contain matched differences. The script checks report hashes, calendar signatures, and histogram sample counts before writing outputs. It does not run simulations.

Packet-latency standard deviation and slowest-1%-tail IQR describe latency spread without order. Neither is successive-packet IPDV. Continuous clock compliance was not verified. The official C4 status flag remains distinct from the matrix completion and per-run viability checks.
