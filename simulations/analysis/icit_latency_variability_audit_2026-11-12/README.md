# Recoverability audit: packet-latency variability

This read-only audit uses only the frozen ICIT results from `icit2027_editorial_synthesis_2026-10-27` (cutoff `2026-10-27T16:43:14-03:00`). It does not run simulations or read later C4 results into the paper dataset.

Run from the repository root:

```bash
python3 simulations/analysis/icit_latency_variability_audit_2026-11-12/extract_latency_histograms.py
```

The script streams the compressed `.sca.gz` histograms, checks histogram sample counts against the preserved receiver CSVs, and writes:

- `per_execution_latency_variability.csv`: packet and completed-image latency histogram statistics per execution/flow/receiver;
- `latency_variability_summary.csv`: medians and observed run-level ranges of per-run standard deviation;
- `paired_C2_C3_latency_variability.csv`: run-paired C2/C3 differences, including calendar-signature checks;
- `audit_manifest.json`: cutoff, source hashes, coverage, reconciliation, and output hashes;
- `audit.md`: interpretation, selected numerical results, and limits.

“Standard deviation” here describes the delay distribution within one run. It is recoverable for all 750 frozen executions, but is not ordered packet-to-packet IPDV/jitter. Missing packets and incomplete images are not in the latency histograms and must be analyzed with the preserved loss/completion metrics.
