# L2/A1 TSN determinism screening pilot

This is a **short, isolated diagnostic** (not a P1 acceptance campaign). It tests whether the L2/A1 CBS/TAS design reduces packet delay variation under a workload/calendar pair, and separates the CBS-profile change from the TAS-gate effect.

## Treatments

Five arms run for seeds 1001, 1002, and 1003, one simulator at a time:

| Pilot arm | Base policy | What it answers |
|---|---|---|
| `SP_sync` | Strict priority, no CBS/TAS | Matched SP reference |
| `Preshaping_sync` | Source pre-shaping, no CBS/TAS | Matched burst-control reference |
| `CBS_reduction11_sync` | Accepted `reduction_11` L2 CBS, gates open | Calibrated CBS without TAS |
| `D3_noTAS` | Absolute D3 CBS, gates open | CBS-profile contrast against `reduction_11` and TAS control |
| `D3_TAS` | Absolute D3 CBS and official D3 GCL | Joint design under test |

All five arms share the same gPTP hierarchy, local-clock model, seed-specific drifts, `StreamingTransmitter`/`DestreamingReceiver` implementation, instrumented network wrapper, and paired F21/F22 calendar. Thus the C0/C1-like arms are **matched diagnostic controls**, not replications of official C0/C1. `D3_noTAS` versus `D3_TAS` was intended as the cleanest gate contrast. Post-run inspection of effective `.sca.gz` parameters found all 32 gate-duration parameters on the four shared egresses empty in both arms, for all three seeds. Therefore `D3_TAS` did not apply periodic closures and is not valid evidence about TAS; the two arms are effectively open-gate runs. Do not use their equality to claim TAS has no effect. `CBS_reduction11_sync` versus `D3_noTAS` contrasts two CBS profiles without gates, and `SP_sync`/`Preshaping_sync` provide matched reference behaviors.

## Measurement and interpretation

Each run has 1 s warm-up, 10 s measured interval `[1,11)`, and 50 ms drain. IPDV is `latency(seq) - latency(seq-1)` only when both adjacent source sequence numbers were received in the measured interval. The report keeps signed IPDV and summarizes absolute IPDV at p50/p95/p99/max **per flow and per run**. It also records one-way latency percentiles, packet/image counters, deadline misses, sequence gaps, clock-offset samples, gate/guard-band vectors, and CBS credit vectors. Losses/gaps are reported alongside jitter; a low IPDV among delivered packets does not imply reliable delivery.

Three seeds are an exploratory screen, not population-level evidence. A claim of “greater determinism” should require consistent paired reductions in per-run IPDV across seeds, with no material deterioration in delivery/deadline outcomes, and should be restricted to L2/A1 and the tested flows. Sampled synchronization does not establish continuous synchronization. These runs do not validate C4 or change official campaign results.

## Preparation and execution

Environment prerequisites: the repo's OMNeT++ 6.4 / INET 4.7 setup. The runner uses the INET path pinned in the completed `jitter_ipdv_screen/runtime_manifest.json`; optional overrides are `INET_ROOT` and `OMNETPP_ROOT`. It uses a pilot-local C++ runtime copy under `runtime/`, rebuilt with OMNeT++ 6-compatible `findModuleByPath()` calls in `TrafficAudit` and the clock probes. The original `jitter_ipdv_screen` runtime remains untouched. Canonical NED definitions come from the preserved source runtime; the local build copy omits duplicate `.ned` files to avoid package discovery conflicts. Local binary and plugin hashes are recorded in `runtime/runtime_manifest.json`.

From the repository root, first run the read-only resource/config preflight:

```bash
python3 simulations/pilot/jitter_l2a1_determinism/run_pilot.py preflight
```

This validates the NED source tree with `opp_nedtool validate`, parses each of the five INI configurations with OMNeT++ query-only commands, and checks that the guarded HPC stream mapping is the first effective assignment. It also verifies that every NED search directory exists, checks the frozen profile/runtime hashes, confirms the official campaign calendar index, checks that no simulator/campaign process is active, and checks memory/disk floors. These checks do not initialize a network or start a simulation; runtime module initialization is checked by the separate short technical smoke and by the first full run.

The initialization attempts exposed setup defects before valid measurements: a relative NED search path, CRLF calendar output, obsolete `getModuleByPath()` calls under OMNeT++ 6.4, duplicate NED discovery, clock lookup before the inherited network tree was ready, missing conditional clock submodules, and a stream-filter precedence error. The last runtime error occurred at 0.74 microseconds when an inherited unguarded `udp.destPort` expression was applied to a gPTP Pdelay packet. The local IPDV overlay now precedes each validation configuration; preflight verifies that the guarded `has(udp)` mapping is first. A separate 1 ms technical smoke reached its time limit without that error (6,201 events, about 122 MiB RSS). Explicit clock-instantiation overrides and the passive clock-probe lookup also match previously tested C4 runner patterns. These are setup/instrumentation corrections only. **The pilot completed 15/15 runs**, but post-run effective-configuration auditing found that the intended `D3_TAS` arm had empty gate schedules and must not be interpreted as TAS. The outputs remain preserved; `results/synthesis_2026-11-13.md` records the corrected scientific interpretation. The technical checks accepted vectors and CBS credit, but did not initially check effective gate durations; any future TAS diagnostic must validate those parameters and observed gate-state transitions before treating the arm as a TAS result.

Start the pilot in terminal 1:

```bash
python3 simulations/pilot/jitter_l2a1_determinism/run_pilot.py run
```

Resume after a deliberate or recoverable interruption without repeating completed runs:

```bash
python3 simulations/pilot/jitter_l2a1_determinism/run_pilot.py run --resume
```

In terminal 2, open the lightweight terminal-only dashboard:

```bash
python3 simulations/pilot/jitter_l2a1_determinism/run_pilot.py watch --interval 5
```

`Ctrl+C` in the dashboard only closes the view. `Ctrl+C` in the runner requests a graceful stop, leaves completed runs checkpointed, and preserves the interrupted attempt. After all runs complete, analyze the preserved outputs:

```bash
python3 simulations/pilot/jitter_l2a1_determinism/analyze.py
```

## Safety, storage, and outputs

The runner refuses to start alongside an OMNeT++/campaign process, requires at least 9 GiB `MemAvailable` and 45 GiB free disk before launch, and stops the child if runtime falls below 7.5 GiB or 40 GiB free. It runs one job, at reduced CPU priority, and checkpoints each successful run. Do not run this on the same machine while the official C4 process is active. Current C4 checkpoint state is not sufficient by itself: the live process/resource preflight is authoritative.

Output is under `results/`: run-specific `.vec/.sca` (compressed losslessly after verification), logs, packet/clock trace CSVs, calendar copies, `ledger.jsonl`, `pilot_status.json`, frozen `protocol.json`, and hashes. `analyze.py` produces per-run/per-flow IPDV and one-way latency summaries, delivery/deadline counters, per-execution compressed packet-level IPDV files, and sampled clock-offset summaries. The current paired CSVs were regenerated from the per-run table after completion. The synthesis is in `results/synthesis_2026-11-13.md`. Keep the existing `jitter_ipdv_screen` results intact; this pilot references its runtime binary/plugin but writes only to this directory.

If `preflight` refuses due to resources or a live campaign, do not bypass it. Wait for resources or the campaign to become idle. The first actual run is the runtime configuration check; its artifacts must show the expected receiver vectors and, for the three CBS arms, real `numCredits` statistics before the runner continues to the next treatment.
