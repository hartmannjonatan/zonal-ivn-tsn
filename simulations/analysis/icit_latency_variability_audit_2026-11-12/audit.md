# Audit of recoverable latency variability

## Conclusion

The published simulation runs do **not** preserve the ordered, packet-by-packet latency sequence needed to reconstruct successive-packet jitter (for example, IP packet delay variation, `D[i] - D[i-1]`). They do preserve more than only p99 and maximum: every included run has an OMNeT++ latency histogram containing the exact sample count, mean, standard deviation, minimum, maximum, and histogram bins for the measured received-packet cohort. This supports a reproducible **per-run latency-dispersion** analysis, but it is not equivalent to time-ordered jitter.

The recovered statistics do not support the broad claim that C2/C3 are more deterministic than C0/C1. In L0/A0, C3 (historical campaign C4, CBS/TAS) has greater packet-delay standard deviation than C0/C1 for each of F06–F10. C3 reduces the radar-delay spread substantially relative to C2 (historical campaign C3), whose radar delays include many deadline misses, but its radar spread remains above C0/C1. The C3 brake-delay spread is also materially higher. Any claim must therefore be flow-specific and must report deadline misses, packet loss, and latency dispersion together.

## What was recorded and retained

`CatalogUdpApp::countPacket()` computes each received packet's end-to-end latency as simulation receive time minus the packet's `CreationTimeTag`, emits the `latency` signal, and increments the deadline-miss counter when that packet exceeds its deadline. The signal is emitted only for packets whose creation timestamp is in the measurement cohort `[1,31)` s. Camera completion latency is separately emitted only when all frames of an image arrive; incomplete images are not represented in that completion-latency distribution and must remain counted as misses.

The validator enables `latency:vector` and `imageCompletionLatency:vector`, reads the packet samples to count deadline misses and compute the exact nearest-rank p99 and maximum, then writes a compressed, sorted upper-tail archive. It retains roughly the largest one percent of values, not the full sequence. The C0/C1/C2 campaign ledger explicitly records that raw vectors were deleted only after metrics and compact queue traces were reconciled. C4 similarly extracts application metrics, keeps only selected runtime vectors, compresses the SCA/log/CSV evidence, then deletes the full vector.

The original NED statistic also records latency histograms. The preserved `.sca.gz` files contain per-flow/per-receiver `count`, `mean`, `stddev`, `min`, `max`, `sum`, `sqrsum`, and bins. This audit streamed those files for the exact frozen paper cutoff: 240 C0, 240 C1, 180 historical C3/article C2, and 90 historical C4/article C3 runs. It extracted 34,500 packet/image histogram records. Every histogram count matched the corresponding receiver CSV (`0` mismatches), and all 90 C2/C3 common-run calendar signatures matched (`0` mismatches). The analysis unit remains a run; packets are samples within a run, not independent experimental repetitions.

The exact extract is [per_execution_latency_variability.csv](per_execution_latency_variability.csv); run-level summaries are [latency_variability_summary.csv](latency_variability_summary.csv), and the common C2/C3 run-wise differences are [paired_C2_C3_latency_variability.csv](paired_C2_C3_latency_variability.csv). The frozen source mapping is C0→article C0, C1→article C1, historical C3→article C2, and historical C4→article C3. No data after the 2026-10-27 16:43:14 −03:00 cutoff were included.

## Quantitative example: packet-delay standard deviation at L0/A0

Values below are the median of the **per-run histogram standard deviation** over 30 runs in each group; bracketed values are the observed minimum and maximum across those 30 run-level standard deviations. Units are microseconds. This is dispersion of packet delays within a run, not a standard error or confidence interval.

| Flow | C0 SP | C1 pre-shaping | C2 calibrated CBS | C3 CBS/TAS |
|---|---:|---:|---:|---:|
| F06 radar | 4.905 [4.857, 4.945] | 5.351 [5.306, 5.402] | 59.888 [58.589, 60.953] | 7.987 [7.720, 8.226] |
| F07 radar | 4.552 [4.537, 4.561] | 5.201 [5.191, 5.220] | 58.838 [57.165, 60.072] | 7.530 [7.432, 7.637] |
| F08 brake | 2.088 [2.088, 2.088] | 2.088 [2.088, 2.088] | 2.114 [2.114, 2.114] | 23.457 [0.006, 28.878] |
| F09 brake | 9.641 [9.641, 9.641] | 9.641 [9.641, 9.641] | 2.067 [2.067, 2.067] | 23.610 [0.001, 30.302] |
| F10 brake | 5.675 [5.645, 5.722] | 5.676 [5.645, 5.722] | 2.395 [2.363, 2.441] | 23.734 [0.001, 31.232] |

For the 30 calendar-paired L0/A0 runs, C3−C2 median changes in this standard deviation were −51.932 µs for F06, −51.304 µs for F07, and +21.344, +21.543, and +21.320 µs for F08, F09, and F10, respectively. C3 therefore narrows the radar-delay distribution relative to the failing C2 control while broadening the brake-delay distribution. Relative to C0, C3's median standard deviation is higher by 3.074 µs (F06), 2.976 µs (F07), 21.369 µs (F08), 13.969 µs (F09), and 18.044 µs (F10). These are descriptive results for this cell, not a universal treatment effect.

The article's latency/deadline metrics must accompany these values. For example, C2's large F06/F07 standard deviations reflect its long-delay tail and deadline failures; the standard deviation alone does not say whether a flow meets its deadline. Conversely, C3's brake standard deviation must not be hidden by a favorable p99 or by a small IQR restricted to the most extreme one percent.

## Why packet-by-packet jitter cannot be recovered for the full paper set

- No `.pcap` or `.pcapng` files were found under `simulations/`. The official runners do not enable packet capture. The sole repository setting found for `recordPcap=true` belongs to the unrelated MC07 frame-preemption validation, and there is no corresponding capture file.
- The stored `latency_upper_tails.json.gz` files preserve sorted upper-tail values. Sorting removes packet order, and retaining only the tail removes most values. They support the recorded exact p99/maximum and selected tail-spread calculations, not successive-packet delay differences.
- The `.sca.gz` histogram preserves a full per-run delay distribution summary and bins, but no sequence number or temporal order. Exact per-run standard deviation is recoverable from the stored histogram statistic; exact IPDV, delay autocorrelation, burst-conditioned jitter, and per-packet delay trajectories are not.
- Application CSVs retain only aggregate first/last times and minimum/maximum inter-event gaps, not each packet's receive timestamp. These extrema cannot reconstruct the full interarrival-jitter series.
- C4 has a separate compact `packet_events.csv.gz` trace. The probe selects F08–F10, F13, F21 and F22 and records only packet sequence numbers divisible by 256. It records queue/transmitter events, but it does not subscribe to the application `packetReceived` signal. It can support sampled hop/event diagnostics for C4, not full end-to-end jitter and not a fair all-treatment comparison.

At the audit time the C4 checkpoint also named `C4_L2_A1_seed1004` as active, while its child PID was absent and its raw vector was still present (7,855,428,023 bytes; simulation log ends with `End.`). This run is outside the frozen paper cutoff and has no completed ledger row. Its raw vector may permit packet-sequence analysis after separate technical validation, but it is not included in the results here and cannot restore missing vectors from the other executions.

## Recommended terminology and next use

For the current paper dataset, call the recoverable metric **per-run packet-delay standard deviation** or **latency dispersion**, and report it with per-run deadline-miss/loss fractions. For cameras, report image-completion latency dispersion only alongside complete-image fraction. Do not call these values RFC-style packet-to-packet jitter or claim temporal determinism from them alone.

The stored CSVs allow the team to decide whether a carefully scoped latency-dispersion result strengthens the paper. The evidence currently argues against a blanket “C2/C3 has lower jitter than C0/C1” claim. A future exact IPDV study would require preserving receive times and sequence numbers for every packet (or PCAPs with a reliable timestamp basis) and pairing those observations with losses; no such reprocessing can recreate the discarded order for the already compacted runs.
