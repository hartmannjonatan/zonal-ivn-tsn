# Pilot screen: packet delay variation

This isolated, short diagnostic pilot tests whether selected TSN treatments
show lower packet delay variation (IPDV) than SP and source pre-shaping. It is
not a P1 acceptance campaign and does not establish determinism.

The pilot uses L0/A0, seeds 1001–1003, 1 s warm-up, 10 s measurement, and 50 ms
drain. It runs four article treatments sequentially (12 runs total): C0/SP,
C1/source pre-shaping, C2/calibrated CBS (`reduction_11`, historical campaign
treatment C3), and C3/joint CBS-TAS (D3, historical treatment C4). The first
10 seconds of each official paired F21/F22 calendar are used. Calendars and
seeds are matched across treatments within each seed.

At receivers, an isolated copy of `CatalogUdpApp` emits each measured packet's
sequence number in the same simulation event as its one-way latency. The
analyzer computes signed `IPDV(k) = delay(k) - delay(k-1)` for adjacent source
sequence numbers received, and reports gaps/reordering separately. This is
packet delay variation, not the RFC 3550 smoothed RTP jitter estimator. The
selected flows are F02, F05, F06, F07, and F08–F10.

## Safety with the official C4 campaign

Do not run this pilot on the C4 machine while C4 is active. A separate
worktree does not isolate CPU, memory, disk, or thermal load. The runner checks
for live OMNeT++/campaign processes, enforces one job, requires at least 8 GiB
available memory and 45 GiB free disk before launch, stops a run if available
memory falls below 6 GiB or disk below 40 GiB, and refuses to run when an
official campaign process is detected. Run on another machine, or wait until
C4 finishes. The dashboard is read-only and safe to open on the C4 machine.

The earlier capture attempts in `results/`, `results_ipdv_v2/`, and
`results_ipdv_v3/` are retained locally as invalid or superseded revisions.
Revision 4 completed all 12 planned short runs (four treatments × three seeds)
in `results_ipdv_v4/` on 2026-11-13. The runner checked required receiver
latency and packet-sequence vectors before accepting each run. This status is
technical completion only: do not infer a TAS effect from it without separately
checking the effective gate schedule. The v2/v3 attempts are not pooled with
v4. The v4 directory currently has run records and raw traces but no derived
IPDV summary CSVs; generate those, if needed, with `analyze_ipdv.py`. This is
not an official campaign result.

## Prepare and run

On the same machine, run only after C4 is safely stopped or completed. Do not
run the pilot concurrently with C4: a separate worktree does not isolate CPU,
memory, disk, or thermal load. The safe-stop helper interrupts only the active
C4 cell; that cell is preserved as a technical attempt and will consume its
single allowed replacement when C4 is resumed. C4 then requires review of its
`paused_technical_review` checkpoint before resuming. Alternatively, wait for
C4 to complete naturally and avoid interrupting a cell.

The existing checkout already contains the calibration record and paired
calendars; no transfer archive is needed. With OMNeT++ 6.4.0 and INET 4.7.0
available, set the environment. The isolated runtime binary already contains
the required signal instrumentation, so a rebuild is not needed for these
runner-only recording and artifact-name fixes. `prepare` is needed only if the
runtime manifest or isolated binary is missing or has changed:

```bash
cd ~/Documentos/UFSC/IVN/zonal-ivn-tsn
source /home/jonatan/omnetpp/setenv
export OMNETPP_ROOT=/home/jonatan/omnetpp
export INET_ROOT=/home/jonatan/omnetpp/samples/inet-4.7.0
# Only when the isolated runtime needs to be rebuilt:
# python3 simulations/pilot/jitter_ipdv_screen/run_pilot.py prepare
```

This copies `src/` to the pilot's private `runtime/src/`, adds only sequence
instrumentation to that copy, and compiles a separate binary with one build
job. It does not edit project source or the official binary. Then, in terminal
1:

```bash
python3 simulations/pilot/jitter_ipdv_screen/run_pilot.py run --resume
```

In terminal 2, use the lightweight terminal dashboard. It polls the small
checkpoint/ledger and the tail of the active log every five seconds; it does
not start a web server, open a port, or signal the simulator:

```bash
python3 simulations/pilot/jitter_ipdv_screen/run_pilot.py watch
```

Press Ctrl+C to close only the dashboard. For a single terminal snapshot:

```bash
python3 simulations/pilot/jitter_ipdv_screen/run_pilot.py watch --once
```

The JSON-only status command remains available with
`python3 simulations/pilot/jitter_ipdv_screen/run_pilot.py status`. The older
optional web panel is still available with `panel`, but is not needed for
normal monitoring.

After completion, summarize the paired IPDV results:

```bash
python3 simulations/pilot/jitter_ipdv_screen/analyze_ipdv.py
```

All corrected-revision artifacts are under `results_ipdv_v4/`; earlier
revisions remain preserved locally and excluded from IPDV analysis. The runner checks
the seven receiver modules for both required vector series before recording a
run as valid. Ctrl+C in the runner terminal stops only its pilot child;
checkpointed v4 runs can be resumed. Do not run concurrently with official C4.

The runner writes `protocol.json`, paired-calendar hashes, the exact L0
`reduction_11` rate table, per-run manifests, a JSONL ledger, and a live
`pilot_status.json`. The analyzer writes `ipdv_per_run_flow.csv`,
`ipdv_group_summary.csv`, `paired_ipdv_deltas.csv`, `ipdv_paired_summary.csv`,
and `analysis_manifest.json`. Compressed OMNeT++ vectors and scalars remain the
recalculable source evidence.

Do not use `--separate-machine` on this host. It is only a confirmation for a
different physical machine; it does not make concurrent local runs safe. The
runner refuses to start while a local campaign/simulator is active. Before
preparation, require at least 8 GiB available RAM and 45 GiB free disk; during
the pilot it stops below 6 GiB RAM or 40 GiB disk. Keep any rerun sequential
(`--jobs` is not supported). The local `results_ipdv*` directories are ignored
by Git because they contain run artifacts and failed attempts; they are kept
on disk for audit and are not part of a source commit.

## Interpretation

This is a falsifiable screen. Compare per-run summaries across matched seeds;
packets within a run are not independent experimental replicates. A short
L0/A0 result cannot support a claim across loads or alignments. Report loss,
sequence gaps, and deadline misses beside IPDV: low IPDV among received packets
can coexist with poor delivery. Existing histogram standard deviations are
not packet-order jitter and should not be relabeled as IPDV.
