# C4 final matrix: deadline recovery and latency variability

**Cutoff:** 2026-12-09 09:13 −03:00. This is a new analysis cut; earlier article/publication cuts remain unchanged. No simulations were launched or modified for this analysis.

## Finding

The completed C4 matrix passes the implemented application and queue-stability criteria in all **180/180** runs: 30 seeds in each L0–L2 × A0/A1 cell. The 180 ledger entries are technically valid, all report zero drops and zero pending packets, and all pass sampled synchronization. Continuous synchronization compliance remains `not_verified`; C4 is also still marked `official_c4_validated=false` in its reports. Thus the evidence supports successful completion of this pilot/campaign matrix under the recorded checks, not a deterministic guarantee or an assertion of continuous clock compliance.

Against the article's calibrated-CBS treatment (historical campaign directory C3, called **C2** in the paper), this is a clear recovery in the observed domain. The historical C2 has **59/180** viable runs: 0/120 in L0/L1, 30/30 in L2/A0, and 29/30 in L2/A1. In L0/L1, all 120 C2 executions recorded overflow drops; 48 also triggered the queue-growth proxy. The C2 flow gates show failures in F06/F07 and incomplete camera deliveries, among other affected flows. C4 has no corresponding drops or failed application gates. In L2/A1, the one C2 failure (seed 1021) was a queue-stability failure without drops or a failed flow-level deadline flag.

The C4 result also has a measurable latency cost for the brakes. Across the 180 paired runs, the median per-run maximum of the three brake-flow p99s (F08–F10) is **76.81 µs** for C4, versus **24.81 µs** for C2. The largest observed brake packet latency in C4 is **78.460831 µs** (F08), leaving **21.539169 µs** to the 100 µs deadline. The largest observed F06 and F07 delays are 70.947668 µs and 66.212773 µs, respectively. C4 received all measured camera images: F02 449,940/449,940; F03 450,000/450,000; F04 450,000/450,000; F05 449,940/449,940, with no incomplete images in the reports.

## What the variability evidence says

The preserved artifacts do **not** retain packet order alongside each packet's latency. Therefore they cannot yield successive-packet IPDV, the usual packet-to-packet jitter measure. They do retain (i) the per-run standard deviation of the packet-latency distribution and (ii) samples from the slowest 1% of each flow's latency distribution, from which this analysis computes a within-tail IQR. These are complementary distribution-spread measures, not IPDV.

Using the execution as the unit, and for each execution taking the maximum across the flows in each group:

| Group metric, median across 180 runs | C0 (SP) | C1 (pre-shaping) | C2 (calibrated CBS) | C3 (joint CBS/TAS) |
|---|---:|---:|---:|---:|
| Radar group: maximum per-flow packet-latency SD (µs) | 5.71 | 5.09 | 31.58 | 8.08 |
| Brake group: maximum per-flow packet-latency SD (µs) | 9.83 | 9.83 | 3.30 | 23.73 |
| Brake group: maximum per-flow IQR within slowest 1% (µs) | 2.43 | 2.56 | 4.35 | **0.50** |

This is **not** evidence that C4 has lower jitter in general. For the full packet-latency distribution, C4's brake spread is larger: its per-run standard deviation is higher than C2 in 174/180 matched runs and higher than C0/C1 in 168/180. Its brake p99 and maximum are also higher, while remaining below the deadline. At the same time, the worst-flow slow-tail IQR is lower for C4 than each comparator in all 180 matched runs. That is a specific concentration of the extreme upper tail, accompanied by a shift to higher latency; it does not establish lower packet-to-packet jitter or a global determinism improvement.

The low brake-latency points for seeds 1006 and 1010 are retained. They reproduce the points noted in the earlier article-assets audit; this reanalysis does not remove them or assign them a physical cause.

For F06/F07, C4 reduces the per-run maximum p99 relative to C2 in low loads: the paired median reduction is **172.09 µs** in L0/A0 and **76.66 µs** in L1/A0 (75.5 µs in L1/A1). Across L2 the C4 and C2 radar p99s are essentially equal. C4's radar latency SD is much lower than C2 in low loads, where C2 has very large delays, but remains above C0/C1. This supports recovery from the calibrated-CBS low-load failures, not superiority over SP or pre-shaping.

Because C3−C2 changes the complete policy—including CBS reservations and their cross-load rule, clock synchronization, and TAS gates—these differences cannot be assigned to TAS alone. The official matrix has no same-reservation noTAS control. Earlier exploratory controls may help explain mechanisms but are not official additional repetitions.

## Scope and audit checks

- C4 checkpoint: `complete`, 180/180; snapshot `c4-d3-fee029e1ee116b48`.
- Coverage: L0/L1/L2 × A0/A1, 30 seeds per cell (1001–1030). L3 was rejected during service admissibility triage and was not simulated.
- All 180 C4 report hashes match the ledger; the C4 latency-histogram sample counts match report counts. No sample-count mismatches were found in the reused C2 histogram audit.
- Calendar signatures match for all 180 C4 runs against the corresponding C0, C1, and historical C3 (article C2) executions; matching is established by signature, not seed alone.
- Article labels: C0→historical C0; C1→historical C1; C2→historical C3 calibrated CBS; C3→historical C4 joint CBS/TAS.
- The historic result set and publication assets were not overwritten. This report and its CSVs form a new analysis cut.

## Bottom line

C4 recovers the measured deadline/application and stability gates across all tested L0–L2 cells, with no observed losses, and keeps even the largest brake delay below 100 µs. It does so with substantially higher brake p99/max latency than the other treatments. The available latency-distribution evidence is mixed for “determinism”: C4 concentrates the slowest 1% of brake delays, but broadens the full brake latency distribution and does not beat C0/C1 on radar spread. A claim that C4 generally lowers jitter is therefore unsupported. A defensible statement is narrower: **in the tested domain, the joint configuration restores deadline and queue viability; its brake-delay upper tail is tightly concentrated, but at a higher latency and without packet-order data needed to establish lower IPDV.**

For reproducibility, run from the repository root:

```bash
python3 simulations/analysis/c4_final_validation_variability_2026-12-09/analyze.py
```

This only reads preserved reports, ledgers, compressed scalar files, and compact latency-tail artifacts; it does not invoke OMNeT++.
